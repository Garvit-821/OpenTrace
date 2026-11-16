# OpenTrace

Self-hosted evaluation and observability for LLM behaviour. Run the same immutable test suite against a base and a candidate model, see exactly which cases changed and why, and gate releases in CI. Everything runs on your own machine or infrastructure.

> **Status: pre-alpha, under construction.** The repository holds the engineering foundation: specification, task graph, tooling and CI. The product itself (API, worker, dashboard, SDK) is being built milestone by milestone and is **not usable yet**. Live progress: [`.engineering/progress.md`](.engineering/progress.md).

> **Naming:** "OpenTrace", `opentrace-llm`, `opentrace-server` and the `opentrace` command are provisional working names. They have not been cleared for trademark or package-registry availability (PRD §14.1).

## What it will do (v0.1 scope)

- **Evaluate:** versioned datasets (JSONL/CSV), deterministic checks, refusal classification that keeps `uncertain` separate, JSON validation, and an optional LLM judge with explicit consent for remote judges.
- **Compare:** paired, case-level comparisons between explicit run targets, with coverage and exclusions always shown. No single vanity score.
- **Gate:** versioned regression policies with `pass` / `warn` / `fail` / `inconclusive` decisions and stable CLI exit codes.
- **Observe:** a Python SDK for runtime model-call metadata. Prompt and response content is **not** captured unless the project allows it and the call opts in.
- **Run anywhere you control:** Docker Compose, PostgreSQL, Redis, and adapters for Transformers, Ollama and OpenAI-compatible endpoints.

The product specification is [`docs/PRD.md`](docs/PRD.md), refined by [`docs/decisions.md`](docs/decisions.md) and [`docs/architecture.md`](docs/architecture.md).

## Developing

See [`docs/development.md`](docs/development.md) (macOS, Linux and WSL2, no Docker needed):

```bash
python3 tools/envcheck.py
make install
python3 tools/devservices.py start
make check
```

Contributions: [`CONTRIBUTING.md`](CONTRIBUTING.md). Security reports: [`SECURITY.md`](SECURITY.md).

## License

[Apache License 2.0](LICENSE). Dependency and dataset licenses are reviewed before release.
