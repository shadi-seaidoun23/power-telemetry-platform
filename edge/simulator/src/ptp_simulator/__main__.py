"""Run one Simulated node: `python -m ptp_simulator --token TOKEN --duration 15`.

The Node must already exist (`python -m ptp_api.seed_node`, or `make seed-node`) until
registration arrives in ticket 03.
"""

import argparse
import contextlib
import dataclasses
import logging
import os
from pathlib import Path

import httpx2

from ptp_sender import SenderConfig, SenderMetrics, build_sender
from ptp_simulator.runner import run
from ptp_simulator.scenarios import SCENARIOS


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run one Simulated node.")
    parser.add_argument("--api-url", default=os.environ.get("PTP_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument(
        "--token",
        default=os.environ.get("PTP_NODE_TOKEN"),
        help="The Node's token (default: $PTP_NODE_TOKEN).",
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
    if not args.token:
        parser.error("a Node token is required: --token or $PTP_NODE_TOKEN")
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
    metrics = SenderMetrics()
    if args.metrics_port:
        metrics.serve(args.metrics_port)
    with httpx2.Client(base_url=args.api_url, timeout=10.0) as http:
        sender, delivery = build_sender(config, http, args.token)
        with contextlib.suppress(KeyboardInterrupt):
            run(SCENARIOS[args.scenario](seed=args.seed), sender, duration_s=args.duration)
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
