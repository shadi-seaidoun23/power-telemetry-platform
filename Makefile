# Single entry point for the platform. Settings: see .env.example.
ENV_FILE := $(if $(wildcard .env),.env,.env.example)
COMPOSE  := docker compose --env-file $(ENV_FILE) -f deploy/docker-compose.yml
UV       ?= uv

.PHONY: up down lint typecheck test simulate collect latency score web-dev web-test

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

# Run Simulated nodes against the running platform. Each registers itself on startup and keeps
# its ID and token under ~/.local/state/ptp/nodes/<name>.json, so running again re-registers the
# same Nodes. SCENARIO is one of idle, steady-load, power-spike, thermal-throttle, goes-offline,
# a comma-separated mix dealt round-robin, or `all`. The Injected faults played are written to
# ~/.local/state/ptp/ground-truth.json; the first fault comes 10 min in (see --help to change).
# Usage: make simulate [NODES=1] [SCENARIO=idle] [NAME=sim-1] [DURATION=15] [SEED=] [API_URL=...]
NODES    ?= 1
SCENARIO ?= idle
NAME     ?=
SEED     ?=
DURATION ?= 15
API_URL  ?= http://127.0.0.1:8000
simulate:
	$(UV) run python -m ptp_simulator --api-url $(API_URL) --nodes $(NODES) \
		--scenario $(SCENARIO) --duration $(DURATION) $(if $(NAME),--name $(NAME)) \
		$(if $(SEED),--seed $(SEED))

# Run the Collector on this machine against the running platform: it probes every Source,
# logs which were found or skipped (and why), registers this host as a real Node and sends
# Samples once a second. On macOS only psutil is found. Linux: see edge/collector/README.md
# for reading the CPU energy counter without root. Runs until Ctrl-C unless DURATION is
# given (simulate's default of 15 does not apply).
# Usage: make collect [NAME=<hostname>] [DURATION=] [SYS_ROOT=/sys] [API_URL=...]
SYS_ROOT ?=
collect:
	$(UV) run python -m ptp_collector --api-url $(API_URL) $(if $(NAME),--name $(NAME)) \
		$(if $(filter command line environment,$(origin DURATION)),--duration $(DURATION)) \
		$(if $(SYS_ROOT),--sys-root $(SYS_ROOT))

# Print p50/p99 end-to-end latency and Samples per minute from the running API's /metrics.
latency:
	$(UV) run python -m ptp_api.latency_report --url $(API_URL)/metrics

# Score the anomaly detector: Simulated nodes (2 per scenario) play 100 simulated minutes
# against a throwaway API and TimescaleDB (Testcontainers, so Docker must run; not `make up`),
# the detector runs, and precision, recall and median detection delay are printed per scenario.
# Usage: make score [SCORE_ARGS="--seed 3 --nodes 20 --threshold 5"]  (see --help)
SCORE_ARGS ?=
score:
	$(UV) run python -m ptp_detector.score $(SCORE_ARGS)

# Dashboard in dev mode (http://127.0.0.1:5173), forwarding /v1 to API_URL.
web-dev:
	cd web && (test -d node_modules || npm ci) && PTP_API_URL=$(API_URL) npm run dev

# The dashboard checks CI runs: eslint, Vitest, type-check and build.
web-test:
	cd web && npm ci && npm run lint && npm test && npm run build
