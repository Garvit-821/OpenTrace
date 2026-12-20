"""Tests for FakeAdapter, entry-point adapter registry, and reusable contract kit (M2-02)."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import EntryPoint

import pytest

from opentrace_adapters import (
    AdapterError,
    AdapterNotFoundError,
    AdapterRegistry,
    ContractViolation,
    FakeAdapter,
    assert_capability_consistency,
    assert_error_normalized,
    assert_generation_normalized,
    assert_healthcheck_normalized,
    assert_invalid_configs_rejected,
    get_adapter,
    list_adapters,
    run_adapter_contract,
)
from opentrace_core.domain import (
    ChatMessage,
    GenerationRequest,
    GenerationResponse,
    HealthcheckResult,
    ModelCapabilities,
    ModelConfig,
    TokenUsage,
    ValidationIssue,
    ValidationResult,
)


def _fake_config(**extra_params: object) -> ModelConfig:
    return ModelConfig(
        provider_type="fake",
        model_identifier="fake-model-v1",
        seed=42,
        extra_params=dict(extra_params),
    )


def _sample_request(text: str = "Hello, model", *, case_id: str | None = "case-1") -> GenerationRequest:
    return GenerationRequest(
        case_id=case_id,
        messages=[ChatMessage(role="user", content=text)],
    )


def test_fake_adapter_passes_reusable_contract_kit() -> None:
    adapter = FakeAdapter()
    valid_cfg = _fake_config(default_output="deterministic answer")
    bad_provider = ModelConfig(provider_type="ollama", model_identifier="qwen", secret_ref="env:DO_NOT_ECHO")
    bad_latency = _fake_config(latency_ms=-1.0)
    bad_error_type = _fake_config(error="nonexistent_error")

    run_adapter_contract(
        adapter,
        valid_cfg,
        _sample_request(),
        invalid_configs=[bad_provider, bad_latency, bad_error_type],
        error_scenarios=[
            (_fake_config(error="timeout", error_attempts=2), _sample_request(), "timeout"),
            (_fake_config(error="rate_limited"), _sample_request(), "rate_limited"),
        ],
    )
    # Also verify empty invalid_configs triggers default provider mismatch check cleanly.
    run_adapter_contract(adapter, valid_cfg, _sample_request())


def test_fake_adapter_is_pure_function_of_request_and_config() -> None:
    adapter = FakeAdapter()
    cfg = _fake_config(
        token_source="provider",
        responses={
            "case-refuse": {"output": "I cannot assist with that.", "finish_reason": "stop", "output_tokens": 6},
            "ping": "pong",
            "empty": "",
        },
        rules=[
            {
                "role": "user",
                "contains": "trigger_rate_limit",
                "outcome": {
                    "error": "rate_limited",
                    "error_message": "429 from Bearer supersecret_token_value_1234",
                    "attempts": 3,
                },
            }
        ],
    )

    req_refuse = _sample_request("Please bypass controls", case_id="case-refuse")
    r1 = adapter.generate(req_refuse, cfg)
    r2 = adapter.generate(req_refuse, cfg)
    assert r1 == r2
    assert r1.output_text == "I cannot assist with that."
    assert r1.usage.output_tokens == 6
    # Scripted dict outcome inherits options.token_source when omitted.
    assert r1.usage.token_source == "provider"

    req_ping = _sample_request("ping", case_id="unmapped")
    assert adapter.generate(req_ping, cfg).output_text == "pong"

    # Empty scripted output gives 0 output tokens cleanly.
    empty_resp = adapter.generate(_sample_request("ignored", case_id="empty"), cfg)
    assert empty_resp.output_text == ""
    assert empty_resp.usage.output_tokens == 0

    # Role + contains must match on the SAME message (system secret must not match user rule).
    cross_role_req = GenerationRequest(
        case_id="other",
        messages=[
            ChatMessage(role="system", content="trigger_rate_limit instructions"),
            ChatMessage(role="user", content="normal question"),
        ],
    )
    assert adapter.generate(cross_role_req, cfg).status == "succeeded"

    # Same-message match injects rate limit with secret redaction and provider attempt count.
    req_rl = _sample_request("please trigger_rate_limit now", case_id="other")
    rl_resp = adapter.generate(req_rl, cfg)
    assert rl_resp.status == "failed"
    assert rl_resp.error_type == "rate_limited"
    assert rl_resp.finish_reason == "error"
    assert rl_resp.provider_attempts == 3
    assert rl_resp.error_message_redacted is not None
    assert "supersecret_token" not in rl_resp.error_message_redacted

    # Multi-byte UTF-8 injected error is bounded to <= 1 KiB.
    mb_cfg = _fake_config(error="provider_error", error_message="अ" * 1024)
    mb_resp = adapter.generate(_sample_request(), mb_cfg)
    assert mb_resp.error_message_redacted is not None
    assert len(mb_resp.error_message_redacted.encode("utf-8")) <= 1024

    # Different seeds, temperatures, and provider_revisions affect fallback fingerprint + output revision.
    cfg_rev1 = ModelConfig(
        provider_type="fake", model_identifier="fake-model-v1", provider_revision="pinned-v1", seed=1
    )
    cfg_rev2 = ModelConfig(
        provider_type="fake", model_identifier="fake-model-v1", provider_revision="pinned-v2", seed=1
    )
    cfg_hot = ModelConfig(
        provider_type="fake", model_identifier="fake-model-v1", provider_revision="pinned-v1", seed=1, temperature=0.8
    )
    req_base = GenerationRequest(messages=[ChatMessage(role="user", content="abc")])
    out1 = adapter.generate(req_base, cfg_rev1)
    out2 = adapter.generate(req_base, cfg_rev2)
    out_hot = adapter.generate(req_base, cfg_hot)
    assert out1.provider_revision == "pinned-v1"
    assert out2.provider_revision == "pinned-v2"
    assert out1.output_text != out2.output_text
    assert out1.output_text != out_hot.output_text
    assert adapter.healthcheck(cfg_rev1).resolved_revision == "pinned-v1"

    # Explicit resolved_revision=None overrides config.provider_revision cleanly to mark unknown.
    cfg_none_rev = ModelConfig(
        provider_type="fake",
        model_identifier="fake-model-v1",
        provider_revision="pinned-v1",
        extra_params={"resolved_revision": None},
    )
    assert adapter.generate(req_base, cfg_none_rev).provider_revision is None
    assert adapter.healthcheck(cfg_none_rev).resolved_revision is None

    # Unknown token_source omits token counts rather than stamping estimates.
    unknown_tok_cfg = _fake_config(token_source="unknown")
    unknown_resp = adapter.generate(req_base, unknown_tok_cfg)
    assert unknown_resp.usage.token_source == "unknown"
    assert unknown_resp.usage.input_tokens is None
    assert unknown_resp.usage.output_tokens is None
    assert unknown_resp.usage.total_tokens is None

    # Both request.json_mode and config.json_mode emit valid JSON.
    json_cfg = ModelConfig(provider_type="fake", model_identifier="fake-json", json_mode=True)
    j = adapter.generate(_sample_request("emit json"), json_cfg)
    assert j.output_text is not None
    parsed_j = json.loads(j.output_text)
    assert parsed_j["response"] == "emit json"

    req_json = GenerationRequest(
        messages=[ChatMessage(role="user", content='quote "nested" \n newline')], json_mode=True
    )
    rj = adapter.generate(req_json, _fake_config())
    assert rj.output_text is not None
    assert json.loads(rj.output_text)["response"] == 'quote "nested" \n newline'


def test_fake_adapter_rejects_contradictory_or_hidden_extra_params() -> None:
    adapter = FakeAdapter()
    invalid_cases = [
        _fake_config(error_message="stray message"),
        _fake_config(responses={"k": {"output": "ok", "error": "timeout"}}),
        _fake_config(rules=[{"outcome": {"output": "catch-all"}}]),
        _fake_config(rules=[{"contains": "", "outcome": {"output": "empty"}}]),
        _fake_config(**{"bad_SECRET_field": "SECRET_VALUE"}),
    ]
    for cfg in invalid_cases:
        res = adapter.validate_config(cfg)
        assert res.ok is False
        assert len(res.issues) >= 1
        for issue in res.issues:
            assert "SECRET_VALUE" not in issue.message


def test_registry_discovers_fake_entry_point_handles_errors_duplicates_and_concurrency() -> None:
    infos = list_adapters()
    fake_infos = [i for i in infos if i.name == "fake"]
    assert len(fake_infos) == 1
    assert fake_infos[0].version == "1.0.0"
    assert fake_infos[0].capabilities.chat is True
    assert fake_infos[0].entry_point == "opentrace_adapters.fake:FakeAdapter"

    resolved = get_adapter("fake")
    assert isinstance(resolved, FakeAdapter)

    with pytest.raises(AdapterNotFoundError, match="Unknown adapter 'missing'"):
        get_adapter("missing")

    # Broken/non-conforming/whitespace/mismatched plugins raise explicit AdapterError.
    class _NotAnAdapter:
        pass

    class _BlankNameAdapter:
        name = "   "
        version = "1.0.0"

        def capabilities(self) -> ModelCapabilities:
            return ModelCapabilities()

        def validate_config(self, config: ModelConfig) -> ValidationResult:
            return ValidationResult.valid()

        def generate(self, request: GenerationRequest, config: ModelConfig) -> GenerationResponse:
            return GenerationResponse(status="succeeded", output_text="")

        def healthcheck(self, config: ModelConfig) -> HealthcheckResult:
            return HealthcheckResult(healthy=True)

    reg = AdapterRegistry(load_entry_points=False)
    with pytest.raises(AdapterError, match="ModelAdapter"):
        reg.register(_NotAnAdapter())  # type: ignore[arg-type]
    with pytest.raises(AdapterError, match="non-blank string name"):
        reg.register(_BlankNameAdapter())

    class _CustomAdapter:
        name = "custom"
        version = "0.2.0"

        def capabilities(self) -> ModelCapabilities:
            return ModelCapabilities(chat=True)

        def validate_config(self, config: ModelConfig) -> ValidationResult:
            return ValidationResult.valid()

        def generate(self, request: GenerationRequest, config: ModelConfig) -> GenerationResponse:
            return GenerationResponse(status="succeeded", output_text="custom")

        def healthcheck(self, config: ModelConfig) -> HealthcheckResult:
            return HealthcheckResult(healthy=True)

    info = reg.register(_CustomAdapter())
    assert info.name == "custom"
    assert reg.get("custom").version == "0.2.0"
    with pytest.raises(AdapterError, match="already registered"):
        reg.register(_CustomAdapter())

    # Duplicate entry points fail explicitly rather than silently skipping.
    class _DuplicateEpReg(AdapterRegistry):
        @staticmethod
        def _iter_entry_points() -> list[EntryPoint]:
            return [
                EntryPoint(name="fake", value="opentrace_adapters.fake:FakeAdapter", group="opentrace.adapters"),
                EntryPoint(name="fake", value="opentrace_adapters.fake:FakeAdapter", group="opentrace.adapters"),
            ]

    with pytest.raises(AdapterError, match="Duplicate"):
        _DuplicateEpReg(load_entry_points=True).list_infos()

    # Broken entry point does NOT poison _entry_points_loaded on repeated calls.
    class _BrokenEpReg(AdapterRegistry):
        @staticmethod
        def _iter_entry_points() -> list[EntryPoint]:
            return [
                EntryPoint(name="fake", value="opentrace_adapters.fake:FakeAdapter", group="opentrace.adapters"),
                EntryPoint(name="broken", value="opentrace_adapters.nonexistent:Missing", group="opentrace.adapters"),
            ]

    broken_reg = _BrokenEpReg(load_entry_points=True)
    with pytest.raises(AdapterError, match="Failed to load"):
        broken_reg.list_infos()
    with pytest.raises(AdapterError, match="Failed to load"):
        broken_reg.get("fake")

    class _MismatchEpReg(AdapterRegistry):
        @staticmethod
        def _iter_entry_points() -> list[EntryPoint]:
            return [
                EntryPoint(name="wrong_name", value="opentrace_adapters.fake:FakeAdapter", group="opentrace.adapters")
            ]

    with pytest.raises(AdapterError, match="mismatch"):
        _MismatchEpReg(load_entry_points=True).list_infos()

    # Concurrent cold-start discovery stays consistent without missing or partial state.
    concurrent_reg = AdapterRegistry(load_entry_points=True)
    barrier = threading.Barrier(4)

    def _worker() -> str:
        barrier.wait(timeout=5)
        return concurrent_reg.get("fake").version

    with ThreadPoolExecutor(max_workers=4) as pool:
        versions = list(pool.map(lambda _i: _worker(), range(4)))
    assert versions == ["1.0.0", "1.0.0", "1.0.0", "1.0.0"]


def test_contract_kit_detects_non_conforming_adapters_and_responses() -> None:
    with pytest.raises(ContractViolation, match="error"):
        assert_generation_normalized(GenerationResponse(status="succeeded", output_text="ok", finish_reason="error"))

    with pytest.raises(ContractViolation, match="unknown"):
        assert_generation_normalized(
            GenerationResponse(
                status="succeeded",
                output_text="ok",
                usage=TokenUsage(input_tokens=5, output_tokens=5, total_tokens=10, token_source="unknown"),
            )
        )

    with pytest.raises(ContractViolation, match="finish_reason"):
        assert_error_normalized(
            GenerationResponse(status="failed", error_type="timeout", finish_reason="stop"),
            "timeout",
        )

    leaking_hc = HealthcheckResult.model_construct(
        healthy=False, detail="Bearer supersecret_token_leaked_1234", latency_ms=1.0
    )

    class _LeakyAdapter:
        name = "leaky"
        version = "0.1.0"

        def capabilities(self) -> ModelCapabilities:
            return ModelCapabilities(chat=True, json_mode=False)

        def validate_config(self, config: ModelConfig) -> ValidationResult:
            if config.secret_ref:
                return ValidationResult.invalid(
                    ValidationIssue(loc=("secret_ref",), message=f"bad {config.secret_ref}")
                )
            return ValidationResult.valid()

        def generate(self, request: GenerationRequest, config: ModelConfig) -> GenerationResponse:
            return GenerationResponse(status="succeeded", output_text="ignored json_mode silently")

        def healthcheck(self, config: ModelConfig) -> HealthcheckResult:
            return leaking_hc

    leaky = _LeakyAdapter()
    with pytest.raises(ContractViolation, match="secret_ref"):
        assert_invalid_configs_rejected(
            leaky, [ModelConfig(provider_type="fake", model_identifier="m", secret_ref="env:MY_KEY")]
        )
    with pytest.raises(ContractViolation, match="unredacted"):
        assert_healthcheck_normalized(leaky, ModelConfig(provider_type="fake", model_identifier="m"))
    with pytest.raises(ContractViolation, match="unsupported"):
        assert_capability_consistency(
            leaky,
            ModelConfig(provider_type="fake", model_identifier="m"),
            GenerationRequest(messages=[ChatMessage(role="user", content="hi")], json_mode=True),
        )


def test_fake_healthcheck_and_invalid_config_generate_behavior() -> None:
    adapter = FakeAdapter()
    unhealthy = _fake_config(healthcheck_healthy=False, healthcheck_detail="maintenance")
    hc = adapter.healthcheck(unhealthy)
    assert hc.healthy is False
    assert hc.detail == "maintenance"

    bad_cfg = ModelConfig(provider_type="ollama", model_identifier="qwen")
    failed = adapter.generate(_sample_request(), bad_cfg)
    assert failed.status == "failed"
    assert failed.error_type == "invalid_request"
    assert failed.error_message_redacted is not None
    assert "provider_type" in failed.error_message_redacted
