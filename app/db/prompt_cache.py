from collections.abc import Callable
from threading import Lock
from time import monotonic

from app.schemas import Prompt


class PromptCache:
    """Keep one active prompt per storage instance."""

    def __init__(self, ttl_seconds: int):
        self._ttl_seconds = ttl_seconds
        self._lock = Lock()
        self._prompt: Prompt | None = None
        self._expires_at = 0.0

    def get(self, load: Callable[[], Prompt]) -> Prompt:
        with self._lock:
            if self._prompt is None or monotonic() >= self._expires_at:
                self._prompt = load()
                self._expires_at = monotonic() + self._ttl_seconds
            return self._prompt

    def invalidate(self) -> None:
        with self._lock:
            self._prompt = None
