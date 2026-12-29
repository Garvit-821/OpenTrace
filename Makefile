# Local entry points. `make check` runs every gate CI runs and stops at the first failure.
UV ?= uv
PNPM ?= COREPACK_ENABLE_DOWNLOAD_PROMPT=0 corepack pnpm

.PHONY: openapi install check py-check py-lint py-type py-test py311 web-check js-check eng fmt services-start services-stop services-status

install:
	$(UV) sync --all-packages
	$(PNPM) install --frozen-lockfile

check: py-check web-check js-check eng

py-check: py-lint py-type py-test

py-lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .

py-type:
	$(UV) run mypy

py-test:
	$(UV) run pytest -q

# The oldest supported Python, in its own ignored environment.
py311:
	UV_PROJECT_ENVIRONMENT=.venv-3.11 $(UV) sync --all-packages --python 3.11 -q
	UV_PROJECT_ENVIRONMENT=.venv-3.11 $(UV) run --python 3.11 pytest -q

web-check:
	$(PNPM) -C apps/web check

js-check:
	$(PNPM) -C packages/js check
	cd packages/js && npm_config_cache=/tmp/npm-cache npm pack --dry-run

eng:
	python3 tools/eng.py validate --evidence

fmt:
	$(UV) run ruff format .
	$(UV) run ruff check --fix .
	$(PNPM) -C apps/web format
	$(PNPM) -C packages/js format

services-start:
	python3 tools/devservices.py start

services-stop:
	python3 tools/devservices.py stop

services-status:
	python3 tools/devservices.py status

openapi:
	$(UV) run opentrace-server openapi > apps/server/openapi.json
