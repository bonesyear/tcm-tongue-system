"""进程内管理会话的固定期限与并发控制。"""
import secrets
import threading
import time

SESSION_TTL_SECONDS = 24 * 60 * 60
MAX_ADMIN_SESSIONS = 32


class AdminSessionStore:
    def __init__(self, clock=None):
        self._clock = clock or time.monotonic
        self._sessions = {}
        self._lock = threading.Lock()

    def _purge_expired(self, now):
        expired = [token for token, issued_at in self._sessions.items()
                   if now - issued_at >= SESSION_TTL_SECONDS]
        for token in expired:
            del self._sessions[token]

    def issue(self, previous_token=None):
        with self._lock:
            if previous_token:
                self._sessions.pop(previous_token, None)
            now = self._clock()
            self._purge_expired(now)
            if len(self._sessions) >= MAX_ADMIN_SESSIONS:
                oldest = min(self._sessions, key=self._sessions.get)
                del self._sessions[oldest]
            token = secrets.token_urlsafe(24)
            self._sessions[token] = now
            return token

    def revoke(self, token):
        with self._lock:
            self._sessions.pop(token, None)

    def is_valid(self, token):
        if not token:
            return False
        with self._lock:
            self._purge_expired(self._clock())
            return token in self._sessions

    def __len__(self):
        with self._lock:
            self._purge_expired(self._clock())
            return len(self._sessions)
