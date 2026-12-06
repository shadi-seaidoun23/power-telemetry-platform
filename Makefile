# Single entry point for the platform. Settings: see .env.example.
ENV_FILE := $(if $(wildcard .env),.env,.env.example)
COMPOSE  := docker compose --env-file $(ENV_FILE) -f deploy/docker-compose.yml
UV       ?= uv

.PHONY: up down lint typecheck test seed-node simulate latency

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

# The same checks CI runs: ruff, mypy --strict, pytest (the smoke test needs Docker).
test: lint typecheck
	$(UV) run pytest

# Create a Node in the running platform; prints its ID and token as JSON.
# Stopgap until registration (ticket 03). Usage: make seed-node NAME=sim-1
NAME ?= sim-1
seed-node:
	$(COMPOSE) exec api python -m ptp_api.seed_node --name $(NAME) --kind simulated

# Run one idle Simulated node against the running platform.
# Usage: make simulate TOKEN=<token from seed-node> [DURATION=15] [API_URL=...]
DURATION ?= 15
API_URL  ?= http://127.0.0.1:8000
simulate:
	$(UV) run python -m ptp_simulator --api-url $(API_URL) --token $(TOKEN) --duration $(DURATION)

# Print p50/p99 end-to-end latency and Samples per minute from the running API's /metrics.
latency:
	$(UV) run python -m ptp_api.latency_report --url $(API_URL)/metrics
