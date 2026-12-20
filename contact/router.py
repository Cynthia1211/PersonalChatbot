import logging
import threading
import time
from collections import deque
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from knowledge_sources.supabase import DatabaseError
from .storage import save_message, update_notification
from .notification import send_notification

router = APIRouter()
logger = logging.getLogger('uvicorn.error')


class ContactRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=100)
    contact_info: str | None = Field(default=None, max_length=200)
    message: str = Field(min_length=1, max_length=2000)
    website: str = Field(default='', max_length=200)  # Honeypot; leave empty.

    @field_validator('name')
    @classmethod
    def validate_name(cls, value):
        value = value.strip()
        if not value or '\n' in value or '\r' in value:
            raise ValueError('Name must be a non-empty single line.')
        return value

    @field_validator('contact_info')
    @classmethod
    def validate_contact_info(cls, value):
        if value is None:
            return None
        value = value.strip()
        if '\n' in value or '\r' in value:
            raise ValueError('Contact information must be a single line.')
        return value or None

    @field_validator('message')
    @classmethod
    def validate_message(cls, value):
        value = value.strip()
        if not value:
            raise ValueError('Message cannot be blank.')
        return value


class LocalRateLimit:
    def __init__(self, limit=5, window=600):
        self.limit, self.window = limit, window
        self.lock = threading.Lock()
        self.clients = {}

    def allow(self, client):
        now = time.monotonic()
        with self.lock:
            for key in list(self.clients):
                while self.clients[key] and self.clients[key][0] <= now - self.window:
                    self.clients[key].popleft()
                if not self.clients[key]:
                    del self.clients[key]
            bucket = self.clients.setdefault(client, deque())
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            return True


limiter = LocalRateLimit()


@router.post('/api/contact', status_code=201)
def submit_contact(payload: ContactRequest, request: Request):
    client = request.client.host if request.client else 'unknown'
    if not limiter.allow(client):
        raise HTTPException(status_code=429, detail='Too many messages. Please try again later.')
    if payload.website:
        # Treat likely bot submissions as received without saving or sending.
        return {'status': 'received'}
    try:
        message_id = save_message(payload.name, payload.contact_info, payload.message)
    except DatabaseError as exc:
        logger.error('Contact message storage failed: %s', exc)
        raise HTTPException(status_code=503, detail='Your message could not be saved. Please try again later.')
    try:
        status = send_notification(payload.name, payload.contact_info, payload.message, message_id)
        if status != 'accepted':
            logger.warning('Contact message saved; email notification status: %s', status)
        update_notification(message_id, status)
    except Exception:
        # The message is already saved. Avoid logging its contents or asking for resubmission.
        logger.error('Contact notification or status update failed for a saved message')
    return {'status': 'received'}
