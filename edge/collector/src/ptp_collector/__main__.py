"""Run the Collector, making this computer a real Node: `python -m ptp_collector`.

On startup it probes every known Source, logs which were found and which were skipped (and
why), and registers this real Node with the result; its ID and token are kept in
`<credentials-dir>/<name>.json`, so a restart re-registers the same Node. Then it sends
Samples once a second until `--duration` has passed or Ctrl-C.
"""

import argparse
import dataclasses
import logging
import os
import re
import socket
from pathlib import Path

import httpx2

from ptp_collector.runner import DEFAULT_SYS_ROOT, known_sources, start
from ptp_sender import SenderConfig

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def default_state_dir() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(state) / "ptp"


def host_name() -> str:
    """The hostname, made a valid Node name (`Lab MacBook Pro.local` -> `Lab-MacBook-...`)."""
    name = re.sub(r"[^A-Za-z0-9._-]", "-", socket.gethostname()).lstrip("._-")[:128]
    return name or "collector"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Collect this Node's telemetry from every Source it has and send it to "
        "the platform as a real Node."
    )
    parser.add_argument("--api-url", default=os.environ.get("PTP_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--name", help="The Node's name (default: the computer's hostname).")
    parser.add_argument(
        "--sys-root",
        type=Path,
        default=Path(os.environ.get("PTP_SYS_ROOT") or DEFAULT_SYS_ROOT),
        help="Where sysfs is mounted, e.g. /host/sys in a container (default: $PTP_SYS_ROOT, "
        "else /sys).",
    )
    parser.add_argument(
        "--credentials-dir",
        type=Path,
        help="Where the Node's ID and token are kept, as <name>.json (default: "
        "$XDG_STATE_HOME/ptp/nodes, else ~/.local/state/ptp/nodes).",
    )
    parser.add_argument("--duration", type=float, help="Seconds to run (default: until Ctrl-C).")
    parser.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="Seconds between reads of every Source (default 1).",
    )
    sending = parser.add_argument_group("sender (defaults from $PTP_BATCH_*, $PTP_SPOOL_*)")
    sending.add_argument("--batch-max-samples", type=int, help="Send at this many Samples.")
    sending.add_argument("--batch-interval", type=float, help="Send at least every N seconds.")
    sending.add_argument("--spool-dir", type=Path, help="Where unsent batches wait.")
    sending.add_argument("--spool-max-bytes", type=int, help="Spool cap; oldest dropped beyond.")
    parser.add_argument(
        "--metrics-port",
        type=int,
        default=int(os.environ.get("PTP_SENDER_METRICS_PORT", "0")) or None,
        help="Serve the sender's Prometheus metrics on 127.0.0.1:PORT/metrics "
        "(default: $PTP_SENDER_METRICS_PORT, else off).",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.interval <= 0:
        parser.error("--interval must be positive")
    args.name = args.name or host_name()
    if not _NAME.match(args.name):
        parser.error(f"--name {args.name!r}: use letters, digits, '.', '_' or '-' (max 128)")
    credentials_dir = args.credentials_dir or default_state_dir() / "nodes"
    args.credentials_file = credentials_dir / f"{args.name}.json"
    return args


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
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
        build_parser().error(str(exc))

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.info("Collector %r starting; sysfs root %s", args.name, args.sys_root)
    with httpx2.Client(base_url=args.api_url, timeout=10.0) as http:
        creds, delivery = start(
            http,
            known_sources(args.sys_root),
            name=args.name,
            credentials_file=args.credentials_file,
            config=config,
            duration_s=args.duration,
            interval_s=args.interval,
            metrics_port=args.metrics_port,
        )
    logging.info(
        "Collector %s (Node %s) stopped: %d batches delivered, %d waiting in the spool, "
        "%d dropped (spool full), %d rejected",
        args.name,
        creds.node_id,
        delivery.delivered_batches,
        delivery.spool_depth,
        delivery.dropped_batches,
        delivery.rejected_batches,
    )


if __name__ == "__main__":
    main()
