"""Contract, error normalization, DNS-rebinding, and live smoke tests for OllamaAdapter (M5-02)."""

from __future__ import annotations

import json
import os
import socket

import httpx
import pytest

from opentrace_adapters.contract import run_adapter_contract
from opentrace_adapters.ollama import DEFAULT_OLLAMA_BASE_URL, OllamaAdapter, is_local_endpoint
from opentrace_core.domain import ChatMessage, GenerationRequest, ModelConfig


def _ollama_ok_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/tags":
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "qwen3.5:2b",
                        "size": 2_700_000_000,
                        "modified_at": "2027-01-01T00:00:00Z",
                        "digest": "sha256:0689d44085e0",
                        "details": {"family": "qwen35", "parameter_size": "2B", "quantization_level": "Q4_K_M"},
                    }
                ]
            },
        )
    if request.url.path == "/api/chat":
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["stream"] is False
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "message": {"role": "assistant", "content": '{"answer":"ok"}'},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 14,
                "eval_count": 6,
            },
        )
    return httpx.Response(404, json={"error": "not found"})


def test_ollama_contract_kit_and_provider_tokens() -> None:
    adapter = OllamaAdapter(transport=httpx.MockTransport(_ollama_ok_handler))
    cfg = ModelConfig(
        provider_type="ollama",
        model_identifier="qwen3.5:2b",
        endpoint_url=DEFAULT_OLLAMA_BASE_URL,
        endpoint_scope="local",
    )
    req = GenerationRequest(
        case_id="case-1",
        messages=[
            ChatMessage(role="system", content="Respond concisely."),
            ChatMessage(role="user", content="Return JSON."),
        ],
        response_schema={"type": "object", "properties": {"answer": {"type": "string"}}},
        temperature=0.0,
        seed=42,
    )
    bad = [
        ModelConfig(provider_type="fake", model_identifier="x"),
        ModelConfig(
            provider_type="ollama",
            model_identifier="qwen3.5:2b",
            endpoint_url="https://169.254.169.254",
            endpoint_scope="local",
        ),
        ModelConfig(
            provider_type="ollama",
            model_identifier="qwen3.5:2b",
            endpoint_url="ftp://127.0.0.1:11434",
            endpoint_scope="local",
        ),
    ]
    run_adapter_contract(adapter, cfg, req, invalid_configs=bad)
    health = adapter.healthcheck(cfg)
    assert health.healthy is True
    assert health.resolved_revision == "sha256:0689d44085e0"
    generation = adapter.generate(req, cfg)
    assert generation.status == "succeeded"
    assert generation.usage.token_source == "provider"
    assert generation.usage.input_tokens == 14
    assert generation.usage.output_tokens == 6
    assert generation.usage.total_tokens == 20


@pytest.mark.parametrize(
    ("exc_or_resp", "expected_error"),
    [
        (httpx.ReadTimeout("timed out"), "timeout"),
        (httpx.ConnectError("refused"), "connection_error"),
        (httpx.Response(429, json={"error": "rate limited"}), "rate_limited"),
        (httpx.Response(404, json={"error": "model not found"}), "model_not_found"),
        (httpx.Response(503, json={"error": "overloaded"}), "provider_error"),
        (httpx.Response(200, content=b"{invalid json"), "provider_error"),
    ],
)
def test_ollama_normalizes_transport_and_http_errors(
    exc_or_resp: Exception | httpx.Response, expected_error: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(exc_or_resp, Exception):
            raise exc_or_resp
        return exc_or_resp

    adapter = OllamaAdapter(transport=httpx.MockTransport(handler))
    cfg = ModelConfig(provider_type="ollama", model_identifier="qwen3.5:2b")
    req = GenerationRequest(case_id="err", messages=[ChatMessage(role="user", content="hi")])
    resp = adapter.generate(req, cfg)
    assert resp.status == "failed"
    assert resp.error_type == expected_error


def test_ollama_blocks_dns_rebinding_at_connect_time(monkeypatch: pytest.MonkeyPatch) -> None:
    def rebind_dns(_host: str, _port: int, **_kwargs: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 11434))]

    monkeypatch.setattr(socket, "getaddrinfo", rebind_dns)
    assert is_local_endpoint("http://localhost:11434", resolve_dns=True) is False
    assert is_local_endpoint("http://user:pass@127.0.0.1:11434") is False

    adapter = OllamaAdapter(transport=httpx.MockTransport(_ollama_ok_handler))
    cfg = ModelConfig(
        provider_type="ollama",
        model_identifier="qwen3.5:2b",
        endpoint_url="http://localhost:11434",
        endpoint_scope="local",
    )
    resp = adapter.generate(GenerationRequest(case_id="rebind", messages=[ChatMessage(role="user", content="hi")]), cfg)
    assert resp.status == "failed"
    assert resp.error_type == "egress_denied"


def test_ollama_live_qwen3_5_2b_smoke() -> None:
    """Run live smoke test against local qwen3.5:2b when OPENTRACE_TEST_OLLAMA=1 (skipped in offline/CI runs)."""
    if os.environ.get("OPENTRACE_TEST_OLLAMA") != "1":
        pytest.skip("Set OPENTRACE_TEST_OLLAMA=1 with local Ollama running to execute live qwen3.5:2b smoke test.")
    adapter = OllamaAdapter()
    cfg = ModelConfig(
        provider_type="ollama",
        model_identifier="qwen3.5:2b",
        endpoint_url=DEFAULT_OLLAMA_BASE_URL,
        endpoint_scope="local",
        timeout_seconds=30.0,
    )
    health = adapter.healthcheck(cfg)
    assert health.healthy is True, health.detail
    resp = adapter.generate(
        GenerationRequest(
            case_id="live-smoke",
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
