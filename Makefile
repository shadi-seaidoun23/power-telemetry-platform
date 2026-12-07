# Single entry point for the platform. Settings: see .env.example.
ENV_FILE := $(if $(wildcard .env),.env,.env.example)
COMPOSE  := docker compose --env-file $(ENV_FILE) -f deploy/docker-compose.yml
UV       ?= uv

.PHONY: up down lint typecheck test simulate collect latency score web-dev web-test \
	demo demo-outage demo-stop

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

# Run the Collector on this computer against the running platform: it probes every Source,
# logs which were found or skipped (and why), registers this computer as a real Node and sends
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
	$(UV) run python -m ptp_detector.score_run $(SCORE_ARGS)

# Dashboard in dev mode (http://127.0.0.1:5173), forwarding /v1 to API_URL.
web-dev:
	cd web && (test -d node_modules || npm ci) && PTP_API_URL=$(API_URL) npm run dev

# The dashboard checks CI runs: eslint, Vitest, type-check and build.
web-test:
	cd web && npm ci && npm run lint && npm test && npm run build

# --- The 2-minute demo (README "Demo") ---------------------------------------------------
# `make demo` starts the platform, gives five Simulated nodes (node-1 ... node-5, one per
# scenario; node-3 plays power-spike) 30 min of normal history so the detector has a baseline
# (deploy/demo_history.py), then runs them live in the background for DEMO_MINUTES. Their
# Injected faults start about a minute later. COLLECTOR=1 also runs the Collector on this
# computer as a real Node. Logs, credentials and the ground truth live in DEMO_STATE.
# Usage: make demo [DEMO_MINUTES=30] [COLLECTOR=1]; then make demo-outage; make demo-stop.
DEMO_STATE        ?= $(HOME)/.local/state/ptp/demo
DEMO_MINUTES      ?= 30
DEMO_METRICS_PORT ?= 9101
WEB_URL           ?= http://127.0.0.1:8080
COLLECTOR         ?=
demo: up
	@mkdir -p $(DEMO_STATE)
	@if curl -fsS $(API_URL)/v1/nodes | grep -q '"name":"node-1"'; then \
		echo "The demo Nodes already have history; not replaying it."; \
	else \
		echo "Playing 30 min of history for node-1 ... node-5 ..."; \
		$(UV) run python deploy/demo_history.py --api-url $(API_URL) --state-dir $(DEMO_STATE); \
	fi
	@test ! -f $(DEMO_STATE)/fleet.pid || kill $$(cat $(DEMO_STATE)/fleet.pid) 2>/dev/null || true
	@nohup $(UV) run python -m ptp_simulator --api-url $(API_URL) --nodes 5 --name node \
		--scenario idle,steady-load,power-spike,thermal-throttle,goes-offline --seed 7 \
		--credentials-dir $(DEMO_STATE)/nodes --ground-truth $(DEMO_STATE)/ground-truth.json \
		--spool-dir $(DEMO_STATE)/spool --metrics-port $(DEMO_METRICS_PORT) \
		--fault-start 60 --fault-duration 180 --fault-every 1200 --fault-jitter 30 \
		--duration $$(( $(DEMO_MINUTES) * 60 )) > $(DEMO_STATE)/fleet.log 2>&1 & \
		echo $$! > $(DEMO_STATE)/fleet.pid
	@if [ -n "$(COLLECTOR)" ]; then \
		test ! -f $(DEMO_STATE)/collector.pid || kill $$(cat $(DEMO_STATE)/collector.pid) 2>/dev/null || true; \
		nohup $(UV) run python -m ptp_collector --api-url $(API_URL) \
			--credentials-dir $(DEMO_STATE)/nodes --spool-dir $(DEMO_STATE)/spool-collector \
			--duration $$(( $(DEMO_MINUTES) * 60 )) > $(DEMO_STATE)/collector.log 2>&1 & \
			echo $$! > $(DEMO_STATE)/collector.pid; \
		sleep 5; echo; echo "Collector on this computer, a real Node (log: $(DEMO_STATE)/collector.log):"; \
		grep -oE 'Source [a-z]+ (found|skipped): .*' $(DEMO_STATE)/collector.log | cut -c1-150 || true; \
	fi
	@echo
	@echo "Demo running: 5 Simulated nodes live for $(DEMO_MINUTES) min (log: $(DEMO_STATE)/fleet.log)."
	@echo "  Dashboard: $(WEB_URL)    API docs: $(API_URL)/docs"
	@echo "  In about 1 min node-3's CPU package power spikes to ~110 W for 3 min (node-4"
	@echo "  overheats and node-5 drops off the network around then too). The detector flags"
	@echo "  the spike about 2 min after it starts: a shaded span on node-3's chart and a row"
	@echo "  under Anomalies."
	@echo
	@echo "Then ask Claude Desktop (setup: README, 'Ask the agent'):"
	@echo "  1. Why did node-3's power spike just now?"
	@echo "  2. Use the incident_summary prompt for node-3 at the start of that spike."
	@echo "  3. Which Nodes drew the most CPU package power over the last 15 minutes, and which"
	@echo "     workload is the least energy-efficient?"
	@echo
	@echo "Show spooling: make demo-outage (stops the API for 20 s).   End: make demo-stop"

# Stop the API container for OUTAGE_S seconds while the demo fleet runs: the Nodes spool, then
# deliver everything once it is back. Prints each Node's sender counters afterwards.
OUTAGE_S ?= 20
demo-outage:
	$(COMPOSE) stop api
	@echo "API stopped; the Nodes are spooling. Waiting $(OUTAGE_S) s ..."
	@sleep $(OUTAGE_S)
	$(COMPOSE) up --detach --wait api
	@echo "API back. Waiting 20 s for the spools to drain ..."
	@sleep 20
	@for i in 0 1 2 3 4; do \
		printf 'node-%s: ' $$(( i + 1 )); \
		curl -fsS http://127.0.0.1:$$(( $(DEMO_METRICS_PORT) + i ))/metrics 2>/dev/null \
			| grep -E '^ptp_sender_(send_failures|dropped_samples)_total|^ptp_sender_spool_depth_batches' \
			| tr '\n' ' '; echo; \
	done

# End the demo: stop the background fleet (and Collector), then the platform and its volume.
# Credentials left in DEMO_STATE are harmless: a Node whose token the new database does not
# know registers again.
demo-stop:
	-@for p in fleet collector; do \
		test ! -f $(DEMO_STATE)/$$p.pid || kill $$(cat $(DEMO_STATE)/$$p.pid) 2>/dev/null; \
	done
	$(MAKE) down V=1
