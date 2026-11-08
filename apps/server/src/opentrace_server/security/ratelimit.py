"""Fixed-window attempt counters in Redis, with a bounded per-process fallback when Redis is down."""

from __future__ import annotations

import contextlib
import threading
import time

import redis

MAX_LOCAL_KEYS = 10_000

_lock = threading.Lock()
_local: dict[str, tuple[int, float]] = {}  # key -> (count, window end on the monotonic clock)


def _local_hit(key: str, window_seconds: int) -> int:
    now = time.monotonic()
    with _lock:
        count, ends = _local.get(key, (0, now + window_seconds))
        if now >= ends:
            count, ends = 0, now + window_seconds
        if key not in _local and len(_local) >= MAX_LOCAL_KEYS:
            for stale in [k for k, (_, end) in _local.items() if now >= end]:
                del _local[stale]
            if len(_local) >= MAX_LOCAL_KEYS:
                # shortcut: forget all counters rather than grow without bound; only reachable while
                # Redis is down and 10k distinct keys are live. Upgrade to an LRU if that ever matters.
                _local.clear()
        _local[key] = (count + 1, ends)
        return count + 1


class Limiter:
    def __init__(self, redis_url: str, timeout: float = 1.0, prefix: str = "ot:rl:") -> None:
        self._redis = redis.Redis.from_url(redis_url, socket_timeout=timeout, socket_connect_timeout=timeout)
        self._prefix = prefix

    def hit(self, key: str, limit: int, window_seconds: int) -> bool:
        """Count one attempt; return False when the key is over its limit for the current window."""
        name = self._prefix + key
        try:
            pipe = self._redis.pipeline()
            pipe.incr(name)
            pipe.expire(name, window_seconds, nx=True)
            count = int(pipe.execute()[0])
        except redis.RedisError:
            # shortcut: per-process counts while Redis is down; several API processes each allow `limit`.
            count = _local_hit(name, window_seconds)
        return count <= limit

    def reset(self, key: str) -> None:
        name = self._prefix + key
        with contextlib.suppress(redis.RedisError):
            self._redis.delete(name)
        with _lock:
            _local.pop(name, None)
