"""Outbound egress validation and SSRF/DNS-rebinding protection (D-011, SEC-09, M5-01)."""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from opentrace_server.errors import ApiError

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
Resolver = Callable[[str, int], Sequence[str]]

_METADATA_HOSTNAMES = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
    }
)

# Metadata, link-local, unspecified, and multicast ranges are blocked unconditionally,
# even when an administrator configures OPENTRACE_EGRESS_ALLOWLIST.
_ALWAYS_BLOCKED_NETWORKS: tuple[IpNetwork, ...] = (
    ipaddress.ip_network("169.254.0.0/16"),  # IPv4 link-local & cloud IMDS (169.254.169.254)
    ipaddress.ip_network("100.100.100.200/32"),  # Alibaba Cloud metadata
    ipaddress.ip_network("0.0.0.0/8"),  # Unspecified / "this host"
    ipaddress.ip_network("224.0.0.0/4"),  # Multicast
    ipaddress.ip_network("240.0.0.0/4"),  # Reserved / broadcast
    ipaddress.ip_network("::/128"),  # IPv6 unspecified
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
    ipaddress.ip_network("ff00::/8"),  # IPv6 multicast
    ipaddress.ip_network("fd00:ec2::254/128"),  # AWS IPv6 IMDSv2
)

_LOOPBACK_NETWORKS: tuple[IpNetwork, ...] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
)

_PRIVATE_NETWORKS: tuple[IpNetwork, ...] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # Shared address space / CGNAT
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),  # IETF protocol assignments
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),  # Benchmarking
    ipaddress.ip_network("fc00::/7"),  # IPv6 unique local
)

_HOST_PORT_RE = re.compile(r"^\[([^\]]+)\](?::(\d+))?$")


@dataclass(frozen=True)
class AllowlistRule:
    """Single parsed allowlist entry from OPENTRACE_EGRESS_ALLOWLIST."""

    network: IpNetwork | None = None
    hostname: str | None = None
    wildcard_suffix: str | None = None
    port: int | None = None


@dataclass(frozen=True)
class ValidatedEndpoint:
    """Normalized endpoint URL together with its DNS-resolved addresses."""

    url: str
    scheme: Literal["http", "https"]
    hostname: str
    port: int
    resolved_ips: tuple[str, ...]
    allowlist_matched: bool


def _unwrap_ip(ip_obj: IpAddress) -> IpAddress:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return ip_obj.ipv4_mapped
    return ip_obj


def parse_ip_literal(value: str) -> IpAddress | None:
    cleaned = value.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    cleaned = cleaned.split("%", 1)[0]
    try:
        return _unwrap_ip(ipaddress.ip_address(cleaned))
    except ValueError:
        return None


def is_always_blocked_ip(ip_obj: IpAddress) -> bool:
    unwrapped = _unwrap_ip(ip_obj)
    return any(unwrapped in net for net in _ALWAYS_BLOCKED_NETWORKS)


def is_loopback_ip(ip_obj: IpAddress) -> bool:
    unwrapped = _unwrap_ip(ip_obj)
    return any(unwrapped in net for net in _LOOPBACK_NETWORKS)


def is_private_or_special_ip(ip_obj: IpAddress) -> bool:
    unwrapped = _unwrap_ip(ip_obj)
    if is_always_blocked_ip(unwrapped) or is_loopback_ip(unwrapped):
        return True
    if any(unwrapped in net for net in _PRIVATE_NETWORKS):
        return True
    return not unwrapped.is_global


def parse_allowlist(raw: str | Sequence[str] | None) -> tuple[AllowlistRule, ...]:
    """Parse comma-separated hosts, wildcard domains (`*.example.com`), IPs, or CIDRs."""
    if raw is None:
        return ()
    tokens = [part.strip() for part in raw.split(",")] if isinstance(raw, str) else [str(p).strip() for p in raw]
    rules: list[AllowlistRule] = []
    for token in tokens:
        if not token:
            continue
        # IP or CIDR first (handles bare IPv6 and CIDR cleanly).
        try:
            net = ipaddress.ip_network(token, strict=False)
            rules.append(AllowlistRule(network=net))
            continue
        except ValueError:
            pass

        bracket = _HOST_PORT_RE.fullmatch(token)
        port: int | None = None
        host_part = token
        if bracket:
            host_part = bracket.group(1)
            port = int(bracket.group(2)) if bracket.group(2) else None
            try:
                net = ipaddress.ip_network(host_part, strict=False)
                rules.append(AllowlistRule(network=net, port=port))
                continue
            except ValueError:
                pass
        elif ":" in token:
            candidate_host, candidate_port = token.rsplit(":", 1)
            if candidate_port.isdigit():
                host_part = candidate_host
                port = int(candidate_port)

        normalized = host_part.rstrip(".").lower()
        if not normalized:
            continue
        if normalized.startswith("*."):
            suffix = normalized[2:]
            if suffix:
                rules.append(AllowlistRule(wildcard_suffix=suffix, port=port))
        else:
            rules.append(AllowlistRule(hostname=normalized, port=port))
    return tuple(rules)


def default_dns_resolver(hostname: str, port: int) -> tuple[str, ...]:
    """Resolve `hostname` to unique normalized IP strings via the OS resolver."""
    literal = parse_ip_literal(hostname)
    if literal is not None:
        return (str(literal),)
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        raise ApiError(422, "egress_denied", "Endpoint hostname could not be resolved.") from None
    seen: list[str] = []
    for _family, _socktype, _proto, _canonname, sockaddr in infos:
        raw_ip = str(sockaddr[0])
        parsed = parse_ip_literal(raw_ip)
        if parsed is None:
            continue
        text = str(parsed)
        if text not in seen:
            seen.append(text)
    if not seen:
        raise ApiError(422, "egress_denied", "Endpoint hostname returned no routable addresses.")
    return tuple(seen)


