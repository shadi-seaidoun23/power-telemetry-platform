# 01: Walking skeleton

**What to build:** One command (`make up`) starts the API and a pinned TimescaleDB with Docker Compose; the API answers `/healthz`. The uv workspace, the shared contracts package, typed settings and CI (ruff, mypy `--strict`, pytest) exist, with one passing test, so every later ticket follows the same patterns.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] `make up` on a clean checkout starts the API and TimescaleDB (`timescale/timescaledb:2.32.2-pg18`); `make down` stops them
- [x] `GET /healthz` returns 200 with a JSON body including the service version
- [x] uv workspace contains the API service and the contracts package; the folder for edge programs is not named "agent(s)"
- [x] Settings are typed and read from environment variables, with a documented `.env.example`
- [x] GitHub Actions workflow runs ruff, mypy `--strict` and pytest on push and PR, and passes
- [x] `make test` runs the same checks locally
- [x] Smoke test proving Testcontainers `PostgresContainer` starts the pinned Timescale image and the `timescaledb` extension loads

## Comments

**2026-12-06, implementer (agent):** Code for every criterion is written and committed on `ticket/01-walking-skeleton`. Verified: `/healthz` (pytest + a local `python -m ptp_api` run, 200 `{"status":"ok","version":"0.1.0"}`), ruff, `mypy --strict` and the non-Docker tests. **Not yet verified:** `make up`/`make down`, the Testcontainers smoke test and so a full `make test`, because the local Docker Desktop daemon stopped answering (`/_ping` times out; host swap nearly full) at about 21:52 UTC. The CI box stays unticked until the workflow has run on GitHub (no remote yet).

Notes for later tickets:
- Packages: `ptp-api` (import `ptp_api`, in `services/api`) and `ptp-contracts` (import `ptp_contracts`, in `packages/contracts`). New workspace members go in `[tool.uv.workspace].members` and `[tool.ruff.lint.isort].known-first-party` in the root `pyproject.toml`.
- Settings: `ptp_api.settings.Settings` (pydantic-settings, prefix `PTP_`). Add fields there and document them in `.env.example`. The `.env` file is not read by the app itself; Compose passes variables in.
- The app is built by `ptp_api.main.create_app()`; the service version comes from package metadata.
- Testcontainers 4.15 moved Postgres to `testcontainers.community.postgres` (the old `testcontainers.postgres` path warns). The session fixture `timescale_url` in `services/api/tests/conftest.py` gives a driver-less URL for `psycopg` (v3). Mark Docker tests `@pytest.mark.integration`; `pytest -m "not integration"` skips them.
- The Timescale image tag lives in two places: `deploy/docker-compose.yml` and `TIMESCALE_IMAGE` in that conftest.
- Test client: Starlette now asks for `httpx2` instead of `httpx`; dev deps use `httpx2`.
- Ruff excludes `.scratch` and `docs` (it otherwise reformats Python code blocks inside markdown).
- `make down` keeps the DB volume; `make down V=1` removes it.

**2026-12-06, implementer (agent), after Docker was fixed:** `make up` brought both services up healthy, and `/healthz` returned 200 `{"status":"ok","version":"0.1.0"}`. `make down V=1` removed them. A full `make test` passed: ruff, mypy --strict, and 4 pytest tests including the Testcontainers smoke test (extension 2.32.2 on PG 18). The CI box stays unticked: the workflow is written but runs only once the branch is pushed to `origin`, which waits for the owner's approval.
Two fixes found while running it:
- PG 18 images keep data under `/var/lib/postgresql/<version>/`, so the Compose volume mounts `/var/lib/postgresql`, not `.../data`. With the old path the container exits on start.
- The API image is built from `ghcr.io/astral-sh/uv:0.13-python3.13-trixie-slim`. The bookworm variant has no `0.13` tag.

- 2026-12-06: CI verified green on GitHub (run 47709833244, commit 2ba7930); all 4 tests ran, including the Testcontainers smoke test.
