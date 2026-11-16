import time
import uuid

import pytest

from opentrace_core import ids


def test_new_id_is_rfc9562_version_7() -> None:
    value = ids.new_id()
    assert value.version == 7
    assert value.variant == uuid.RFC_4122
    assert abs(ids.timestamp_ms(value) - time.time_ns() // 1_000_000) < 5_000


def test_ids_sort_by_creation_order_and_are_unique() -> None:
    generated = [ids.new_id() for _ in range(20_000)]  # many per millisecond: counter path
    assert generated == sorted(generated)
    assert len(set(generated)) == len(generated)
    assert [str(x) for x in generated] == sorted(str(x) for x in generated)  # text order too


def test_ordering_survives_a_clock_going_backwards(monkeypatch: pytest.MonkeyPatch) -> None:
    first = ids.new_id()
    monkeypatch.setattr(ids.time, "time_ns", lambda: 1_000_000_000)  # 1970: far in the past
    later = [ids.new_id() for _ in range(5_000)]  # also overflows the 12-bit counter
    assert all(a < b for a, b in zip([first, *later], later, strict=False))


def test_timestamp_rejects_other_versions() -> None:
    with pytest.raises(ValueError, match="not a UUIDv7"):
        ids.timestamp_ms(uuid.uuid4())
