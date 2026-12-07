"""Run Simulated nodes: `python -m ptp_simulator --nodes 10 --scenario all --duration 3600`.

Each Node registers itself on startup with its scenario's Capabilities; its ID and token are
kept in `<credentials-dir>/<name>.json`, so a restart re-registers the same Node. When the run
ends (or on Ctrl-C) the Injected faults played are written to the ground-truth file (format:
`ptp_simulator.ground_truth`).
"""

import argparse
import dataclasses
import logging
import os
from pathlib import Path

import httpx2

from ptp_sender import SenderConfig
from ptp_simulator.runner import NodePlan, plan_fleet, start_fleet
from ptp_simulator.scenarios import SCENARIOS, FaultSchedule


def default_state_dir() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(state) / "ptp"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run Simulated nodes, each playing a scenario, and write the ground truth "
        "of their Injected faults.",
        epilog=f"Scenarios: {', '.join(SCENARIOS)}.",
    )
    parser.add_argument("--api-url", default=os.environ.get("PTP_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--nodes", type=int, default=1, help="How many Nodes to run (default 1).")
    parser.add_argument(
        "--scenario",
        default="idle",
        help="A scenario, a comma-separated mix dealt round-robin over the Nodes "
        "(e.g. idle,power-spike), or `all` (default: idle).",
    )
    parser.add_argument(
        "--name",
        help="The Node's name with --nodes 1 (default sim-1); with more Nodes, the prefix of "
        "<name>-1 ... <name>-N (default sim).",
    )
    parser.add_argument(
        "--credentials-dir",
        type=Path,
        help="Where each Node's ID and token are kept, as <name>.json (default: "
        "$XDG_STATE_HOME/ptp/nodes, else ~/.local/state/ptp/nodes).",
    )
    parser.add_argument(
        "--ground-truth",
        type=Path,
        help="Where to write the Injected faults (default: "
        "$XDG_STATE_HOME/ptp/ground-truth.json, else ~/.local/state/ptp/ground-truth.json).",
    )
    parser.add_argument("--duration", type=float, help="Seconds to run (default: until Ctrl-C).")
    parser.add_argument(
        "--seed", type=int, help="Random seed; Node i (from 0) uses seed + i. Default: random."
    )
    d = FaultSchedule()
    faults = parser.add_argument_group("Injected fault timing (seconds from each Node's start)")
    faults.add_argument("--fault-start", type=float, default=d.first_at_s, help="First fault.")
    faults.add_argument("--fault-duration", type=float, default=d.duration_s, help="Length.")
    faults.add_argument("--fault-every", type=float, default=d.every_s, help="Repeat period.")
    faults.add_argument(
        "--fault-jitter",
        type=float,
        default=d.jitter_s,
        help="Shift each Node's faults by a random 0..N s.",
    )
    sending = parser.add_argument_group("sender (defaults from $PTP_BATCH_*, $PTP_SPOOL_*)")
    sending.add_argument("--batch-max-samples", type=int, help="Send at this many Samples.")
    sending.add_argument("--batch-interval", type=float, help="Send at least every N seconds.")
    sending.add_argument(
        "--spool-dir",
        type=Path,
        help="Where unsent batches wait (one subfolder per Node when there are several).",
    )
    sending.add_argument("--spool-max-bytes", type=int, help="Spool cap; oldest dropped beyond.")
    parser.add_argument(
        "--metrics-port",
        type=int,
        default=int(os.environ.get("PTP_SENDER_METRICS_PORT", "0")) or None,
        help="Serve the sender's Prometheus metrics on 127.0.0.1:PORT/metrics; Node i (from 0) "
        "uses PORT + i (default: $PTP_SENDER_METRICS_PORT, else off).",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    args = build_parser().parse_args(argv)
    args.credentials_dir = args.credentials_dir or default_state_dir() / "nodes"
    args.ground_truth = args.ground_truth or default_state_dir() / "ground-truth.json"
    return args


def plan_from_args(args: argparse.Namespace) -> list[NodePlan]:
    """The Nodes to run; exits with a usage error for bad options."""
    scenarios = list(SCENARIOS) if args.scenario == "all" else args.scenario.split(",")
    try:
        schedule = FaultSchedule(
            first_at_s=args.fault_start,
            duration_s=args.fault_duration,
            every_s=args.fault_every,
            jitter_s=args.fault_jitter,
        )
        return plan_fleet(
            nodes=args.nodes, scenarios=scenarios, name=args.name, seed=args.seed, schedule=schedule
        )
    except ValueError as exc:
        build_parser().error(str(exc))


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    plan = plan_from_args(args)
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
    logging.info(
        "starting %d Nodes (seed %d): %s",
        len(plan),
        plan[0].seed,
        ", ".join(f"{p.name}={p.scenario.name}" for p in plan),
    )
    with httpx2.Client(base_url=args.api_url, timeout=10.0) as http:
        nodes = start_fleet(
            http,
            plan,
            credentials_dir=args.credentials_dir,
            config=config,
            ground_truth_file=args.ground_truth,
            duration_s=args.duration,
            metrics_port=args.metrics_port,
        )
    for node in nodes:
        d = node.delivery
        logging.info(
            "%s stopped: %d batches delivered, %d waiting in the spool, %d dropped (spool "
            "full), %d rejected",
            node.name,
            d.delivered_batches,
            d.spool_depth,
            d.dropped_batches,
            d.rejected_batches,
        )


if __name__ == "__main__":
    main()
