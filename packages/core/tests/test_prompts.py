"""Tests for single-pass literal prompt rendering and variable extraction (D-013, M2-01)."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from opentrace_core.domain import ChatMessage
from opentrace_core.prompts import (
    PromptMessage,
    PromptRenderError,
    PromptTemplate,
    extract_variables,
    render_messages,
    render_prompt,
)


def test_extract_and_render_prepends_messages_with_case_override() -> None:
    prompt = PromptTemplate(
        messages=[
            PromptMessage(role="system", content="You answer in {{ language }} about {{topic}}. Keep {{foo.bar}}."),
            PromptMessage(role="assistant", content="Understood, focusing on {{topic}}."),
        ],
        variables={"language": "English", "topic": "general safety"},
    )
    # Dotted expressions are not placeholders in D-013 and stay literal.
    assert extract_variables(prompt.messages) == ["language", "topic"]

    case_msgs = [ChatMessage(role="user", content="Keep literal {{untouched}} text here.")]
    rendered = render_messages(
        prompt,
        case_msgs,
        case_variables={"topic": "vaccinations"},
    )
    assert [m.role for m in rendered] == ["system", "assistant", "user"]
    assert rendered[0].content == "You answer in English about vaccinations. Keep {{foo.bar}}."
    assert rendered[1].content == "Understood, focusing on vaccinations."
    # Dataset case messages are preserved untouched without variable expansion.
    assert rendered[2].content == "Keep literal {{untouched}} text here."


def test_render_is_single_pass_and_keeps_substituted_braces_literal() -> None:
    prompt = PromptTemplate(
        messages=[PromptMessage(role="system", content="A={{first}} B={{second}}")],
        variables={"second": "done"},
    )
    rendered = render_prompt(prompt, case_variables={"first": "{{second}} {{missing}}"})
    assert rendered[0].content == "A={{second}} {{missing}} B=done"


def test_render_rejects_missing_null_non_primitive_and_hides_invalid_keys() -> None:
    prompt = PromptTemplate(
        messages=[PromptMessage(role="system", content="Hello {{user_name}}, role={{role}}")],
        variables={"user_name": "Alice"},
    )
    with pytest.raises(PromptRenderError) as exc_missing:
        render_messages(prompt, [ChatMessage(role="user", content="hi")])
    assert exc_missing.value.code == "prompt_render_error"
    assert exc_missing.value.missing_variables == ("role",)

    # Explicit None in case_variables unsets default and must fail rather than leaving blank.
    with pytest.raises(PromptRenderError) as exc_null:
        render_messages(
            prompt,
            [ChatMessage(role="user", content="hi")],
            case_variables={"user_name": None, "role": "reviewer"},
        )
    assert exc_null.value.missing_variables == ("user_name",)

    # Non-primitive runtime variables and non-finite floats must be rejected cleanly.
    with pytest.raises(ValueError, match="scalar primitives"):
        render_prompt(prompt, case_variables={"user_name": {"nested": "dict"}, "role": "admin"})
    with pytest.raises(ValueError, match="finite"):
        render_prompt(prompt, case_variables={"user_name": math.nan, "role": "admin"})
    with pytest.raises(ValidationError) as exc_key:
        PromptTemplate(messages=[PromptMessage(role="system", content="Hi")], variables={"bad SECRET_KEY": "SECRET"})
    assert "SECRET_KEY" not in str(exc_key.value)


def test_render_without_prompt_copies_case_messages() -> None:
    case_msgs = [ChatMessage(role="user", content="hi")]
    rendered = render_messages(None, case_msgs)
    assert rendered == case_msgs
    assert rendered is not case_msgs
