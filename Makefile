# Single entry point for the platform. Settings: see .env.example.
ENV_FILE := $(if $(wildcard .env),.env,.env.example)
COMPOSE  := docker compose --env-file $(ENV_FILE) -f deploy/docker-compose.yml
UV       ?= uv

.PHONY: up down lint typecheck test simulate latency web-dev web-test

# Build and start TimescaleDB, the API and the dashboard (http://127.0.0.1:8080 by
# default, WEB_HOST_PORT), waiting until all are healthy.
up:
	$(COMPOSE) up --build --detach --wait

# Stop the platform. The DB volume is kept; `make down V=1` removes it too.
down:
	$(COMPOSE) down $(if $(V),--volumes)

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .

typecheck:
	$(UV) run mypy

# The same checks CI runs: ruff, mypy --strict, pytest with Schemathesis and the 80% coverage
# gate (the integration tests need Docker).
test: lint typecheck
	$(UV) run pytest --cov --cov-report=term-missing --cov-report=xml

# Run one idle Simulated node against the running platform. It registers itself on startup
# and keeps its ID and token under ~/.local/state/ptp/nodes/<NAME>.json, so running it again
# re-registers the same Node. Usage: make simulate [NAME=sim-1] [DURATION=15] [API_URL=...]
NAME     ?= sim-1
DURATION ?= 15
API_URL  ?= http://127.0.0.1:8000
simulate:
	$(UV) run python -m ptp_simulator --api-url $(API_URL) --name $(NAME) --duration $(DURATION)

# Print p50/p99 end-to-end latency and Samples per minute from the running API's /metrics.
latency:
	$(UV) run python -m ptp_api.latency_report --url $(API_URL)/metrics

# Dashboard in dev mode (http://127.0.0.1:5173), forwarding /v1 to API_URL.
web-dev:
	cd web && (test -d node_modules || npm ci) && PTP_API_URL=$(API_URL) npm run dev

# The dashboard checks CI runs: eslint, Vitest, type-check and build.
web-test:
	cd web && npm ci && npm run lint && npm test && npm run build
