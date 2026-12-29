"""Contract and transport tests for Ollama and OpenAI-compatible adapters."""

from __future__ import annotations

import json

import httpx
import pytest

from opentrace_adapters import (
    AdapterRegistry,
    OllamaAdapter,
    OpenAICompatibleAdapter,
    run_adapter_contract,
)
from opentrace_core.domain import ChatMessage, GenerationRequest, ModelConfig


def _sample_request() -> GenerationRequest:
    return GenerationRequest(
        case_id="c-1",
        messages=[
            ChatMessage(role="system", content="Respond concisely."),
            ChatMessage(role="user", content="Reply with OK."),
        ],
        temperature=0.0,
        max_tokens=32,
        seed=42,
    )


def test_ollama_adapter_passes_contract_and_lists_models() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen2.5:7b",
                            "size": 4_600_000_000,
                            "digest": "sha256:abc123",
                            "details": {"family": "qwen2", "parameter_size": "7B", "quantization_level": "Q4_K_M"},
                        }
                    ]
                },
            )
        if request.url.path == "/api/chat":
            payload = json.loads(request.content.decode("utf-8"))
            assert payload["model"] == "qwen2.5:7b"
            assert payload["stream"] is False
            assert payload["options"]["temperature"] == 0.0
            assert payload["options"]["seed"] == 42
            return httpx.Response(
                200,
                json={
                    "model": "qwen2.5:7b",
                    "message": {"role": "assistant", "content": "OK"},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 14,
                    "eval_count": 2,
                },
            )
        return httpx.Response(404)

    adapter = OllamaAdapter(transport=httpx.MockTransport(handler))
    cfg = ModelConfig(provider_type="ollama", model_identifier="qwen2.5:7b", endpoint_url="http://127.0.0.1:11434")
    run_adapter_contract(
        adapter,
        cfg,
        _sample_request(),
        invalid_configs=[
            ModelConfig(provider_type="fake", model_identifier="qwen2.5:7b"),
            ModelConfig(
                provider_type="ollama",
                model_identifier="qwen2.5:7b",
                endpoint_url="https://example.com",
                endpoint_scope="local",
            ),
        ],
    )
    models = adapter.list_models(endpoint_url="http://127.0.0.1:11434")
    assert models[0]["name"] == "qwen2.5:7b"
    assert models[0]["parameter_size"] == "7B"


def test_ollama_adapter_normalizes_errors() -> None:
    def not_found(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model not found"})

    adapter = OllamaAdapter(transport=httpx.MockTransport(not_found))
    cfg = ModelConfig(provider_type="ollama", model_identifier="missing:latest", endpoint_url="http://127.0.0.1:11434")
    resp = adapter.generate(_sample_request(), cfg)
    assert resp.status == "failed"
    assert resp.error_type == "model_not_found"

    def conn_err(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    down_adapter = OllamaAdapter(transport=httpx.MockTransport(conn_err))
    down = down_adapter.generate(_sample_request(), cfg)
    assert down.status == "failed"
    assert down.error_type == "connection_error"


def test_openai_compatible_adapter_passes_contract_and_uses_secret_ref(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENTRACE_TEST_KEY", "sk-test-token-value-123456")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer sk-test-token-value-123456"
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b"}]})
        if request.url.path == "/v1/chat/completions":
            payload = json.loads(request.content.decode("utf-8"))
            assert payload["model"] == "qwen2.5:7b"
            assert payload["response_format"] == {"type": "json_object"}
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-1",
                    "model": "qwen2.5:7b",
                    "choices": [{"message": {"role": "assistant", "content": '{"ok":true}'}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                },
            )
        return httpx.Response(404)

    adapter = OpenAICompatibleAdapter(transport=httpx.MockTransport(handler))
    cfg = ModelConfig(
        provider_type="openai_compatible",
        model_identifier="qwen2.5:7b",
        endpoint_url="http://127.0.0.1:8080/v1",
        json_mode=True,
        secret_ref="env:OPENTRACE_TEST_KEY",
    )
    run_adapter_contract(adapter, cfg, _sample_request())


def test_adapters_register_cleanly_in_registry() -> None:
    registry = AdapterRegistry(load_entry_points=False)
    registry.register(OllamaAdapter())
    registry.register(OpenAICompatibleAdapter())
    names = [info.name for info in registry.list_infos()]
    assert names == ["ollama", "openai_compatible"]
