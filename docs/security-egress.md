# Remote Endpoint Egress Policy

OpenTrace validates outbound LLM endpoint URLs at configuration time and before making outbound model requests (`D-011`, `SEC-09`).

## Default rules

- **Local endpoints (`endpoint_scope="local"`)** must resolve strictly to loopback addresses (`127.0.0.0/8` or `::1`). Hostnames resolving to public or private LAN/metadata addresses are rejected with `422 egress_denied`.
- **Remote endpoints (`endpoint_scope="remote"`)** require an active workspace `owner` or `admin` role, must use `https://` by default, and cannot contain embedded URL credentials or fragments.
- **Unconditionally blocked addresses**: Cloud metadata and link-local ranges (`169.254.0.0/16`, `169.254.169.254`, `fe80::/10`, `fd00:ec2::254`, `100.100.100.200`, `metadata.google.internal`, `metadata.goog`), unspecified (`0.0.0.0/8`, `::/128`), and multicast/reserved ranges are always blocked—including when returned via DNS resolution or IPv4-mapped IPv6 addresses (`::ffff:169.254.169.254`), and cannot be overridden by any allowlist.
- **Private / non-public targets**: Loopback, RFC 1918 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), shared address space (`100.64.0.0/10`), and IPv6 ULA (`fc00::/7`) are blocked for `remote` endpoints unless matched by `OPENTRACE_EGRESS_ALLOWLIST`.

## Configuring `OPENTRACE_EGRESS_ALLOWLIST`

Set `OPENTRACE_EGRESS_ALLOWLIST` to a comma-separated list of allowed hostnames, `host:port` entries, wildcard suffixes (`*.example.com`), IPs, or CIDRs:

```bash
OPENTRACE_EGRESS_ALLOWLIST=vllm.internal:8000,10.20.0.0/16,*.trusted-llm.example
```

When `OPENTRACE_EGRESS_ALLOWLIST` is non-empty:

1. Remote endpoints must match at least one allowlist entry (either by hostname/suffix or across every resolved IP address).
2. Explicitly allowlisted private hosts may use `http://` or `https://` inside isolated private networks.
3. Metadata, link-local, unspecified, and multicast targets remain blocked unconditionally.
