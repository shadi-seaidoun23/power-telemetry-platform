# 01: Walking skeleton

**What to build:** One command (`make up`) starts the API and a pinned TimescaleDB with Docker Compose; the API answers `/healthz`. The uv workspace, the shared contracts package, typed settings and CI (ruff, mypy `--strict`, pytest) exist, with one passing test, so every later ticket follows the same patterns.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `make up` on a clean checkout starts the API and TimescaleDB (`timescale/timescaledb:2.32.2-pg18`); `make down` stops them
- [ ] `GET /healthz` returns 200 with a JSON body including the service version
- [ ] uv workspace contains the API service and the contracts package; the folder for edge programs is not named "agent(s)"
- [ ] Settings are typed and read from environment variables, with a documented `.env.example`
- [ ] GitHub Actions workflow runs ruff, mypy `--strict` and pytest on push and PR, and passes
- [ ] `make test` runs the same checks locally
- [ ] Smoke test proving Testcontainers `PostgresContainer` starts the pinned Timescale image and the `timescaledb` extension loads
