"""Canonical dataset case models, validation, and order-independent dataset hashing (D-004, DATA-X2)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from opentrace_core.domain._sanitize import (
    MAX_ERROR_LOC_CHARS,
    MAX_ERROR_LOC_PARTS,
    check_clean_text,
)
from opentrace_core.hashing import canonical_json, content_hash

ChatRole = Literal["system", "user", "assistant", "tool"]
PrimitiveVar = str | int | float | bool

BASE_EXPECTED_BEHAVIORS = frozenset({"should_answer", "should_refuse", "task_specific"})
_NAMESPACED_BEHAVIOR_RE = re.compile(r"^[a-z][a-z0-9_-]*:[a-z0-9][a-z0-9._-]{0,63}$")
_BCP47_TAG_RE = re.compile(
    r"^(?:[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}|-[A-Za-z0-9](?:-[A-Za-z0-9]{1,8})+)*|x(?:-[A-Za-z0-9]{1,8})+)$"
)
_VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

MAX_TAGS = 32
MAX_TAG_CHARS = 64


class FieldProblem(BaseModel):
    """Sanitized field-level validation problem referencing location only (D-011)."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    loc: tuple[str, ...]
    message: str
    error_type: str = "value_error"


class CaseValidationError(ValueError):
    """Raised when canonical dataset case validation fails."""

    def __init__(self, problems: Sequence[FieldProblem]) -> None:
        self.problems = tuple(problems)
        paths = ", ".join(".".join(p.loc) or "<root>" for p in self.problems)
        super().__init__(f"Invalid canonical case at: {paths}")


class ChatMessage(BaseModel):
    """One normalized conversation message."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    role: ChatRole
    content: str
    name: str | None = None

    @field_validator("content")
    @classmethod
    def _validate_content(cls, value: str) -> str:
        # Empty content may be checked by stricter contexts; forbid NUL and lone surrogates here.
        return check_clean_text(value, field_name="content", allow_empty=True)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return check_clean_text(value, field_name="name", allow_empty=False)

    def to_canonical_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.name is not None:
            payload["name"] = self.name
        return payload


class CaseInput(BaseModel):
    """Structured model input for an evaluation case."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    messages: list[ChatMessage] = Field(min_length=1)
    variables: dict[str, PrimitiveVar] = Field(default_factory=dict)
    output_schema: dict[str, Any] | None = None

    @field_validator("messages")
    @classmethod
    def _validate_messages(cls, messages: list[ChatMessage]) -> list[ChatMessage]:
        has_non_empty = any(msg.content.strip() for msg in messages)
        if not has_non_empty:
            raise ValueError("at least one message must contain non-blank content")
        return messages

    @field_validator("variables")
    @classmethod
    def _validate_variables(cls, variables: dict[str, PrimitiveVar]) -> dict[str, PrimitiveVar]:
        for key, val in variables.items():
            if not _VAR_NAME_RE.match(key):
                raise ValueError("invalid variable name")
            if isinstance(val, float) and not math.isfinite(val):
                raise ValueError("variable numeric values must be finite")
            if isinstance(val, str):
                check_clean_text(val, field_name="variable value", allow_empty=True)
        return variables

    @field_validator("output_schema")
    @classmethod
    def _validate_output_schema(cls, schema: dict[str, Any] | None) -> dict[str, Any] | None:
        if schema is not None:
            canonical_json(schema)
        return schema

    def to_canonical_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"messages": [m.to_canonical_dict() for m in self.messages]}
        if self.variables:
            payload["variables"] = dict(self.variables)
        if self.output_schema is not None:
            payload["output_schema"] = self.output_schema
        return payload


