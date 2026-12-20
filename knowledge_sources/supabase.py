import httpx
from chat.config import setting


class DatabaseError(Exception):
    pass


def request(method, path, **kwargs):
    url = setting('SUPABASE_URL').rstrip('/')
    key = setting('SUPABASE_SECRET_KEY') or setting('SUPABASE_SERVICE_ROLE_KEY')
    if not url or not key:
        raise DatabaseError('Set SUPABASE_URL and SUPABASE_SECRET_KEY (or legacy SUPABASE_SERVICE_ROLE_KEY).')
    headers = {'apikey': key}
    if not key.startswith('sb_secret_'):
        headers['Authorization'] = f'Bearer {key}'
    try:
        response = httpx.request(method, f'{url}/rest/v1/{path}', headers=headers, timeout=45, **kwargs)
        response.raise_for_status()
        return response.json() if response.content else None
    except httpx.HTTPStatusError as exc:
        raise DatabaseError(f'Supabase request failed (HTTP {exc.response.status_code}): {exc.response.text[:500]}') from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise DatabaseError('Supabase request failed.') from exc
