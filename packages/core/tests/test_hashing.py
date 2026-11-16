import math

import pytest

from opentrace_core.hashing import bytes_hash, canonical_json, content_hash
from opentrace_core.schemas.common import ErrorBody, ErrorEnvelope, Page


def test_canonical_json_is_key_order_independent_and_compact() -> None:
    a = {"b": 1, "a": {"y": [1, 2], "x": None}}
    b = {"a": {"x": None, "y": [1, 2]}, "b": 1}
    assert canonical_json(a) == canonical_json(b) == '{"a":{"x":null,"y":[1,2]},"b":1}'
    assert content_hash(a) == content_hash(b)


def test_hash_changes_with_any_value_and_keeps_non_ascii_text() -> None:
    assert content_hash({"text": "नमस्ते"}) != content_hash({"text": "नमस्ते "})
    assert canonical_json({"text": "مرحبا"}) == '{"text":"مرحبا"}'
    assert content_hash({"a": 1}).startswith("sha256:")
    assert len(content_hash({"a": 1})) == len("sha256:") + 64


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_numbers_are_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="Out of range float values"):
        canonical_json({"x": bad})


def test_pydantic_models_hash_like_their_json() -> None:
    body = ErrorBody(code="not_found", message="missing", request_id="req_1")
    assert content_hash(body) == content_hash(body.model_dump(mode="json"))


def test_bytes_hash() -> None:
    assert bytes_hash(b"") == "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_error_envelope_and_page_shapes() -> None:
    env = ErrorEnvelope(error=ErrorBody(code="dataset_version_not_found", message="nope", details={"id": "x"}))
    assert env.model_dump(mode="json") == {
        "error": {"code": "dataset_version_not_found", "message": "nope", "details": {"id": "x"}, "request_id": None}
    }
    assert Page[int](items=[1, 2]).model_dump() == {"items": [1, 2], "next_cursor": None}
