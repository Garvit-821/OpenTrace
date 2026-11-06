"""Fixed-window attempt counters in Redis, with a per-process fallback when Redis is down."""

from __future__ import annotations

import contextlib
import threading
import time

import redis

_lock = threading.Lock()
_local: dict[str, tuple[int, float]] = {}


class Limiter:
    def __init__(self, redis_url: str, timeout: float = 1.0) -> None:
        self._redis = redis.Redis.from_url(redis_url, socket_timeout=timeout, socket_connect_timeout=timeout)

    def hit(self, key: str, limit: int, window_seconds: int) -> bool:
        """Count one attempt; return False when the key is over its limit for the current window."""
        try:
            pipe = self._redis.pipeline()
            pipe.incr("ot:rl:" + key)
            pipe.expire("ot:rl:" + key, window_seconds, nx=True)
            count = int(pipe.execute()[0])
        except redis.RedisError:
            # shortcut: per-process counts while Redis is down; several API processes each allow `limit`.
            now = time.monotonic()
            with _lock:
                n, start = _local.get(key, (0, now))
                if now - start >= window_seconds:
                    n, start = 0, now
                _local[key] = (n + 1, start)
                count = n + 1
        return count <= limit

    def reset(self, key: str) -> None:
        with contextlib.suppress(redis.RedisError):
            self._redis.delete("ot:rl:" + key)
        with _lock:
            _local.pop(key, None)
