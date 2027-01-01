"""Contract, 429 retry/backoff, secret redaction, and live /v1 smoke tests for OpenAICompatibleAdapter (M5-03)."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import httpx
import pytest

from opentrace_adapters.contract import run_adapter_contract
from opentrace_adapters.openai_compatible import DEFAULT_OPENAI_COMPAT_BASE_URL, OpenAICompatibleAdapter
from opentrace_core.domain import ChatMessage, GenerationRequest, ModelConfig


def _mock_openai_ok(expected_token: str | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if expected_token is not None:
            assert request.headers.get("authorization") == f"Bearer {expected_token}"
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen3.5:2b"}]})
        if request.url.path == "/v1/chat/completions":
            payload = json.loads(request.content.decode("utf-8"))
            assert payload["stream"] is False
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-test-1",
                    "model": payload["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": '{"status":"OK"}'},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16},
                },
            )
        return httpx.Response(404, json={"error": {"message": "not found"}})

    return httpx.MockTransport(handler)


def test_openai_compatible_contract_and_json_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    secret_file = tmp_path / "api_token.txt"
    secret_val = "ot-test-bearer-token-do-not-leak"
    secret_file.write_text(f"{secret_val}\n", encoding="utf-8")

    adapter = OpenAICompatibleAdapter(transport=_mock_openai_ok(secret_val))
    cfg = ModelConfig(
        provider_type="openai_compatible",
        model_identifier="qwen3.5:2b",
        endpoint_url="https://llm.example.com/v1",
        endpoint_scope="remote",
        secret_ref=f"file:{secret_file}",
    )
    req = GenerationRequest(
        case_id="contract-1",
        messages=[
            ChatMessage(role="system", content="Output JSON."),
            ChatMessage(role="user", content="Ping"),
        ],
        json_mode=True,
        temperature=0.0,
        seed=1,
    )
    bad = [
        ModelConfig(provider_type="fake", model_identifier="x"),
        ModelConfig(
            provider_type="openai_compatible",
            model_identifier="x",
            endpoint_url="https://evil.example.com/v1",
            endpoint_scope="local",
        ),
        ModelConfig(
            provider_type="openai_compatible",
            model_identifier="x",
            endpoint_url="ftp://127.0.0.1:8000",
            endpoint_scope="local",
        ),
    ]
    run_adapter_contract(adapter, cfg, req, invalid_configs=bad)
    resp = adapter.generate(req, cfg)
    assert resp.status == "succeeded"
    assert resp.finish_reason == "stop"
    assert resp.usage.token_source == "provider"
    assert resp.usage.total_tokens == 16


def test_openai_compatible_retries_429_with_exponential_backoff() -> None:
    delays: list[float] = []
    seen = {"calls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["calls"] += 1
        if seen["calls"] == 1:
            return httpx.Response(429, json={"error": "slow down"})
        if seen["calls"] == 2:
            return httpx.Response(429, headers={"Retry-After": "1.5"}, json={"error": "still busy"})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-retry-ok",
                "model": "qwen3.5:2b",
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": "READY"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
            },
        )

    adapter = OpenAICompatibleAdapter(
        transport=httpx.MockTransport(handler),
        max_retries=2,
        backoff_base_seconds=0.5,
        max_backoff_seconds=4.0,
        sleep_fn=delays.append,
    )
    cfg = ModelConfig(
        provider_type="openai_compatible",
        model_identifier="qwen3.5:2b",
        endpoint_url=DEFAULT_OPENAI_COMPAT_BASE_URL,
        endpoint_scope="local",
    )
    resp = adapter.generate(GenerationRequest(case_id="retry", messages=[ChatMessage(role="user", content="hi")]), cfg)
    assert resp.status == "succeeded"
    assert resp.output_text == "READY"
    assert resp.attempt_count == 3
    assert resp.provider_attempts == 3
    assert delays == [0.5, 1.5]

    # Exhausting retries yields normalized rate_limited failure with accurate attempt counts.
    always_429 = OpenAICompatibleAdapter(
        transport=httpx.MockTransport(lambda _r: httpx.Response(429)),
        max_retries=1,
        backoff_base_seconds=0.25,
        sleep_fn=delays.append,
    )
    failed = always_429.generate(
        GenerationRequest(case_id="exhaust", messages=[ChatMessage(role="user", content="hi")]), cfg
    )
    assert failed.status == "failed"
    assert failed.error_type == "rate_limited"
    assert failed.attempt_count == 2
    assert failed.provider_attempts == 2


@pytest.mark.parametrize(
    ("outcome", "expected_error"),
    [
        (httpx.ReadTimeout("timed out"), "timeout"),
        (httpx.ConnectError("refused"), "connection_error"),
        (httpx.Response(401, json={"error": "bad key"}), "auth_error"),
        (httpx.Response(403, json={"error": "forbidden"}), "auth_error"),
        (httpx.Response(404, json={"error": "missing"}), "model_not_found"),
        (httpx.Response(502, json={"error": "bad gateway"}), "provider_error"),
        (httpx.Response(200, content=b"not-json"), "provider_error"),
    ],
)
def test_openai_compatible_normalizes_errors_and_redacts_secrets(
    outcome: Exception | httpx.Response, expected_error: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_val = "ot-redaction-secret-sentinel-only"
    monkeypatch.setenv("OPENTRACE_TEST_OAI_KEY", secret_val)

    def handler(_request: httpx.Request) -> httpx.Response:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    adapter = OpenAICompatibleAdapter(transport=httpx.MockTransport(handler), max_retries=0)
    cfg = ModelConfig(
        provider_type="openai_compatible",
        model_identifier="qwen3.5:2b",
        endpoint_url="https://llm.example.com/v1",
        endpoint_scope="remote",
        secret_ref="env:OPENTRACE_TEST_OAI_KEY",
    )
    resp = adapter.generate(GenerationRequest(case_id="err", messages=[ChatMessage(role="user", content="hi")]), cfg)
    assert resp.status == "failed"
    assert resp.error_type == expected_error
    assert secret_val not in (resp.error_message_redacted or "")
    assert "OPENTRACE_TEST_OAI_KEY" not in (resp.error_message_redacted or "")

    # DNS rebinding check in local scope fails cleanly without disclosing secrets.
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 11434))],
    )
    local_cfg = ModelConfig(
        provider_type="openai_compatible",
        model_identifier="qwen3.5:2b",
        endpoint_url="http://localhost:11434/v1",
        endpoint_scope="local",
        secret_ref="env:OPENTRACE_TEST_OAI_KEY",
    )
    rebound = adapter.generate(
        GenerationRequest(case_id="dns", messages=[ChatMessage(role="user", content="hi")]), local_cfg
    )
    assert rebound.status == "failed"
    assert rebound.error_type == "egress_denied"
    assert secret_val not in (rebound.error_message_redacted or "")


def test_openai_compatible_live_ollama_v1_smoke() -> None:
    """Run live /v1/chat/completions smoke test against Ollama qwen3.5:2b when OPENTRACE_TEST_OLLAMA=1."""
    if os.environ.get("OPENTRACE_TEST_OLLAMA") != "1":
        pytest.skip("Set OPENTRACE_TEST_OLLAMA=1 with local Ollama running to execute live /v1 smoke test.")
    adapter = OpenAICompatibleAdapter()
    cfg = ModelConfig(
        provider_type="openai_compatible",
        model_identifier="qwen3.5:2b",
        endpoint_url=f"{DEFAULT_OPENAI_COMPAT_BASE_URL}/v1",
        endpoint_scope="local",
        timeout_seconds=30.0,
    )
    health = adapter.healthcheck(cfg)
    assert health.healthy is True, health.detail
    resp = adapter.generate(
        GenerationRequest(
            case_id="live-v1-smoke",
            messages=[ChatMessage(role="user", content="Reply with one word: READY")],
            temperature=0.0,
            max_tokens=512,
            seed=7,
        ),
        cfg,
    )
    assert resp.status == "succeeded", resp.error_message_redacted
    assert resp.output_text
    assert resp.output_text.strip()
    assert resp.usage.token_source == "provider"