def _rule_matches_host(rule: AllowlistRule, hostname: str, port: int) -> bool:
    if rule.port is not None and rule.port != port:
        return False
    if rule.hostname is not None:
        return hostname == rule.hostname
    if rule.wildcard_suffix is not None:
        return hostname.endswith(f".{rule.wildcard_suffix}")
    return False


def _rule_matches_ip(rule: AllowlistRule, ip_obj: IpAddress, port: int) -> bool:
    if rule.port is not None and rule.port != port:
        return False
    if rule.network is None:
        return False
    unwrapped = _unwrap_ip(ip_obj)
    return unwrapped.version == rule.network.version and unwrapped in rule.network


def validate_endpoint_url(
    url: str,
    *,
    endpoint_scope: Literal["local", "remote"],
    allowlist: str | Sequence[str] | None = None,
    resolve_dns: bool = True,
    resolver: Resolver | None = None,
) -> ValidatedEndpoint:
    """Validate URL syntax, TLS/scheme, metadata denial, allowlists, and resolved IPs (D-011)."""
    if not isinstance(url, str) or not url.strip():
        raise ApiError(422, "egress_denied", "Endpoint URL must not be empty.")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise ApiError(422, "egress_denied", "Endpoint URL contains invalid control characters.")

    cleaned = url.strip()
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ApiError(422, "egress_denied", "Endpoint URL must use http or https.")
    if parsed.username is not None or parsed.password is not None:
        raise ApiError(422, "egress_denied", "Endpoint URL must not embed credentials.")
    if parsed.fragment:
        raise ApiError(422, "egress_denied", "Endpoint URL must not contain a fragment.")
    if not parsed.hostname:
        raise ApiError(422, "egress_denied", "Endpoint URL must include a hostname.")

    hostname = parsed.hostname.rstrip(".").lower()
    if not hostname or hostname in _METADATA_HOSTNAMES:
        raise ApiError(422, "egress_denied", "Endpoint host is blocked by egress policy.")

    try:
        explicit_port = parsed.port
    except ValueError:
        raise ApiError(422, "egress_denied", "Endpoint URL has an invalid port.") from None
    port = explicit_port if explicit_port is not None else (443 if scheme == "https" else 80)

    normalized_url = urlunsplit((scheme, parsed.netloc, parsed.path.rstrip("/"), parsed.query, ""))

    rules = parse_allowlist(allowlist)
    literal_ip = parse_ip_literal(hostname)

    if resolve_dns:
        resolve_fn = resolver or default_dns_resolver
        raw_ips = list(resolve_fn(hostname, port))
        if not raw_ips:
            raise ApiError(422, "egress_denied", "Endpoint hostname returned no addresses.")
        resolved: list[IpAddress] = []
        for raw_ip in raw_ips:
            ip_obj = parse_ip_literal(raw_ip)
            if ip_obj is None:
                raise ApiError(422, "egress_denied", "Endpoint resolved to an invalid IP address.")
            resolved.append(ip_obj)
    elif literal_ip is not None:
        resolved = [literal_ip]
    else:
        resolved = []

    for ip_obj in resolved:
        if is_always_blocked_ip(ip_obj):
            raise ApiError(422, "egress_denied", "Endpoint address is blocked by metadata/link-local egress policy.")

    if endpoint_scope == "local":
        if not resolved and literal_ip is None:
            # Syntactic local check without DNS only permits explicit localhost.
            if hostname not in {"localhost"}:
                raise ApiError(422, "egress_denied", "Local endpoints must target loopback addresses.")
        elif any(not is_loopback_ip(ip_obj) for ip_obj in resolved):
            raise ApiError(422, "egress_denied", "Local endpoints must resolve strictly to loopback addresses.")
        return ValidatedEndpoint(
            url=normalized_url,
            scheme=scheme,  # type: ignore[arg-type]
            hostname=hostname,
            port=port,
            resolved_ips=tuple(str(ip_obj) for ip_obj in resolved),
            allowlist_matched=False,
        )

    # endpoint_scope == "remote"
    host_allowlisted = any(_rule_matches_host(rule, hostname, port) for rule in rules)
    all_ips_allowlisted = bool(resolved) and all(
        any(_rule_matches_ip(rule, ip_obj, port) for rule in rules) for ip_obj in resolved
    )
    allowlist_matched = host_allowlisted or all_ips_allowlisted

    if rules and not allowlist_matched:
        raise ApiError(422, "egress_denied", "Endpoint host is not permitted by OPENTRACE_EGRESS_ALLOWLIST.")

    if scheme != "https" and not allowlist_matched:
        raise ApiError(422, "egress_denied", "Remote endpoints must use https.")

    for ip_obj in resolved:
        if is_loopback_ip(ip_obj):
            ip_explicitly_allowlisted = any(_rule_matches_ip(rule, ip_obj, port) for rule in rules)
            if not ip_explicitly_allowlisted:
                raise ApiError(422, "egress_denied", "Remote endpoints cannot target loopback addresses.")
        elif is_private_or_special_ip(ip_obj) and not allowlist_matched:
            raise ApiError(
                422,
                "egress_denied",
                "Remote endpoints cannot target private or non-public addresses without allowlist approval.",
            )

    return ValidatedEndpoint(
        url=normalized_url,
        scheme=scheme,  # type: ignore[arg-type]
        hostname=hostname,
        port=port,
        resolved_ips=tuple(str(ip_obj) for ip_obj in resolved),
        allowlist_matched=allowlist_matched,
    )
