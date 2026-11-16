"""Application-generated UUIDv7 identifiers (RFC 9562), time-ordered within a process (D-004)."""

from __future__ import annotations

import secrets
import threading
import time
import uuid

_lock = threading.Lock()
_last_ms = 0
_counter = 0
_COUNTER_MAX = 0xFFF  # rand_a (12 bits) doubles as a per-millisecond counter (RFC 9562 method 1)


def new_id() -> uuid.UUID:
    """Return a version-7 UUID that sorts after every ID this process generated before it."""
    global _last_ms, _counter
    with _lock:
        now = time.time_ns() // 1_000_000
        if now > _last_ms:
            _last_ms = now
            _counter = secrets.randbits(11)  # random start, with headroom for bursts
        else:  # same millisecond, or the clock went backwards: keep ordering
            _counter += 1
            if _counter > _COUNTER_MAX:
                _last_ms += 1  # borrow the next millisecond rather than repeat or reorder
                _counter = secrets.randbits(11)
        ms, counter = _last_ms, _counter
    value = (ms & 0xFFFF_FFFF_FFFF) << 80 | 0x7 << 76 | counter << 64 | 0b10 << 62 | secrets.randbits(62)
    return uuid.UUID(int=value)


def timestamp_ms(value: uuid.UUID) -> int:
    """Unix milliseconds encoded in a UUIDv7."""
    if value.version != 7:
        raise ValueError(f"not a UUIDv7: {value}")
    return value.int >> 80
