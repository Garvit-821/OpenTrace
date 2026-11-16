# Contributing to OpenTrace

Thank you for helping. The bar is simple: a change is done when its behaviour is specified, tested and verified against real services. "The code exists" is not enough.

## Setup

Follow [`docs/development.md`](docs/development.md). In short:

```bash
python3 tools/envcheck.py      # tells you exactly what is missing
make install
python3 tools/devservices.py start
make check                     # every gate CI runs
```

## How work is organised

- **Specification:** [`docs/PRD.md`](docs/PRD.md) is the product baseline. [`docs/decisions.md`](docs/decisions.md) holds dated clarifications that override it, and [`docs/architecture.md`](docs/architecture.md) holds the data model, flows and API. If your change contradicts them, change the doc in the same pull request and say why.
- **Tasks:** live in `.engineering/graph.json` with dependencies and acceptance criteria. `python3 tools/eng.py ready` lists what can start. State changes go through `tools/eng.py`, never by hand.
- **Process:** [`docs/engineering-protocol.md`](docs/engineering-protocol.md) describes the loop: specify, implement, verify, review, repair, integrate, record.

## Expectations for a change

- **Keep it small:** the smallest complete change. No speculative options or abstractions, and no new dependency for a few lines.
- **Never cut:** input validation, authorization, privacy, recovery or accessibility.
- **Test what matters:** new non-trivial logic gets a test that fails when the behaviour breaks. A mock proves only the mocked contract.
- **Report honestly:**
  - Never weaken, skip or relabel a failing check to get green.
  - Missing hardware or services means "unverified", not "passed".
- **Untrusted inputs:** dataset rows, model outputs and provider errors are untrusted data. Never execute them, and keep them out of logs unless content capture allows it.

## Commits and pull requests

- Conventional commit subjects: `feat(server): …`, `fix(core): …`, `test: …`, `docs: …`, `build: …`, `ci: …`, `chore: …`.
- One focused change per commit. Do not mix refactors into feature commits.
- `make check` must pass. CI also runs Python 3.11 and 3.12, PostgreSQL and Redis integration tests, and dependency and secret scans.

## License

By contributing you agree that your contributions are licensed under the Apache License 2.0 ([`LICENSE`](LICENSE)).
