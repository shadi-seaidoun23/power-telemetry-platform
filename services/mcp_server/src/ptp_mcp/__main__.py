"""Run the MCP server over stdio: `python -m ptp_mcp [--api-url URL]`.

The API URL comes from `--api-url`, else `PTP_API_URL`, else http://127.0.0.1:8000.
Stdout carries the protocol, so nothing else may print there.
"""

import argparse
import os

from ptp_mcp.server import build_server

DEFAULT_API_URL = "http://127.0.0.1:8000"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ptp-mcp-server", description=__doc__)
    parser.add_argument(
        "--api-url",
        default=os.environ.get("PTP_API_URL", DEFAULT_API_URL),
        help="Base URL of the platform's API (default: $PTP_API_URL or %(default)s).",
    )
    args = parser.parse_args(argv)
    build_server(args.api_url).run("stdio")


if __name__ == "__main__":
    main()
