"""Run the API with settings from the environment: `python -m ptp_api`."""

import uvicorn

from ptp_api.logs import configure_logging
from ptp_api.main import create_app
from ptp_api.settings import Settings


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        # JSON logs come from `configure_logging`; the API logs each request itself.
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
