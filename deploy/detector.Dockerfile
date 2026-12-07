# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.13-python3.13-trixie-slim

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Dependencies first, for layer caching.
COPY pyproject.toml uv.lock .python-version ./
COPY services/detector/pyproject.toml services/detector/pyproject.toml
COPY packages/contracts/pyproject.toml packages/contracts/pyproject.toml
# A frozen sync needs every workspace member's pyproject; only ptp-detector gets installed.
COPY services/api/pyproject.toml services/api/pyproject.toml
COPY edge/sender/pyproject.toml edge/sender/pyproject.toml
COPY edge/simulator/pyproject.toml edge/simulator/pyproject.toml
COPY services/mcp_server/pyproject.toml services/mcp_server/pyproject.toml
COPY edge/collector/pyproject.toml edge/collector/pyproject.toml
RUN uv sync --frozen --no-dev --no-install-workspace --package ptp-detector

COPY services/detector services/detector
COPY packages/contracts packages/contracts
RUN uv sync --frozen --no-dev --package ptp-detector

ENV PATH="/app/.venv/bin:$PATH"
USER nobody
CMD ["python", "-m", "ptp_detector"]
