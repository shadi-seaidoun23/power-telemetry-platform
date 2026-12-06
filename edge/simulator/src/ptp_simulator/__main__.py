"""Run one Simulated node: `python -m ptp_simulator --name sim-1 --duration 15`.

On startup the Node registers itself with its scenario's Capabilities. Its ID and token are
kept in a credentials file, so a restart re-registers the same Node.
"""

import argparse
import dataclasses
import logging
import os
from pathlib import Path

import httpx2

from ptp_sender import SenderConfig
from ptp_simulator.runner import start
from ptp_simulator.scenarios import SCENARIOS


def default_credentials_dir() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(state) / "ptp" / "nodes"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run one Simulated node.")
    parser.add_argument("--api-url", default=os.environ.get("PTP_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--name", default="sim-1", help="The Node's name (default: sim-1).")
    parser.add_argument(
        "--credentials-file",
        type=Path,
        help="Where the Node's ID and token are kept (default: "
        "$XDG_STATE_HOME/ptp/nodes/<name>.json, else ~/.local/state/ptp/nodes/<name>.json).",
    )
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), default="idle")
    parser.add_argument("--duration", type=float, help="Seconds to run (default: until Ctrl-C).")
    parser.add_argument("--seed", type=int, help="Random seed, for repeatable values.")
    sending = parser.add_argument_group("sender (defaults from $PTP_BATCH_*, $PTP_SPOOL_*)")
    sending.add_argument("--batch-max-samples", type=int, help="Send at this many Samples.")
    sending.add_argument("--batch-interval", type=float, help="Send at least every N seconds.")
    sending.add_argument("--spool-dir", type=Path, help="Where unsent batches wait on disk.")
    sending.add_argument("--spool-max-bytes", type=int, help="Spool cap; oldest dropped beyond.")
    parser.add_argument(
        "--metrics-port",
        type=int,
        default=int(os.environ.get("PTP_SENDER_METRICS_PORT", "0")) or None,
        help="Serve the sender's Prometheus metrics on 127.0.0.1:PORT/metrics "
        "(default: $PTP_SENDER_METRICS_PORT, else off).",
    )
    args = parser.parse_args(argv)
    credentials_file = args.credentials_file or default_credentials_dir() / f"{args.name}.json"
    overrides = {
        key: value
        for key, value in {
            "batch_max_samples": args.batch_max_samples,
            "batch_interval_s": args.batch_interval,
            "spool_dir": args.spool_dir,
            "spool_max_bytes": args.spool_max_bytes,
        }.items()
        if value is not None
    }
    try:
        config = dataclasses.replace(SenderConfig.from_env(os.environ), **overrides)
    except ValueError as exc:
        parser.error(str(exc))

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with httpx2.Client(base_url=args.api_url, timeout=10.0) as http:
        _, delivery = start(
            http,
            SCENARIOS[args.scenario](seed=args.seed),
            name=args.name,
            credentials_file=credentials_file,
            config=config,
            duration_s=args.duration,
            metrics_port=args.metrics_port,
        )
    logging.info(
        "stopped: %d batches delivered, %d waiting in the spool, %d dropped (spool full), "
        "%d rejected",
        delivery.delivered_batches,
        delivery.spool_depth,
        delivery.dropped_batches,
        delivery.rejected_batches,
    )


if __name__ == "__main__":
    main()
