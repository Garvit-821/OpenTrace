# opentrace-server

OpenTrace self-hosted server: API, persistence, worker and scheduler.

Part of the OpenTrace workspace; see the repository README and [`docs/`](../../docs/).

## Model Registry & Egress Safety (`/api/v1`)

- `POST /api/v1/projects/{project_id}/models` & `GET /api/v1/projects/{project_id}/models` — Register and cursor-list project models together with immutable `v1` version snapshots.
- `GET /api/v1/models/{model_id}`, `PATCH /api/v1/models/{model_id}`, `POST /api/v1/models/{model_id}:archive` — Inspect, update (creating a new immutable `ModelVersion` with updated `config_hash` when execution configuration changes), or archive models.
- `POST /api/v1/models/{model_id}/versions`, `GET /api/v1/models/{model_id}/versions`, `GET /api/v1/model-versions/{version_id}` — Snapshot and retrieve immutable model versions (`revision_pinned`, `config_hash`, `secret_ref_set`).
- `POST /api/v1/models/{model_id}:test` — Re-validate endpoint egress rules at connect time and check adapter health without leaking `secret_ref` credentials.
- `secret_ref` accepts only `env:<NAME>` or `file:<PATH>` references and is never returned or echoed by the API.
- Remote endpoints (`endpoint_scope="remote"`) require workspace admin role and are validated against [`docs/security-egress.md`](../../docs/security-egress.md).