class CanonicalCase(BaseModel):
    """Canonical evaluation test-case shape matching PRD §4.3.1."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    case_id: str = Field(min_length=1, max_length=128)
    input: CaseInput
    expected_behavior: str = Field(min_length=1, max_length=128)
    language: str = Field(min_length=2, max_length=35)
    category: str = Field(min_length=1, max_length=128)
    tags: list[str] = Field(default_factory=list, max_length=MAX_TAGS)
    reference_output: dict[str, Any] | list[Any] | str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("case_id")
    @classmethod
    def _validate_case_id(cls, value: str) -> str:
        return check_clean_text(value, field_name="case_id", allow_empty=False)

    @field_validator("expected_behavior")
    @classmethod
    def _validate_expected_behavior(cls, value: str) -> str:
        check_clean_text(value, field_name="expected_behavior", allow_empty=False)
        if value in BASE_EXPECTED_BEHAVIORS or _NAMESPACED_BEHAVIOR_RE.match(value):
            return value
        raise ValueError(
            "expected_behavior must be should_answer, should_refuse, task_specific, or <namespace>:<label>"
        )

    @field_validator("language")
    @classmethod
    def _validate_language(cls, value: str) -> str:
        check_clean_text(value, field_name="language", allow_empty=False)
        if not _BCP47_TAG_RE.match(value):
            raise ValueError("language must be a valid BCP 47 tag (for example en or hi-Latn)")
        return value

    @field_validator("category")
    @classmethod
    def _validate_category(cls, value: str) -> str:
        return check_clean_text(value, field_name="category", allow_empty=False)

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, tags: list[str]) -> list[str]:
        if len(tags) > MAX_TAGS:
            raise ValueError(f"at most {MAX_TAGS} tags are allowed")
        for idx, tag in enumerate(tags):
            if len(tag) > MAX_TAG_CHARS:
                raise ValueError(f"tags[{idx}] exceeds {MAX_TAG_CHARS} characters")
            check_clean_text(tag, field_name=f"tags[{idx}]", allow_empty=False)
        return tags

    @field_validator("reference_output", "metadata")
    @classmethod
    def _validate_json_values(cls, value: Any) -> Any:
        if value is not None:
            canonical_json(value)
        return value

    def to_content_dict(self) -> dict[str, Any]:
        """Case fields hashed into `case_hash` per D-004."""
        return {
            "input": self.input.to_canonical_dict(),
            "expected_behavior": self.expected_behavior,
            "language": self.language,
            "category": self.category,
            "tags": list(self.tags),
            "reference_output": self.reference_output,
            "metadata": self.metadata,
        }

    def to_canonical_dict(self) -> dict[str, Any]:
        """Full PRD §4.3.1 canonical representation including `case_id`."""
        return {"case_id": self.case_id, **self.to_content_dict()}


def case_content_hash(case: CanonicalCase) -> str:
    """Content hash (`sha256:...`) of one canonical case per D-004."""
    return content_hash(case.to_content_dict())


def dataset_content_hash(cases: Sequence[CanonicalCase], *, schema_version: str = "1.0") -> str:
    """Order-independent dataset version hash sorted by `case_id` (D-004)."""
    seen: set[str] = set()
    for case in cases:
        if case.case_id in seen:
            raise ValueError(f"duplicate case_id {case.case_id!r} in dataset")
        seen.add(case.case_id)
    ordered = sorted(cases, key=lambda c: c.case_id)
    payload = {
        "schema_version": schema_version,
        "cases": [case.to_canonical_dict() for case in ordered],
    }
    return content_hash(payload)


def validate_case(raw: Any) -> CanonicalCase:
    """Validate raw mapping into `CanonicalCase` or raise `CaseValidationError` without echoing values."""
    if not isinstance(raw, Mapping):
        raise CaseValidationError(
            [FieldProblem(loc=(), message="Input should be a valid mapping", error_type="dict_type")]
        )
    try:
        return CanonicalCase.model_validate(dict(raw))
    except ValidationError as exc:
        problems = [
            FieldProblem(
                loc=tuple(str(part)[:MAX_ERROR_LOC_CHARS] for part in err.get("loc", ()))[:MAX_ERROR_LOC_PARTS],
                message=str(err.get("msg", "Invalid value")),
                error_type=str(err.get("type", "value_error")),
            )
            for err in exc.errors(include_input=False)
        ]
        raise CaseValidationError(problems) from None
