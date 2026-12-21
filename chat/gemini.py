"""Gemini Interactions API with per-process quota cooldown and key failover."""
import time
import logging
import random
import threading
import httpx
from .config import gemini_keys, setting


logger = logging.getLogger('uvicorn.error')

# HTTP 503 is usually a transient model-capacity error, not a key quota error.
MAX_503_RETRIES = 2


def wait_before_503_retry(purpose, model, attempt):
    delay = 0.5 * (2 ** attempt) * random.uniform(0.8, 1.2)
    logger.warning('Gemini %s model %s returned HTTP 503; retrying in %.2fs (%d/%d)', purpose, model, delay, attempt + 1, MAX_503_RETRIES)
    time.sleep(delay)


class ProviderError(Exception):
    """Provider diagnostics stay in logs; only the safe message reaches clients."""
    MESSAGES = {
        'busy': 'The AI service is busy right now. Please try again shortly.',
        'rate_limited': 'The AI service is temporarily rate limited. Please try again later.',
        'connection': 'The AI service is temporarily unreachable. Please try again later.',
        'configuration': 'The AI service is temporarily unavailable due to a configuration issue. Please try again later.',
        'incomplete': 'The AI response was interrupted or incomplete. Please try again.',
        'unavailable': 'The chat service is temporarily unavailable. Please try again later.',
    }

    def __init__(self, diagnostic, reason='unavailable'):
        super().__init__(diagnostic)
        self.user_message = self.MESSAGES.get(reason, self.MESSAGES['unavailable'])


def provider_http_error(diagnostic, status):
    reason = 'busy' if status == 503 else 'configuration' if status in (400, 404) else 'unavailable'
    return ProviderError(diagnostic, reason)



