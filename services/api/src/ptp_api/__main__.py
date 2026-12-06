"""Run the API with settings from the environment: `python -m ptp_api`."""

import uvicorn

from ptp_api.main import create_app
from ptp_api.settings import Settings


def main() -> None:
    settings = Settings()
    uvicorn.run(
        create_app(),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
