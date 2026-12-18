# syntax=docker/dockerfile:1

FROM node:24-alpine AS web-builder
WORKDIR /src
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable

COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/web/package.json apps/web/package.json
RUN corepack pnpm install --frozen-lockfile --ignore-scripts

COPY apps/web/ apps/web/
RUN corepack pnpm -C apps/web build


FROM python:3.12-slim AS py-builder
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
WORKDIR /src

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

COPY pyproject.toml uv.lock .python-version ./
COPY packages/ packages/
COPY apps/server/ apps/server/

RUN uv sync --frozen --no-dev --no-editable --package opentrace-server


FROM python:3.12-slim AS runtime
RUN groupadd --gid 10001 opentrace \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin opentrace \
    && mkdir -p /app /var/lib/opentrace/artifacts \
    && chown 10001:10001 /var/lib/opentrace/artifacts

COPY --from=py-builder /app/.venv /app/.venv
COPY --from=web-builder /src/apps/web/dist /app/web/dist

ENV PATH="/app/.venv/bin:$PATH" \
    HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OPENTRACE_WEB_DIST=/app/web/dist \
    OPENTRACE_STORAGE_PATH=/var/lib/opentrace/artifacts

WORKDIR /app
USER 10001:10001
EXPOSE 8000

CMD ["opentrace-server", "api", "--host", "0.0.0.0", "--port", "8000"]
