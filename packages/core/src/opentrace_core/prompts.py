"""Single-pass literal prompt rendering with strict missing-variable errors (D-013)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from opentrace_core.domain._sanitize import check_clean_text
from opentrace_core.domain.cases import ChatMessage, PrimitiveVar

PromptRole = Literal["system", "user", "assistant"]
PLACEHOLDER_RE = re.compile(r"\{\{[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*\}\}")
_VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class PromptRenderError(ValueError):
    """Raised when prompt rendering fails due to missing or null variables (error code `prompt_render_error`)."""

    code = "prompt_render_error"

    def __init__(self, missing_variables: Sequence[str]) -> None:
        self.missing_variables = tuple(missing_variables)
        joined = ", ".join(self.missing_variables)
        super().__init__(f"Missing required prompt variable(s): {joined}")


class PromptMessage(BaseModel):
    """One message in a versioned prompt template (`system`, `user`, `assistant`)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    role: PromptRole
    content: str

    @field_validator("content")
    @classmethod
    def _validate_content(cls, value: str) -> str:
        return check_clean_text(value, field_name="content", allow_empty=True)


class PromptTemplate(BaseModel):
    """Ordered prompt messages plus optional default variable values (D-013)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    messages: list[PromptMessage] = Field(min_length=1)
    variables: dict[str, PrimitiveVar] = Field(default_factory=dict)

    @field_validator("variables")
    @classmethod
    def _validate_variables(cls, variables: dict[str, PrimitiveVar]) -> dict[str, PrimitiveVar]:
        for key, val in variables.items():
            if not _VAR_NAME_RE.match(key):
                raise ValueError("invalid prompt variable name")
            if isinstance(val, float) and not math.isfinite(val):
                raise ValueError("prompt variable numeric values must be finite")
            if isinstance(val, str):
                check_clean_text(val, field_name="prompt variable value", allow_empty=True)
        return variables


def extract_variables(messages: Sequence[PromptMessage | ChatMessage]) -> list[str]:
    """Return referenced `{{name}}` variable names in first-seen order without duplicates."""
    seen: list[str] = []
    seen_set: set[str] = set()
    for msg in messages:
        for match in PLACEHOLDER_RE.finditer(msg.content):
            name = match.group(1)
            if name not in seen_set:
                seen_set.add(name)
                seen.append(name)
    return seen


def _render_single_pass(text: str, values: Mapping[str, Any]) -> str:
    # `re.Pattern.sub` scans only the template string once; substituted values stay verbatim literal text (D-013).
    return PLACEHOLDER_RE.sub(lambda match: str(values[match.group(1)]), text)


def _validate_runtime_variable(key: Any, value: Any) -> PrimitiveVar | None:
    if not isinstance(key, str) or not _VAR_NAME_RE.match(key):
        raise ValueError("invalid prompt variable name")
    if value is None:
        return None
    if not isinstance(value, str | int | float | bool):
        raise ValueError("prompt variable values must be scalar primitives or None")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("prompt variable numeric values must be finite")
    if isinstance(value, str):
        check_clean_text(value, field_name="prompt variable value", allow_empty=True)
    return value


def render_prompt(
    prompt: PromptTemplate,
    case_variables: Mapping[str, Any] | None = None,
) -> list[ChatMessage]:
    """Render a `PromptTemplate` alone into concrete `ChatMessage` objects."""
    merged: dict[str, PrimitiveVar] = dict(prompt.variables)
    if case_variables:
        for key, raw_value in case_variables.items():
            validated = _validate_runtime_variable(key, raw_value)
            if validated is None:
                merged.pop(key, None)
            else:
                merged[key] = validated

    referenced = extract_variables(prompt.messages)
    missing = [name for name in referenced if name not in merged]
    if missing:
        raise PromptRenderError(missing)

    return [ChatMessage(role=msg.role, content=_render_single_pass(msg.content, merged)) for msg in prompt.messages]


def render_messages(
    prompt: PromptTemplate | None,
    case_messages: Sequence[ChatMessage],
    case_variables: Mapping[str, Any] | None = None,
) -> list[ChatMessage]:
    """Render prompt messages in a single pass and prepend them before ``case_messages``.

    Case variables override prompt defaults. Missing or ``None`` values for any referenced
    placeholder raise ``PromptRenderError`` (`prompt_render_error`) without echoing values.
    """
    if prompt is None:
        return [msg.model_copy() for msg in case_messages]

    rendered = render_prompt(prompt, case_variables=case_variables)
    return [*rendered, *(msg.model_copy() for msg in case_messages)]
