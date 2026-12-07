"""The server as Claude Desktop runs it: a stdio subprocess, pointed at the API by config."""

import sys
from collections.abc import Callable
from typing import Any

import pytest
from mcp import Client, StdioServerParameters

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.parametrize("how", ["env", "flag"])
async def test_the_stdio_server_reads_the_api_url_from_its_config(
    live_api: str, register: Callable[..., Any], how: str
) -> None:
    node = register()
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "ptp_mcp"] + (["--api-url", live_api] if how == "flag" else []),
        env={"PTP_API_URL": live_api} if how == "env" else {"PTP_API_URL": "http://127.0.0.1:9"},
    )

    async with Client(params) as mcp:
        result = await mcp.call_tool("list_nodes", {})

    assert not result.is_error, result.content
    assert node.name in [n["name"] for n in result.structured_content["nodes"]]
