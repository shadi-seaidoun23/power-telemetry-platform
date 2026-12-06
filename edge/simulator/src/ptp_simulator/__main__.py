"""Run one Simulated node: `python -m ptp_simulator --name sim-1 --duration 15`.

On startup the Node registers itself with its scenario's Capabilities. Its ID and token are
kept in a credentials file, so a restart re-registers the same Node.
"""

import argparse
import contextlib
import logging
import os
from pathlib import Path

import httpx2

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
    args = parser.parse_args(argv)
    credentials_file = args.credentials_file or default_credentials_dir() / f"{args.name}.json"

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with (
        httpx2.Client(base_url=args.api_url, timeout=10.0) as http,
        contextlib.suppress(KeyboardInterrupt),
    ):
        start(
            http,
            SCENARIOS[args.scenario](seed=args.seed),
            name=args.name,
            credentials_file=credentials_file,
            duration_s=args.duration,
        )


if __name__ == "__main__":
    main()
