"""Google Gemini text embeddings with configurable model and dimensions."""
import math
import logging
import httpx
from chat.config import gemini_keys, setting
from chat.gemini import ProviderError

logger = logging.getLogger('uvicorn.error')

SUPPORTED_MODELS = ('gemini-embedding-001', 'gemini-embedding-2')


def embedding_model():
    model = setting('GEMINI_EMBEDDING_MODEL', 'gemini-embedding-001')
    if model not in SUPPORTED_MODELS:
        raise ValueError('Unsupported embedding model; choose gemini-embedding-001 or gemini-embedding-2.')
    return model


def embedding_dimension():
    raw = setting('GEMINI_EMBEDDING_DIMENSION', '768')
    try:
        dimension = int(raw)
    except ValueError as exc:
        raise ValueError('GEMINI_EMBEDDING_DIMENSION must be an integer between 128 and 3072.') from exc
    if not 128 <= dimension <= 3072:
        raise ValueError('GEMINI_EMBEDDING_DIMENSION must be an integer between 128 and 3072.')
    return dimension


def embed(text, task):
    if task not in ('RETRIEVAL_DOCUMENT', 'RETRIEVAL_QUERY'):
        raise ValueError('Invalid embedding task.')
    model = embedding_model()
    dimension = embedding_dimension()
    payload = {'model': f'models/{model}', 'content': {'parts': [{'text': text}]}, 'outputDimensionality': dimension}
    if model == 'gemini-embedding-001':
        payload['taskType'] = task
    else:
        prefix = 'task: question answering | query: ' if task == 'RETRIEVAL_QUERY' else 'title: none | text: '
        payload['content']['parts'][0]['text'] = prefix + text
    keys = gemini_keys()
    if not keys:
        raise ProviderError('Gemini API key is not configured.')
    for key_index, key in enumerate(keys, 1):
        try:
            response = httpx.post(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent',
                headers={'x-goog-api-key': key}, json=payload, timeout=45)
        except httpx.HTTPError as exc:
            raise ProviderError('Embedding service is unavailable.') from exc
        if response.status_code in (401, 403, 429):
            logger.warning('Gemini embedding model %s: key %d returned HTTP %d; trying next key', model, key_index, response.status_code)
            continue
        if not response.is_success:
            raise ProviderError(f'Embedding request failed (HTTP {response.status_code}).')
        try:
            values = response.json()['embedding']['values']
            if len(values) != dimension or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values) or not any(values):
                raise ValueError('Invalid embedding')
            return values
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError('Embedding service returned an invalid vector.') from exc
    raise ProviderError('All embedding API keys are unavailable or rate limited.')
