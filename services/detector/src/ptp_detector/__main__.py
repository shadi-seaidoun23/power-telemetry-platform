"""Run the detector every minute with settings from the environment: `python -m ptp_detector`.

`--once` runs it a single time and exits (for cron, or to try settings out). The database's
schema comes from the API's migrations, so start the API first (Compose does).
"""

import argparse
import json
import logging
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime

import psycopg

from ptp_detector.detector import run_once
from ptp_detector.settings import DetectorSettings

log = logging.getLogger("ptp_detector")


class _JsonFormatter(logging.Formatter):
    """One JSON object per line, like the API's logs."""

    def format(self, record: logging.LogRecord) -> str:
        line = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            line["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(line)


def run(settings: DetectorSettings) -> None:
    """One run; a database that cannot be reached is logged, and the next run tries again."""
    config = settings.config()
    try:
        with psycopg.connect(settings.database_url, autocommit=True, connect_timeout=10) as conn:
            summary = run_once(conn, config, now=datetime.now(UTC))
    except psycopg.OperationalError as exc:
        log.error("detector run skipped, database unavailable: %s", exc)
        return
    log.info(
        "examined %d series up to %s: %d Anomalies stored (%d new)",
        summary.series,
        summary.examined_until.isoformat(),
        summary.anomalies,
        summary.inserted,
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Find Anomalies in the 1-minute rollups.")
    parser.add_argument("--once", action="store_true", help="Run once and exit.")
    args = parser.parse_args(argv)
    settings = DetectorSettings()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter())
    logging.basicConfig(level=settings.log_level, handlers=[handler])
    log.info("detector %s, every %g s", settings.config().version, settings.detector_interval_s)
    if args.once:
        run(settings)
        return
    next_run = time.monotonic()
    while True:
        run(settings)
        next_run += settings.detector_interval_s
        time.sleep(max(0.0, next_run - time.monotonic()))


if __name__ == "__main__":
    main()
