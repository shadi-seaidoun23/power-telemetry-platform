"""Create a Node and print its ID and token as JSON: `python -m ptp_api.seed_node --name sim-1`.

A stopgap until `POST /v1/nodes/register` (ticket 03). Run the migrations first (API startup).
"""

import argparse
import json
from typing import get_args

from ptp_api.nodes import NodeKind, seed_node
from ptp_api.settings import Settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True, help="Display name, unique per Node.")
    parser.add_argument("--kind", choices=get_args(NodeKind), default="simulated")
    args = parser.parse_args(argv)
    creds = seed_node(Settings().database_url, name=args.name, kind=args.kind)
    print(json.dumps({"node_id": str(creds.node_id), "token": creds.token}))


if __name__ == "__main__":
    main()
