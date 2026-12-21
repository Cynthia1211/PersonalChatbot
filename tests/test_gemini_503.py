import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import httpx
from chat.gemini import Gemini, ProviderError


def response(status, payload=None):
    return httpx.Response(status, json=payload or {}, request=httpx.Request('POST', 'https://example.com'))


class GeminiUnavailableTests(unittest.TestCase):
    def test_503_backoff_increases_and_uses_jitter(self):
        from chat.gemini import wait_before_503_retry
        with patch('chat.gemini.random.uniform', return_value=1.0) as jitter, patch('chat.gemini.time.sleep') as sleep:
            wait_before_503_retry('routing', 'model', 0)
            wait_before_503_retry('routing', 'model', 1)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [0.5, 1.0])
        self.assertEqual(jitter.call_count, 2)

    def test_routing_retries_503_on_same_key(self):
        replies = [response(503), response(503), response(200, {'output_text': 'ok'})]
        with patch('chat.gemini.gemini_keys', return_value=['first', 'second']), patch('chat.gemini.httpx.post', side_effect=replies) as post, patch('chat.gemini.wait_before_503_retry') as wait:
            llm = Gemini()
            self.assertEqual(llm.generate('question', 'instruction', purpose='routing'), 'ok')
        self.assertEqual([call.kwargs['headers']['x-goog-api-key'] for call in post.call_args_list], ['first'] * 3)
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(llm.inactive, {})

    def test_persistent_503_stops_after_bounded_retries(self):
        with patch('chat.gemini.gemini_keys', return_value=['first', 'second']), patch('chat.gemini.httpx.post', return_value=response(503)) as post, patch('chat.gemini.wait_before_503_retry') as wait:
            llm = Gemini()
            with self.assertRaisesRegex(ProviderError, 'HTTP 503'):
                llm.generate('question', 'instruction', purpose='routing')
        self.assertEqual(post.call_count, 3)
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(llm.inactive, {})

    def test_key_failover_still_works_after_503(self):
        replies = [response(503), response(429), response(200, {'output_text': 'ok'})]
        with patch('chat.gemini.gemini_keys', return_value=['first', 'second']), patch('chat.gemini.httpx.post', side_effect=replies) as post, patch('chat.gemini.wait_before_503_retry'):
            self.assertEqual(Gemini().generate('question', 'instruction'), 'ok')
        self.assertEqual([call.kwargs['headers']['x-goog-api-key'] for call in post.call_args_list], ['first', 'first', 'second'])

    def test_stream_retries_503_before_output(self):
        class Response:
            def __init__(self, status): self.status_code, self.is_success = status, status == 200
            def iter_lines(self):
                for event in [
                    {'event_type': 'step.start', 'index': 0, 'step': {'type': 'model_output'}},
                    {'event_type': 'step.delta', 'index': 0, 'delta': {'type': 'text', 'text': 'Hello'}},
                    {'event_type': 'interaction.completed', 'interaction': {'status': 'completed'}},
                ]:
                    yield 'data: ' + json.dumps(event)
                    yield ''
        statuses = iter([503, 200])
        calls = []
        @contextmanager
        def stream(*args, **kwargs):
            calls.append(kwargs['headers']['x-goog-api-key'])
            yield Response(next(statuses))
        chunks = []
        with patch('chat.gemini.gemini_keys', return_value=['first']), patch('chat.gemini.httpx.stream', side_effect=stream), patch('chat.gemini.wait_before_503_retry') as wait:
            self.assertEqual(Gemini().stream_answer('question', 'instruction', chunks.append), 'Hello')
        self.assertEqual(calls, ['first', 'first'])
        self.assertEqual(chunks, ['Hello'])
        wait.assert_called_once()

    def test_stream_never_replays_after_output(self):
        class InterruptedResponse:
            status_code = 200
            is_success = True
            def iter_lines(self):
                yield 'data: ' + json.dumps({'event_type': 'step.start', 'index': 0, 'step': {'type': 'model_output'}})
                yield ''
                yield 'data: ' + json.dumps({'event_type': 'step.delta', 'index': 0, 'delta': {'type': 'text', 'text': 'Partial'}})
                yield ''
                raise httpx.ReadError('connection interrupted')
        @contextmanager
        def stream(*args, **kwargs):
            yield InterruptedResponse()
        chunks = []
        with patch('chat.gemini.gemini_keys', return_value=['first', 'second']), patch('chat.gemini.httpx.stream', side_effect=stream) as call, patch('chat.gemini.wait_before_503_retry') as wait:
            with self.assertRaises(ProviderError):
                Gemini().stream_answer('question', 'instruction', chunks.append)
        self.assertEqual(chunks, ['Partial'])
        self.assertEqual(call.call_count, 1)
        wait.assert_not_called()

    def test_persistent_stream_503_is_not_replayed_forever(self):
        class Unavailable:
            status_code = 503
            is_success = False
        @contextmanager
        def stream(*args, **kwargs):
            yield Unavailable()
        with patch('chat.gemini.gemini_keys', return_value=['first']), patch('chat.gemini.httpx.stream', side_effect=stream) as call, patch('chat.gemini.wait_before_503_retry') as wait:
            with self.assertRaisesRegex(ProviderError, 'HTTP 503'):
                Gemini().stream_answer('question', 'instruction', lambda chunk: None)
        self.assertEqual(call.call_count, 3)
        self.assertEqual(wait.call_count, 2)
