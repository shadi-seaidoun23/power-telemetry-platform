"""FastAPI application factory."""

from importlib.metadata import version

from fastapi import FastAPI

from ptp_contracts import Health

SERVICE_VERSION = version("ptp-api")


def create_app() -> FastAPI:
    app = FastAPI(title="Power & Telemetry Monitoring API", version=SERVICE_VERSION)

    @app.get("/healthz", response_model=Health, tags=["platform"])
    def healthz() -> Health:
        return Health(version=SERVICE_VERSION)

    return app
