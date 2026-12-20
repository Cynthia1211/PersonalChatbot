"""Temporary per-process history of completed turns; session IDs are bearer secrets."""
import threading
import time
from uuid import uuid4


class SessionStore:
    def __init__(self):
        self._lock = threading.Lock()
        self._sessions = {}

    def begin(self, session_id):
        with self._lock:
            now = time.monotonic()
            self._sessions = {k: v for k, v in self._sessions.items() if v['busy'] or now - v['updated'] < 3600}
            if not session_id:
                session_id = uuid4().hex
            elif session_id not in self._sessions:
                raise KeyError('Session expired or does not exist.')
            session = self._sessions.setdefault(session_id, {'turns': [], 'busy': False, 'updated': now})
            if session['busy']:
                raise RuntimeError('Another request is running for this session.')
            session['busy'] = True
            return session_id, list(session['turns'])

    def finish(self, session_id, turn=None):
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                if turn is not None:
                    session['turns'] = (session['turns'] + [turn])[-4:]
                session['busy'] = False
                session['updated'] = time.monotonic()


store = SessionStore()
