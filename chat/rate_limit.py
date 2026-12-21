"""Persistent, atomic request limits shared by chat and contact endpoints."""
import hashlib
import logging
import math
import sqlite3
import time
from contextlib import closing
from datetime import datetime, time as datetime_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException, Request
from .config import setting

logger = logging.getLogger('uvicorn.error')


def _positive_setting(name, default):
    try:
        value = int(setting(name, str(default)))
        if value < 1:
            raise ValueError
        return value
    except ValueError as exc:
        raise ValueError(f'{name} must be a positive integer.') from exc


def _day_bounds(timestamp, timezone):
    today = datetime.fromtimestamp(timestamp, timezone).date()
    start = datetime.combine(today, datetime_time.min, tzinfo=timezone).timestamp()
    end = datetime.combine(today + timedelta(days=1), datetime_time.min, tzinfo=timezone).timestamp()
    return start, end


def check_limit(kind, client, *, timestamp=None):
    """Reserve one request or return (reason, retry_after_seconds), atomically."""
    if kind not in ('chat', 'contact'):
        raise ValueError('Invalid rate-limit category.')
    now = time.time() if timestamp is None else timestamp
    try:
        timezone = ZoneInfo(setting('RATE_LIMIT_TIMEZONE', 'America/Toronto'))
    except ZoneInfoNotFoundError as exc:
        raise ValueError('RATE_LIMIT_TIMEZONE must be a valid IANA timezone.') from exc
    day_start, day_end = _day_bounds(now, timezone)
    if kind == 'chat':
        short_limit, window = _positive_setting('CHAT_IP_PER_MINUTE', 5), 60
        daily_limit = _positive_setting('CHAT_IP_PER_DAY', 50)
        contact_global = None
    else:
        short_limit, window = _positive_setting('CONTACT_IP_PER_10_MINUTES', 5), 600
        daily_limit = _positive_setting('CONTACT_IP_PER_DAY', 10)
        contact_global = _positive_setting('CONTACT_GLOBAL_PER_DAY', 100)
    db_path = Path(setting('RATE_LIMIT_DB_PATH', '~/.local/share/personal-chatbot/rate_limits.sqlite3')).expanduser()
    db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity = hashlib.sha256(client.encode('utf-8')).hexdigest()
    with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS request_events (kind TEXT NOT NULL, client_hash TEXT NOT NULL, created_at REAL NOT NULL)')
        db.execute('CREATE INDEX IF NOT EXISTS request_events_lookup ON request_events (kind, client_hash, created_at)')
        db.execute('CREATE INDEX IF NOT EXISTS request_events_age ON request_events (created_at)')
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM request_events WHERE created_at < ?', (min(day_start, now - 600),))
        count, oldest = db.execute('SELECT COUNT(*), MIN(created_at) FROM request_events WHERE kind = ? AND client_hash = ? AND created_at > ?', (kind, identity, now - window)).fetchone()
        if count >= short_limit:
            return 'short', max(1, math.ceil(oldest + window - now))
        count = db.execute('SELECT COUNT(*) FROM request_events WHERE kind = ? AND client_hash = ? AND created_at >= ?', (kind, identity, day_start)).fetchone()[0]
        if count >= daily_limit:
            return 'daily', max(1, math.ceil(day_end - now))
        if kind == 'contact':
            count = db.execute('SELECT COUNT(*) FROM request_events WHERE kind = ? AND created_at >= ?', (kind, day_start)).fetchone()[0]
            if count >= contact_global:
                return 'global_daily', max(1, math.ceil(day_end - now))
        db.execute('INSERT INTO request_events (kind, client_hash, created_at) VALUES (?, ?, ?)', (kind, identity, now))
    return None


def enforce_rate_limit(request: Request, kind: str):
    client = request.client.host if request.client else 'unknown'
    try:
        result = check_limit(kind, client)
    except (OSError, sqlite3.Error, ValueError):
        logger.exception('Rate-limit storage or configuration failure')
        raise HTTPException(status_code=503, detail='The service is temporarily unavailable. Please try again later.')
    if result:
        reason, retry_after = result
        if reason == 'global_daily':
            message = 'The daily message limit has been reached. Please try again tomorrow.'
        elif reason == 'daily':
            message = 'You have reached the daily limit. Please try again tomorrow.'
        else:
            message = 'Too many requests. Please try again later.'
        raise HTTPException(status_code=429, detail=message, headers={'Retry-After': str(retry_after)})
