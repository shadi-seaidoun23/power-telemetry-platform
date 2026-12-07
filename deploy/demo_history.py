"""Give `make demo`'s fleet a past: play its last `--minutes` of normal behaviour, at once.

The anomaly detector scores a 1-minute point only once its baseline holds 15 points, so a fleet
started from nothing shows no Anomaly for a quarter of an hour. This plays the five demo Nodes
(the same names, scenarios and seed the live fleet uses) over simulated time that ends at the
last whole minute, with no Injected faults, then exits. The live fleet started next carries on
as the same Nodes (it reads the credentials kept here) and plays the faults.

Usage: python deploy/demo_history.py --api-url URL --state-dir DIR [--minutes 30]
"""

import argparse
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2

from ptp_sender import SenderConfig
from ptp_simulator import FaultSchedule, plan_fleet, start_fleet

DEMO_NAME = "node"
DEMO_SEED = 7
# node-1 ... node-5 in this order (round-robin), so node-3 is the one that spikes.
DEMO_SCENARIOS = ["idle", "steady-load", "power-spike", "thermal-throttle", "goes-offline"]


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


def backfill(
    http: httpx2.Client,
    *,
    minutes: int,
    workdir: Path,
    credentials_dir: Path,
    now: datetime | None = None,
) -> None:
    """Play the demo Nodes' last `minutes`, ending at the last whole minute before `now`."""
    end = (now or datetime.now(UTC)).replace(second=0, microsecond=0)
    run_s = minutes * 60
    time = _FakeTime(end - timedelta(seconds=run_s))
    # The first fault would come an hour after the history ends: none is played.
    no_faults = FaultSchedule(first_at_s=run_s + 3600, jitter_s=0)
    start_fleet(
        http,
        plan_fleet(
            nodes=len(DEMO_SCENARIOS),
            scenarios=DEMO_SCENARIOS,
            name=DEMO_NAME,
            seed=DEMO_SEED,
            schedule=no_faults,
        ),
        credentials_dir=credentials_dir,
        config=SenderConfig(spool_dir=workdir / "history-spool", batch_interval_s=60),
        ground_truth_file=workdir / "history-ground-truth.json",
        duration_s=run_s,
        wall=time.wall,
        sleep=time.sleep,
        clock=time.monotonic,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--state-dir", type=Path, required=True, help="Demo state folder.")
    parser.add_argument("--minutes", type=int, default=30, help="History to play (default 30).")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    state: Path = args.state_dir
    with httpx2.Client(base_url=args.api_url, timeout=30) as http:
        backfill(http, minutes=args.minutes, workdir=state, credentials_dir=state / "nodes")
    print(f"Played {args.minutes} min of history for {len(DEMO_SCENARIOS)} Nodes.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
