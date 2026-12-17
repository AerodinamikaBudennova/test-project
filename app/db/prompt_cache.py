import logging
from collections.abc import Callable
from threading import Lock
from time import monotonic

from cachetools import TTLCache

from app.schemas import Prompt

logger = logging.getLogger(__name__)


class PromptCache:
    """Share one active prompt across concurrent requests to the same storage."""

    def __init__(self, ttl_seconds: int):
        self._cache = TTLCache(maxsize=1, ttl=ttl_seconds, timer=monotonic)
        self._lock = Lock()

    def get(self, load: Callable[[], Prompt]) -> Prompt:
        with self._lock:
            prompt = self._cache.get("active")
            if prompt is None:
                prompt = load()
                fields = {"prompt_version": prompt.version}
                logger.info("prompt.loaded_from_db", extra=fields)
                if self._cache.ttl > 0:
                    self._cache["active"] = prompt
                    logger.info("prompt.cached", extra=fields)
            return prompt

    def invalidate(self) -> None:
        with self._lock:
            self._cache.clear()
