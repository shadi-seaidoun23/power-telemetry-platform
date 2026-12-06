"""Run one Simulated node: `python -m ptp_simulator --token TOKEN --duration 15`.

The Node must already exist (`python -m ptp_api.seed_node`, or `make seed-node`) until
registration arrives in ticket 03.
"""

import argparse
import contextlib
import logging
import os

import httpx2

from ptp_sender import BatchingSender, IngestClient, SenderMetrics, metered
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

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    metrics = SenderMetrics()
    if args.metrics_port:
        metrics.serve(args.metrics_port)
    with httpx2.Client(base_url=args.api_url, timeout=10.0) as http:
        sender = BatchingSender(metered(IngestClient(http, args.token).send, metrics))
        with contextlib.suppress(KeyboardInterrupt):
            run(SCENARIOS[args.scenario](seed=args.seed), sender, duration_s=args.duration)


if __name__ == "__main__":
    main()
