import hashlib
import json
import threading
import time
from collections import OrderedDict


class ResponseCache:
    """
    Thread-safe bounded LRU + TTL in-memory cache for repeated AI queries.
    Keys incorporate persona, category, model name, conversation context digest,
    and normalized user message so responses are never cross-contaminated across
    personas, categories, or differing multi-turn histories.
    """

    def __init__(self, max_size: int = 256, ttl_seconds: int = 300):
        self._max_size = max(1, int(max_size))
        self._ttl_seconds = max(1, int(ttl_seconds))
        self._store: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0

    def configure(self, max_size: int | None = None, ttl_seconds: int | None = None) -> None:
        with self._lock:
            if max_size is not None:
                self._max_size = max(1, int(max_size))
            if ttl_seconds is not None:
                self._ttl_seconds = max(1, int(ttl_seconds))
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)

    @staticmethod
    def build_key(
        chatbot_id: str,
        category: str,
        model_name: str,
        past_messages: list,
        current_user_message: str,
    ) -> str:
        normalized_msg = " ".join((current_user_message or "").strip().lower().split())
        context_items = [
            (m.get("sender", ""), " ".join((m.get("content", "") or "").strip().lower().split()))
            for m in (past_messages or [])
        ]
        payload = json.dumps(
            {
                "bot": chatbot_id,
                "cat": (category or "general").strip().lower(),
                "model": model_name,
                "ctx": context_items,
                "msg": normalized_msg,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> str | None:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self._misses += 1
                return None
            expires_at, value = entry
            if now >= expires_at:
                del self._store[key]
                self._misses += 1
                return None
            self._store.move_to_end(key)
            self._hits += 1
            return value

    def set(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        if not value or not isinstance(value, str):
            return
        ttl = self._ttl_seconds if ttl_seconds is None else max(1, int(ttl_seconds))
        expires_at = time.monotonic() + ttl
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (expires_at, value)
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._hits = 0
            self._misses = 0

    def stats(self) -> dict:
        now = time.monotonic()
        with self._lock:
            expired_keys = [k for k, (exp, _) in self._store.items() if now >= exp]
            for k in expired_keys:
                del self._store[k]
            return {
                "hits": self._hits,
                "misses": self._misses,
                "size": len(self._store),
                "max_size": self._max_size,
                "ttl_seconds": self._ttl_seconds,
            }


# Shared application-level cache instance
ai_response_cache = ResponseCache()
