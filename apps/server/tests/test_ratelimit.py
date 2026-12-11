import uuid

import pytest

from opentrace_server.security import ratelimit
from opentrace_server.security.ratelimit import Limiter


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_redis_limiter_counts_per_key_and_resets(make_settings) -> None:
    limiter = Limiter(make_settings().redis_url, prefix=f"ot:test:{uuid.uuid4().hex}:")
    assert [limiter.hit("a", 2, 60) for _ in range(3)] == [True, True, False]
    assert limiter.hit("b", 2, 60) is True  # other keys are independent
    limiter.reset("a")
    assert limiter.hit("a", 2, 60) is True


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_redis_window_expires(make_settings) -> None:
    import time

    limiter = Limiter(make_settings().redis_url, prefix=f"ot:test:{uuid.uuid4().hex}:")
    assert [limiter.hit("w", 1, 1) for _ in range(2)] == [True, False]
    time.sleep(1.2)
    assert limiter.hit("w", 1, 1) is True


def test_falls_back_to_local_counts_when_redis_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ratelimit, "_local", {})
    limiter = Limiter("redis://127.0.0.1:1/0", timeout=0.2, prefix="down:")
    assert [limiter.hit("k", 2, 60) for _ in range(3)] == [True, True, False]
    limiter.reset("k")
    assert limiter.hit("k", 2, 60) is True


def test_local_fallback_is_bounded_and_drops_expired_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    store: dict[str, tuple[int, float]] = {}
    monkeypatch.setattr(ratelimit, "_local", store)
    monkeypatch.setattr(ratelimit, "MAX_LOCAL_KEYS", 3)
    clock = [1000.0]
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: clock[0])
    for key in ("a", "b", "c"):
        assert ratelimit._local_hit(key, 10) == 1
    clock[0] += 11  # every window has expired
    assert ratelimit._local_hit("d", 10) == 1
    assert set(store) == {"d"}
    for key in ("e", "f", "g"):  # all live: evicts soonest-expiring instead of clearing all
        ratelimit._local_hit(key, 10)
    assert len(store) <= 3


def test_local_fallback_evicts_soonest_expiring_instead_of_clearing(monkeypatch: pytest.MonkeyPatch) -> None:
    store: dict[str, tuple[int, float]] = {}
    monkeypatch.setattr(ratelimit, "_local", store)
    monkeypatch.setattr(ratelimit, "MAX_LOCAL_KEYS", 3)
    clock = [1000.0]
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: clock[0])
    assert ratelimit._local_hit("a", 20) == 1
    assert ratelimit._local_hit("a", 20) == 2
    assert ratelimit._local_hit("b", 5) == 1
    assert ratelimit._local_hit("c", 30) == 1
    assert ratelimit._local_hit("d", 30) == 1
    assert "b" not in store
    assert store["a"][0] == 2


def test_limiter_backs_off_after_redis_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import redis as redis_lib

    monkeypatch.setattr(ratelimit, "_local", {})
    calls = 0

    class BrokenRedis:
        def pipeline(self):
            nonlocal calls
            calls += 1
            raise redis_lib.ConnectionError("down")

    limiter = Limiter("redis://127.0.0.1:1/0", timeout=0.1, prefix="backoff:")
    limiter._redis = BrokenRedis()  # type: ignore[assignment]
    assert limiter.hit("k", 2, 60) is True
    assert limiter.hit("k", 2, 60) is True
    assert limiter.hit("k", 2, 60) is False
    assert calls == 1