class Gemini:
    def __init__(self):
        self.inactive = {}
        self.lock = threading.Lock()

    def generate(self, prompt, instruction, *, purpose='answer', tools=None):
        if purpose not in ('routing', 'answer'):
            raise ValueError('Invalid model purpose.')
        model = setting('GEMINI_ROUTING_MODEL' if purpose == 'routing' else 'GEMINI_ANSWER_MODEL', 'gemini-3.1-flash-lite') or 'gemini-3.1-flash-lite'
        keys = gemini_keys()
        if not keys:
            raise ProviderError('Gemini API key is not configured.', 'configuration')
        failures = set()
        for key_index, key in enumerate(keys, 1):
            with self.lock:
                if self.inactive.get((key, model), 0) > time.monotonic():
                    failures.add(429)
                    continue
            for attempt in range(MAX_503_RETRIES + 1):
                try:
                    payload = {
                        'model': model, 'input': prompt,
                        'system_instruction': instruction, 'generation_config': {'temperature': 0.3, 'max_output_tokens': 1000, 'thinking_level': 'low'}, 'store': False,
                    }
                    if tools is not None:
                        payload['tools'] = tools
                    response = httpx.post('https://generativelanguage.googleapis.com/v1beta/interactions', headers={'x-goog-api-key': key}, json=payload, timeout=45)
                except httpx.HTTPError as exc:
                    raise ProviderError('Gemini is unavailable.', 'connection') from exc
                if response.status_code != 503 or attempt == MAX_503_RETRIES:
                    break
                wait_before_503_retry(purpose, model, attempt)
            if response.status_code in (401, 403, 429):
                logger.warning('Gemini %s model %s: key %d returned HTTP %d; trying next key', purpose, model, key_index, response.status_code)
                failures.add(response.status_code)
                if response.status_code == 429:
                    with self.lock:
                        self.inactive[(key, model)] = time.monotonic() + 24 * 60 * 60
                continue
            if not response.is_success:
                raise provider_http_error(f'Gemini {purpose} request failed (HTTP {response.status_code}, model {model}).', response.status_code)
            try:
                result = response.json()
                if result.get('status') == 'incomplete':
                    raise ProviderError('Gemini response was incomplete.', 'incomplete')
                if tools is not None:
                    steps = result.get('steps', [])
                    if not isinstance(steps, list) or any(not isinstance(step, dict) for step in steps):
                        raise ProviderError('Gemini returned invalid tool steps.')
                    return [step for step in steps if step.get('type') == 'function_call']
                answer = result.get('output_text') or '\n'.join(item['text'] for step in result.get('steps', []) if step.get('type') == 'model_output' for item in step.get('content', []) if item.get('type') == 'text' and item.get('text'))
            except (ValueError, KeyError, TypeError) as exc:
                raise ProviderError('Gemini returned an invalid response.') from exc
            if not answer.strip():
                raise ProviderError('Gemini returned an empty response.')
            return answer.strip()
        raise ProviderError('All Gemini keys are unavailable or temporarily rate limited.', 'rate_limited' if failures == {429} else 'configuration' if failures and failures <= {401, 403} else 'unavailable')

    def stream_answer(self, prompt, instruction, on_delta):
        """Read real text deltas from Gemini Interactions SSE, without replay after output."""
        import json
        model = setting('GEMINI_ANSWER_MODEL', 'gemini-3.1-flash-lite') or 'gemini-3.1-flash-lite'
        keys = gemini_keys()
        if not keys:
            raise ProviderError('Gemini API key is not configured.', 'configuration')
        failures = set()
        for key_index, key in enumerate(keys, 1):
            with self.lock:
                if self.inactive.get((key, model), 0) > time.monotonic():
                    failures.add(429)
                    continue
            for attempt in range(MAX_503_RETRIES + 1):
                retry_503 = False
                try:
                    with httpx.stream('POST', 'https://generativelanguage.googleapis.com/v1beta/interactions', headers={'x-goog-api-key': key}, json={
                        'model': model, 'input': prompt, 'system_instruction': instruction,
                        'generation_config': {'temperature': 0.3, 'max_output_tokens': 1000, 'thinking_level': 'low'},
                        'stream': True, 'store': False,
                    }, timeout=45) as response:
                        if response.status_code == 503 and attempt < MAX_503_RETRIES:
                            retry_503 = True
                        elif response.status_code in (401, 403, 429):
                            logger.warning('Gemini stream model %s: key %d returned HTTP %d; trying next key', model, key_index, response.status_code)
                            failures.add(response.status_code)
                            if response.status_code == 429:
                                with self.lock:
                                    self.inactive[(key, model)] = time.monotonic() + 86400
                            break
                        elif not response.is_success:
                            raise provider_http_error(f'Gemini stream request failed (HTTP {response.status_code}, model {model}).', response.status_code)
                        if not retry_503:
                            data_lines = []
                            completed = False
                            output = []
                            model_output_steps = set()
                            for line in response.iter_lines():
                                if line.startswith('data:'):
                                    data_lines.append(line[5:].lstrip())
                                elif not line and data_lines:
                                    payload = '\n'.join(data_lines)
                                    data_lines = []
                                    # Some SSE endpoints append a non-JSON end marker after completion.
                                    if payload.strip() == '[DONE]':
                                        if not completed:
                                            raise ProviderError('Gemini stream ended before completion.', 'incomplete')
                                        break
                                    try:
                                        event = json.loads(payload)
                                    except ValueError as exc:
                                        raise ProviderError('Invalid Gemini streaming response.') from exc
                                    kind = event.get('event_type')
                                    delta = event.get('delta') or {}
                                    if kind == 'step.start' and (event.get('step') or {}).get('type') == 'model_output':
                                        model_output_steps.add(event.get('index'))
                                    elif kind == 'step.delta' and event.get('index') in model_output_steps and delta.get('type') == 'text' and delta.get('text'):
                                        text = delta['text']
                                        output.append(text)
                                        on_delta(text)
                                    elif kind == 'interaction.completed':
                                        if (event.get('interaction') or {}).get('status') not in (None, 'completed'):
                                            raise ProviderError('Gemini response was incomplete.', 'incomplete')
                                        completed = True
                                    elif kind in ('interaction.failed', 'error'):
                                        error = event.get('error') or {}
                                        code = error.get('code') if isinstance(error, dict) else None
                                        status = error.get('status') if isinstance(error, dict) else None
                                        raise ProviderError(f'Gemini streaming failed (code={code}, status={status}).', 'busy' if code == 503 or status == 'UNAVAILABLE' else 'rate_limited' if code == 429 or status == 'RESOURCE_EXHAUSTED' else 'unavailable')
                            if not completed or not output:
                                raise ProviderError('Gemini stream ended before completion.', 'incomplete')
                            return ''.join(output)
                except httpx.HTTPError as exc:
                    raise ProviderError('Gemini is unavailable.', 'connection') from exc
                if retry_503:
                    wait_before_503_retry('stream', model, attempt)
                    continue
                break
        raise ProviderError('All Gemini keys are unavailable or temporarily rate limited.', 'rate_limited' if failures == {429} else 'configuration' if failures and failures <= {401, 403} else 'unavailable')
