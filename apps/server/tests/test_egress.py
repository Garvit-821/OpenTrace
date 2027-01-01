"""Unit tests for outbound egress validation and DNS-rebinding defense (M5-01, D-011)."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from opentrace_server.errors import ApiError
from opentrace_server.security.egress import Resolver, parse_allowlist, validate_endpoint_url


def _static_resolver(mapping: dict[str, tuple[str, ...]]) -> Resolver:
    def _resolve(host: str, _port: int) -> tuple[str, ...]:
        if host not in mapping:
            raise ApiError(422, "egress_denied", "DNS lookup failed.")
        return mapping[host]

    return _resolve


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "https://169.254.169.254/latest/meta-data/",
        "https://169.254.0.5/info",
        "https://[::ffff:169.254.169.254]/v1",
        "https://[fe80::1]/v1",
        "https://[fd00:ec2::254]/latest/api/token",
        "https://100.100.100.200/latest/meta-data",
        "https://metadata.google.internal/computeMetadata/v1/",
        "https://metadata.goog/computeMetadata/v1/",
        "https://metadata/v1",
    ],
)
def test_blocks_cloud_metadata_and_link_local_by_default(bad_url: str) -> None:
    with pytest.raises(ApiError) as exc_info:
        validate_endpoint_url(bad_url, endpoint_scope="remote", resolve_dns=False)
    assert exc_info.value.code == "egress_denied"
    # Metadata ranges stay denied even if an allowlist attempts to include them.
    with pytest.raises(ApiError) as allowlist_exc:
        validate_endpoint_url(
            bad_url,
            endpoint_scope="remote",
            allowlist="169.254.0.0/16,100.100.100.200,fe80::/10,fd00:ec2::254,metadata.google.internal",
            resolve_dns=False,
        )
    assert allowlist_exc.value.code == "egress_denied"


def test_blocks_dns_resolution_to_metadata_private_or_loopback() -> None:
    resolver = _static_resolver(
        {
            "rebind-imds.example": ("169.254.169.254",),
            "rebind-v6.example": ("::ffff:169.254.169.254",),
            "rebind-mixed.example": ("93.184.216.34", "169.254.169.254"),
            "rebind-private.example": ("10.0.1.5",),
            "rebind-loopback.example": ("127.0.0.1",),
            "public-llm.example": ("93.184.216.34",),
        }
    )
    for host in (
        "rebind-imds.example",
        "rebind-v6.example",
        "rebind-mixed.example",
        "rebind-private.example",
        "rebind-loopback.example",
    ):
        with pytest.raises(ApiError) as exc_info:
            validate_endpoint_url(f"https://{host}/v1", endpoint_scope="remote", resolver=resolver)
        assert exc_info.value.code == "egress_denied"

    ok = validate_endpoint_url("https://public-llm.example/v1/", endpoint_scope="remote", resolver=resolver)
    assert ok.url == "https://public-llm.example/v1"
    assert ok.resolved_ips == ("93.184.216.34",)


def test_local_scope_requires_loopback_addresses() -> None:
    resolver = _static_resolver(
        {
            "localhost": ("127.0.0.1", "::1"),
            "evil-localhost.example": ("93.184.216.34",),
        }
    )
    ok = validate_endpoint_url("http://localhost:11434/", endpoint_scope="local", resolver=resolver)
    assert ok.url == "http://localhost:11434"
    assert ok.resolved_ips == ("127.0.0.1", "::1")

    with pytest.raises(ApiError) as exc_info:
        validate_endpoint_url("http://evil-localhost.example:11434", endpoint_scope="local", resolver=resolver)
    assert exc_info.value.code == "egress_denied"


def test_allowlist_controls_private_and_host_restrictions() -> None:
    resolver = _static_resolver(
        {
            "vllm.internal": ("10.20.1.8",),
            "sub.trusted.example": ("93.184.216.34",),
            "other.example": ("93.184.216.35",),
            "10.20.1.9": ("10.20.1.9",),
        }
    )
    allowlist = "vllm.internal:8000, *.trusted.example, 10.20.0.0/16"
    assert len(parse_allowlist(allowlist)) == 3

    internal_http = validate_endpoint_url(
        "http://vllm.internal:8000/v1", endpoint_scope="remote", allowlist=allowlist, resolver=resolver
    )
    assert internal_http.allowlist_matched is True

    wildcard = validate_endpoint_url(
        "https://sub.trusted.example/v1", endpoint_scope="remote", allowlist=allowlist, resolver=resolver
    )
    assert wildcard.allowlist_matched is True

    cidr_ip = validate_endpoint_url(
        "https://10.20.1.9/v1", endpoint_scope="remote", allowlist=allowlist, resolver=resolver
    )
    assert cidr_ip.allowlist_matched is True

    # Non-allowlisted hosts are rejected when allowlist is configured.
    with pytest.raises(ApiError) as denied:
        validate_endpoint_url(
            "https://other.example/v1", endpoint_scope="remote", allowlist=allowlist, resolver=resolver
        )
    assert denied.value.code == "egress_denied"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "ftp://api.example.com/v1",
        "http://public.example.com/v1",
        "https://user:pass@api.example.com/v1",
        "https://api.example.com/v1#frag",
        "https://api.example.com/v1\x00",
    ],
)
def test_rejects_invalid_or_insecure_remote_urls(bad_url: str) -> None:
    resolver = _static_resolver({"public.example.com": ("93.184.216.34",), "api.example.com": ("93.184.216.34",)})
    with pytest.raises(ApiError) as exc_info:
        validate_endpoint_url(bad_url, endpoint_scope="remote", resolver=resolver)
    assert exc_info.value.code == "egress_denied"


@pytest.mark.integration
def test_non_admin_cannot_create_remote_model_endpoint(
    owner: TestClient,
    login_as: Callable[[str, str], TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("opentrace_server.security.egress.default_dns_resolver", lambda _h, _p: ("93.184.216.34",))
    proj = owner.post("/api/v1/projects", json={"name": "Egress Authz"})
    assert proj.status_code == 201, proj.text
    project_id = proj.json()["id"]

    pw = "correct horse battery staple"
    invited = owner.post(
        "/api/v1/members", json={"email": "egress-member@example.com", "password": pw, "role": "member"}
    )
    assert invited.status_code == 201, invited.text
    member = login_as("egress-member@example.com", pw)

    denied = member.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "Blocked Remote",
            "provider_type": "openai_compatible",
            "model_identifier": "gpt-4o",
            "endpoint_url": "https://api.example.com/v1",
            "endpoint_scope": "remote",
        },
    )
    assert denied.status_code == 403

    allowed = owner.post(
        f"/api/v1/projects/{project_id}/models",
        json={
            "name": "Allowed Remote",
            "provider_type": "openai_compatible",
            "model_identifier": "gpt-4o",
            "endpoint_url": "https://api.example.com/v1",
            "endpoint_scope": "remote",
        },
    )
    assert allowed.status_code == 201, allowed.text
