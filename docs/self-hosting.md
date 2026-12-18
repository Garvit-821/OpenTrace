# Self-hosting OpenTrace

OpenTrace ships as a single-origin self-hosted stack orchestrated by Docker Compose. For contributor workstation setup without Docker, see [`development.md`](development.md).

## Architecture and services

[`deploy/docker-compose.yml`](../deploy/docker-compose.yml) defines five services:

| Service | Image / role | Persistent storage | Notes |
|---|---|---|---|
| `api` | Built from [`deploy/containers/Dockerfile`](../deploy/containers/Dockerfile) | `opentrace_artifacts` | Runs database migrations on startup, serves `/api/v1` and built web SPA (`OPENTRACE_WEB_DIST=/app/web/dist`), binds `127.0.0.1:8000` |
| `worker` | Built from the same image | `opentrace_artifacts` | Executes queued inference and evaluation jobs (`opentrace-server worker --queue inference`) |
| `scheduler` | Built from the same image | None (stateless, read-only FS) | Dispatches outbox events, lease recovery, and retention sweeps (`opentrace-server scheduler`) |
| `postgres` | `postgres:16-alpine` | `opentrace_pgdata` | PostgreSQL 16 system of record (internal network only) |
| `redis` | `redis:7-alpine` | `opentrace_redisdata` | Job broker and rate-limit counters (internal network only) |

> **Milestone status:** `api`, `postgres`, `redis`, the multi-stage container build, and database migrations are live in M1. The `worker` and `scheduler` CLI subcommands (`opentrace-server worker` and `scheduler`, plus dedicated `control` queue separation per `docs/architecture.md` §1) arrive in M2-08, so M1 operators should start only `postgres`, `redis`, and `api` as shown below. Live Docker Compose runtime smoke verification remains recorded as `unverified` on hosts without Docker.

## 1. Generate secrets outside version control

Compose intentionally defines **no default passwords or signing secrets** (`${OPENTRACE_SECRET_KEY:?...}` and `${POSTGRES_PASSWORD:?...}` fail fast if unset).

1. Generate a baseline `.env` file (`0600` permissions) using `opentrace init` (either from a workspace checkout via `uv run opentrace init ...` after `uv sync --package opentrace-llm`, or `pip install opentrace-llm`):

   ```bash
   uv run opentrace init --path .env --base-url https://opentrace.example.com
   ```

   For local evaluation on plain HTTP localhost, use `--base-url http://localhost:8000` (session cookies only omit the `Secure` attribute on loopback `http://localhost` / `http://127.0.0.1`). Because `opentrace init` defaults to `OPENTRACE_ENV=development`, change `OPENTRACE_ENV=production` in `.env` for live deployments.

2. Add a generated URL-safe database password (avoid reserved URL characters such as `@`, `:`, `/`, `?`, `#`, `%` if choosing your own, as `DATABASE_URL` interpolates it directly):

   ```bash
   python3 -c 'import secrets; print("POSTGRES_PASSWORD=" + secrets.token_hex(24))' >> .env
   ```

   Never commit `.env` (`.gitignore` excludes `.env`). Note that [`deploy/docker-compose.yml`](../deploy/docker-compose.yml) sets `DATABASE_URL` and `REDIS_URL` inside container environments from `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, and internal hostnames `postgres` / `redis`.

## 2. Build and start the stack

From the repository root, validate the Compose configuration and start the active M1 services (`postgres`, `redis`, and `api`; starting `worker` or `scheduler` before `M2-08` will exit because those subcommands land in `M2-08`):

```bash
docker compose --env-file .env -f deploy/docker-compose.yml config --quiet
docker compose --env-file .env -f deploy/docker-compose.yml up -d --build postgres redis api
```

Once `M2-08` is landed, omit the trailing service list (`up -d --build`) to bring up `worker` and `scheduler` as well.

Check service health:

```bash
docker compose --env-file .env -f deploy/docker-compose.yml ps
curl -fsS http://127.0.0.1:8000/api/v1/health/ready
```

## 3. Complete initial owner setup and unset the bootstrap token

1. Open `OPENTRACE_BASE_URL` in your browser (or call `POST /api/v1/setup`) and submit the `OPENTRACE_BOOTSTRAP_TOKEN` from `.env` to create the first owner account and workspace.
2. Remove `OPENTRACE_BOOTSTRAP_TOKEN` from `.env` once setup succeeds, then recreate running services so no container retains the one-time token:

   ```bash
   docker compose --env-file .env -f deploy/docker-compose.yml up -d postgres redis api
   ```

## Security defaults

- **Non-root execution:** Application containers run as `10001:10001` (`opentrace`), drop all Linux capabilities (`cap_drop: [ALL]`), forbid privilege escalation (`no-new-privileges:true`), use read-only root filesystems with bounded `tmpfs` `/tmp`, and mount only the artifact volume where required (`api` and `worker`).
- **Reverse proxy & TLS:** `api` binds `127.0.0.1:8000` by default. Put a TLS-terminating reverse proxy (Caddy, nginx, or Traefik) in front of it for network-accessible installations and match `OPENTRACE_BASE_URL` to the public HTTPS URL.
- **No content capture by default:** `OPENTRACE_CONTENT_CAPTURE_DEFAULT` defaults to `false`.
- **Single-origin UI:** FastAPI serves built SPA assets with `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, and strict CSP (`default-src 'self'`).

## Backups and upgrades

- Back up `opentrace_pgdata` (`docker compose --env-file .env -f deploy/docker-compose.yml exec -T postgres pg_dump -U "${POSTGRES_USER:-opentrace}" "${POSTGRES_DB:-opentrace}"`) alongside the `opentrace_artifacts` named volume.
- On container upgrades, `api` runs `opentrace-server migrate upgrade` before accepting HTTP traffic.
