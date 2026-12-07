"""`make score`: run Simulated nodes against a throwaway API, run the detector, score it.

A TimescaleDB container (Testcontainers) holds the data; the API runs in-process. The fleet
plays `--minutes` of simulated time as fast as it can, stamped so the run ends just before
now; then the 1-minute rollup is refreshed, the detector runs once over the whole run, and
its Anomalies (read back through `GET /v1/anomalies`) are scored against the ground truth.
Needs Docker and the `score` extra (the workspace's dev environment has it).
"""

import argparse
import logging
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import psycopg
from pydantic import TypeAdapter

from ptp_contracts import Anomaly
from ptp_detector.detector import BUCKET, DetectorConfig, run_once
from ptp_detector.scoring import ScenarioScore, report, score
from ptp_sender import SenderConfig
from ptp_simulator import FaultSchedule, GroundTruth, plan_fleet, start_fleet

# Same image as deploy/docker-compose.yml and services/api/tests/conftest.py.
TIMESCALE_IMAGE = "timescale/timescaledb:2.32.2-pg18"

ALL_SCENARIOS = ["idle", "steady-load", "power-spike", "thermal-throttle", "goes-offline"]

# Each Node: 40 minutes of baseline first (the detector's window is 30), then a 3-minute
# fault every 20 minutes.
DEFAULT_SCHEDULE = FaultSchedule(first_at_s=40 * 60, duration_s=180, every_s=20 * 60, jitter_s=60)

_anomalies = TypeAdapter(list[Anomaly])


class _FakeTime:
    """Simulated time: sleeping advances it at once."""

    def __init__(self, start: datetime) -> None:
        self.start = start
        self.elapsed = 0.0

    def wall(self) -> datetime:
        return self.start + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds


def score_fleet(
    api: httpx2.Client,
    database_url: str,
    *,
    workdir: Path,
    nodes: int,
    scenarios: Sequence[str],
    seed: int,
    run: timedelta,
    schedule: FaultSchedule,
    config: DetectorConfig,
) -> tuple[GroundTruth, list[ScenarioScore]]:
    """Play a fleet for `run` of simulated time ending about now, detect, and score."""
    end = datetime.now(UTC).replace(second=0, microsecond=0) - BUCKET
    time = _FakeTime(end - run)
    truth_file = workdir / "ground-truth.json"
    start_fleet(
        api,
        plan_fleet(nodes=nodes, scenarios=scenarios, name="score", seed=seed, schedule=schedule),
        credentials_dir=workdir / "nodes",
        # Batches of 100 Samples (20 s), within any API's limit; the run is simulated, so
        # freshness does not matter.
        config=SenderConfig(
            spool_dir=workdir / "spool",
            batch_max_samples=100,
            batch_interval_s=30,
            retry_max_delay_s=10,
        ),
        ground_truth_file=truth_file,
        duration_s=run.total_seconds(),
        wall=time.wall,
        sleep=time.sleep,
        clock=time.monotonic,
    )
    truth = GroundTruth.model_validate_json(truth_file.read_bytes())

    # Read the whole run in one detector pass, from a full window before its first Sample.
    whole_run = replace(config, lookback=run + (config.window + 2) * BUCKET)
    with psycopg.connect(database_url, autocommit=True) as conn:
        # What the refresh policy does every minute, done now for the run.
        conn.execute(
            "CALL refresh_continuous_aggregate('samples_1m', %s, %s)",
            (truth.run_start - BUCKET, truth.run_end + BUCKET),
        )
        run_once(conn, whole_run, now=truth.run_end + BUCKET + config.settle)

    response = api.get(
        "/v1/anomalies",
        params={"start": truth.run_start.isoformat(), "end": truth.run_end.isoformat()},
    )
    response.raise_for_status()
    found = _anomalies.validate_json(response.content)
    return truth, score(truth, found)


def main(argv: Sequence[str] | None = None) -> int:
    d = DetectorConfig()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--nodes", type=int, default=10, help="Nodes (default 10, 2 a scenario).")
    parser.add_argument("--scenario", default="all", help="Comma-separated, or `all`.")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--minutes", type=int, default=100, help="Simulated minutes to run.")
    parser.add_argument("--window", type=int, default=d.window)
    parser.add_argument("--threshold", type=float, default=d.threshold)
    parser.add_argument("--min-points", type=int, default=d.min_points)
    parser.add_argument("--min-std-ratio", type=float, default=d.min_std_ratio)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    # The goes-offline Nodes' failed sends are expected; don't print each one.
    logging.getLogger("ptp_sender").setLevel(logging.ERROR)

    # Imported here: only `make score` needs Docker, Testcontainers and the API.
    from fastapi.testclient import TestClient
    from testcontainers.community.postgres import PostgresContainer

    from ptp_api.main import create_app
    from ptp_api.settings import Settings

    config = DetectorConfig(
        window=args.window,
        threshold=args.threshold,
        min_points=args.min_points,
        min_std_ratio=args.min_std_ratio,
    )
    scenarios = ALL_SCENARIOS if args.scenario == "all" else args.scenario.split(",")
    print(
        f"Scoring {config.version} on {args.nodes} Simulated nodes, {args.minutes} min, "
        f"seed {args.seed} ...",
        file=sys.stderr,
    )
    with (
        PostgresContainer(TIMESCALE_IMAGE, driver=None) as db,
        tempfile.TemporaryDirectory() as workdir,
    ):
        url = db.get_connection_url()
        with TestClient(create_app(Settings(database_url=url))) as api:
            truth, scores = score_fleet(
                api,
                url,
                workdir=Path(workdir),
                nodes=args.nodes,
                scenarios=scenarios,
                seed=args.seed,
                run=timedelta(minutes=args.minutes),
                schedule=DEFAULT_SCHEDULE,
                config=config,
            )
    print(f"detector {config.version}")
    print(
        f"{len(truth.nodes)} Simulated nodes, seed {truth.seed}, "
        f"{(truth.run_end - truth.run_start).total_seconds() / 60:.0f} simulated minutes, "
        f"{len(truth.faults)} Injected faults"
    )
    print(report(scores))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
