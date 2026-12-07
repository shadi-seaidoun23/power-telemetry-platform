# Single entry point for the platform. Settings: see .env.example.
ENV_FILE := $(if $(wildcard .env),.env,.env.example)
COMPOSE  := docker compose --env-file $(ENV_FILE) -f deploy/docker-compose.yml
UV       ?= uv

.PHONY: up down lint typecheck test simulate latency

# Build and start the API and TimescaleDB, waiting until both are healthy.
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
