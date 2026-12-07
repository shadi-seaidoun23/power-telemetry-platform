from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from mcp import Client

from ptp_api.settings import Settings
from ptp_detector import DetectorConfig, run_once
from ptp_mcp.server import build_server

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def call(mcp: Client, tool: str, **arguments: Any) -> Any:
    """Calls a tool and returns its structured output; fails the test on a tool error."""
    result = await mcp.call_tool(tool, arguments)
    assert not result.is_error, result.content
    return result.structured_content


async def test_list_nodes_shows_each_registered_node_with_kind_and_staleness(
    mcp: Client, register: Callable[..., Any]
) -> None:
    node = register()

    listed = await call(mcp, "list_nodes")

    mine = [n for n in listed["nodes"] if n["id"] == str(node.node_id)]
    assert mine == [
        {
            "id": str(node.node_id),
            "name": node.name,
            "kind": "simulated",
            "last_seen": None,
            "stale": False,
            "metrics": ["cpu.package.power_w", "cpu.util_pct", "cpu.temp_c"],
        }
    ]


async def tool_error(mcp: Client, tool: str, **arguments: Any) -> str:
    """Calls a tool that must fail and returns the error text the model would read."""
    result = await mcp.call_tool(tool, arguments)
    assert result.is_error, result.structured_content
    text: str = result.content[0].text  # type: ignore[union-attr]
    return text


@pytest.mark.parametrize("by", ["name", "id"])
async def test_describe_node_groups_its_capabilities_by_source(
    mcp: Client, register: Callable[..., Any], by: str
) -> None:
    node = register()

    described = await call(
        mcp, "describe_node", node=node.name if by == "name" else str(node.node_id)
    )

    assert described["id"] == str(node.node_id)
    assert described["name"] == node.name
    assert described["stale"] is False
    assert described["last_seen"] is None
    assert described["sources"] == [
        {"source": "hwmon", "metrics": [{"name": "cpu.temp_c", "unit": "°C"}]},
        {"source": "powercap", "metrics": [{"name": "cpu.package.power_w", "unit": "W"}]},
        {"source": "psutil", "metrics": [{"name": "cpu.util_pct", "unit": "%"}]},
    ]


async def test_describe_node_says_which_sources_the_collector_could_not_use_and_why(
    mcp: Client, register: Callable[..., Any]
) -> None:
    node = register(
        unavailable=[
            {"source": "nvml", "reason": "NVML found no NVIDIA GPU"},
            {"source": "amdgpu", "reason": "no amdgpu GPU under /sys/class/hwmon"},
        ]
    )

    described = await call(mcp, "describe_node", node=node.name)

    assert described["unavailable_sources"] == [
        {"source": "nvml", "reason": "NVML found no NVIDIA GPU"},
        {"source": "amdgpu", "reason": "no amdgpu GPU under /sys/class/hwmon"},
    ]


async def test_an_unknown_node_is_a_tool_error_that_lists_the_known_ones(
    mcp: Client, register: Callable[..., Any]
) -> None:
    node = register()

    error = await tool_error(mcp, "describe_node", node="no-such-node")

    assert "No Node named or with ID 'no-such-node'" in error
    assert node.name in error


def every_second(start: datetime, n: int) -> list[datetime]:
    return [start + timedelta(seconds=i) for i in range(n)]


T0 = datetime(2026, 11, 30, 10, tzinfo=UTC)


async def test_get_metrics_returns_raw_samples_with_their_unit(
    mcp: Client, register: Callable[..., Any], live_api: str
) -> None:
    node = register()
    node.ingest(
        live_api,
        [
            (T0, "cpu.package.power_w", 41.5),
            (T0 + timedelta(seconds=1), "cpu.package.power_w", 43.0),
        ],
    )

    series = await call(
        mcp,
        "get_metrics",
        node=node.name,
        metric="cpu.package.power_w",
        start=T0.isoformat(),
        end=(T0 + timedelta(minutes=1)).isoformat(),
        resolution="raw",
    )

    assert series["unit"] == "W"
    assert series["resolution"] == "raw"
    assert series["points"] == [
        {"t": "2026-11-30T10:00:00Z", "avg": 41.5, "min": 41.5, "max": 41.5, "count": 1},
        {"t": "2026-11-30T10:00:01Z", "avg": 43.0, "min": 43.0, "max": 43.0, "count": 1},
    ]


async def test_get_metrics_passes_resolution_through_to_the_rollups(
    mcp: Client, register: Callable[..., Any], live_api: str, api_settings: Settings
) -> None:
    node = register()
    # Minute 1: 10..69 W (avg 39.5); minute 2: a flat 100 W.
    node.ingest(
        live_api, [(t, "cpu.package.power_w", 10.0 + i) for i, t in enumerate(every_second(T0, 60))]
    )
    node.ingest(
        live_api,
        [(t, "cpu.package.power_w", 100.0) for t in every_second(T0 + timedelta(minutes=1), 60)],
    )
    with psycopg.connect(api_settings.database_url, autocommit=True) as conn:
        conn.execute("CALL refresh_continuous_aggregate('samples_1m', NULL, NULL)")

    series = await call(
        mcp,
        "get_metrics",
        node=str(node.node_id),
        metric="cpu.package.power_w",
        start=T0.isoformat(),
        end=(T0 + timedelta(minutes=2)).isoformat(),
        resolution="1m",
    )

    assert series["resolution"] == "1m"
    assert series["points"] == [
        {"t": "2026-11-30T10:00:00Z", "avg": 39.5, "min": 10.0, "max": 69.0, "count": 60},
        {"t": "2026-11-30T10:01:00Z", "avg": 100.0, "min": 100.0, "max": 100.0, "count": 60},
    ]


async def test_too_many_points_is_a_tool_error_suggesting_a_coarser_resolution(
    mcp: Client, register: Callable[..., Any], live_api: str
) -> None:
    node = register()  # the test API serves at most 100 points per read
    times = every_second(T0, 101)
    node.ingest(live_api, [(t, "cpu.package.power_w", 40.0) for t in times[:60]])
    node.ingest(live_api, [(t, "cpu.package.power_w", 40.0) for t in times[60:]])

    error = await tool_error(
        mcp,
        "get_metrics",
        node=node.name,
        metric="cpu.package.power_w",
        start=T0.isoformat(),
        end=(T0 + timedelta(minutes=5)).isoformat(),
        resolution="raw",
    )

    assert "More than 100 points" in error
    assert "`1m`" in error


async def test_a_metric_the_node_does_not_report_is_a_tool_error_naming_the_ones_it_does(
    mcp: Client, register: Callable[..., Any]
) -> None:
    node = register()

    error = await tool_error(
        mcp,
        "get_metrics",
        node=node.name,
        metric="gpu.0.power_w",
        start=T0.isoformat(),
        end=(T0 + timedelta(minutes=5)).isoformat(),
    )

    assert f"{node.name} does not report `gpu.0.power_w`" in error
    assert "cpu.package.power_w" in error


async def test_an_api_validation_error_reaches_the_model_as_a_tool_error(
    mcp: Client, register: Callable[..., Any]
) -> None:
    node = register()

    error = await tool_error(
        mcp,
        "get_metrics",
        node=node.name,
        metric="cpu.package.power_w",
        start=T0.isoformat(),
        end=(T0 - timedelta(minutes=5)).isoformat(),
    )

    assert "(422)" in error
    assert "`end` must be after `start`" in error


async def test_compare_nodes_ranks_the_fleet_on_a_metric_over_a_window(
    mcp: Client, register: Callable[..., Any], live_api: str
) -> None:
    t = datetime(2026, 10, 4, 3, tzinfo=UTC)
    quiet, busy = register(), register()
    quiet.ingest(live_api, [(s, "cpu.package.power_w", 5.0) for s in every_second(t, 10)])
    busy.ingest(
        live_api,
        [(s, "cpu.package.power_w", float(i + 1)) for i, s in enumerate(every_second(t, 20))],
    )

    compared = await call(
        mcp,
        "compare_nodes",
        metric="cpu.package.power_w",
        window="20s",
        end=(t + timedelta(seconds=20)).isoformat(),
    )

    assert (compared["unit"], compared["start"]) == ("W", "2026-10-04T03:00:00Z")
    ranked = [
        n for n in compared["nodes"] if n["node_id"] in {str(quiet.node_id), str(busy.node_id)}
    ]
    assert [(n["name"], n["avg"], n["max"], n["sample_count"]) for n in ranked] == [
        (busy.name, 10.5, 20.0, 20),
        (quiet.name, 5.0, 5.0, 10),
    ]
    assert ranked[0]["p95"] == pytest.approx(19.05)  # 1 + 0.95 * 19


@pytest.mark.parametrize("window", ["soon", "-5m", "0s"])
async def test_an_unreadable_window_is_a_tool_error_with_examples(mcp: Client, window: str) -> None:
    error = await tool_error(mcp, "compare_nodes", metric="cpu.package.power_w", window=window)

    assert f"Cannot read window {window!r}" in error
    assert "`15m`" in error


def snapshot(t: datetime, *procs: tuple[int, str, float]) -> list[dict[str, Any]]:
    """Process snapshots at `t`: (pid, name, cpu %), busiest first."""
    return [
        {"time": t.isoformat(), "rank": r, "pid": pid, "name": name, "cpu_pct": cpu}
        for r, (pid, name, cpu) in enumerate(procs, start=1)
    ]


async def test_get_power_efficiency_ranks_workloads_as_a_labelled_estimate(
    mcp: Client, register: Callable[..., Any], live_api: str
) -> None:
    t = datetime(2026, 10, 5, 3, tzinfo=UTC)  # a day no other test writes to
    hot, cool = register(), register()
    # hot: 100 W, mcp-render alone at 1 core -> 200 J and 2 CPU-s over 2 s: 100 J/CPU-s.
    # cool: 20 W, mcp-build alone at 1 core -> 40 J and 2 CPU-s: 20 J/CPU-s.
    for node, watts, workload in [(hot, 100.0, "mcp-render"), (cool, 20.0, "mcp-build")]:
        times = every_second(t, 2)
        node.ingest(
            live_api,
            [(s, "cpu.package.power_w", watts) for s in times],
            [p for s in times for p in snapshot(s, (7, workload, 100.0))],
        )

    ranking = await call(
        mcp, "get_power_efficiency", window="2s", end=(t + timedelta(seconds=2)).isoformat()
    )

    assert ranking["estimate"] is True
    assert ranking["method"] == "cpu-gpu-time-share"
    assert [
        (w["name"], w["energy_j"], w["cpu_seconds"], w["joules_per_cpu_second"])
        for w in ranking["workloads"]
    ] == [("mcp-render", 200.0, 2.0, 100.0), ("mcp-build", 40.0, 2.0, 20.0)]


async def test_find_anomalies_lists_what_the_detector_found(
    mcp: Client, register: Callable[..., Any], live_api: str, api_settings: Settings
) -> None:
    # One Sample a minute: 30 minutes at 9/11 W, then 3 minutes near 100 W.
    t = datetime(2026, 10, 7, 3, tzinfo=UTC)
    node = register()
    power = [9.0 + 2 * (i % 2) for i in range(30)] + [100.0, 120.0, 100.0, 10.0]
    node.ingest(
        live_api,
        [(t + timedelta(minutes=i), "cpu.package.power_w", v) for i, v in enumerate(power)],
    )
    end = t + timedelta(minutes=len(power))
    with psycopg.connect(api_settings.database_url, autocommit=True) as conn:
        conn.execute("CALL refresh_continuous_aggregate('samples_1m', %s, %s)", (t, end))
        run_once(conn, DetectorConfig(window=20, min_points=10), now=end + timedelta(minutes=1))

    found = await call(mcp, "find_anomalies", window="1h", node=node.name, end=end.isoformat())

    assert [
        (a["node"], a["metric"], a["start"], a["end"], a["peak_value"], a["detector_version"])
        for a in found["anomalies"]
    ] == [
        (
            node.name,
            "cpu.package.power_w",
            "2026-10-07T03:30:00Z",
            "2026-10-07T03:33:00Z",
            120.0,
            "zscore-1(window=20,threshold=4,min_points=10,min_std_ratio=0.01)",
        )
    ]


async def test_find_anomalies_can_keep_to_one_detector_version(
    mcp: Client, register: Callable[..., Any], live_api: str, api_settings: Settings
) -> None:
    # The same spike found by the detector at threshold 4, then again at threshold 5.
    t = datetime(2026, 10, 10, 3, tzinfo=UTC)
    node = register()
    end = spike_then_detect(api_settings, live_api, [node], t, ONGOING)
    with psycopg.connect(api_settings.database_url, autocommit=True) as conn:
        config = DetectorConfig(window=20, threshold=5.0, min_points=10)
        run_once(conn, config, now=end + timedelta(minutes=1))
    v5 = "zscore-1(window=20,threshold=5,min_points=10,min_std_ratio=0.01)"

    every = await call(mcp, "find_anomalies", window="1h", node=node.name, end=end.isoformat())
    one = await call(
        mcp,
        "find_anomalies",
        window="1h",
        node=node.name,
        end=end.isoformat(),
        detector_version=v5,
    )

    assert len({a["detector_version"] for a in every["anomalies"]}) == 2
    assert [a["detector_version"] for a in one["anomalies"]] == [v5]


def spike_then_detect(
    api_settings: Settings, live_api: str, nodes: list[Any], t: datetime, power: list[float]
) -> datetime:
    """Ingests one power Sample a minute on each Node, then runs the real detector (09) once
    a minute after the last; returns the end of the last minute."""
    for node in nodes:
        node.ingest(
            live_api,
            [(t + timedelta(minutes=i), "cpu.package.power_w", v) for i, v in enumerate(power)],
        )
    end = t + timedelta(minutes=len(power))
    with psycopg.connect(api_settings.database_url, autocommit=True) as conn:
        conn.execute("CALL refresh_continuous_aggregate('samples_1m', %s, %s)", (t, end))
        run_once(conn, DetectorConfig(window=20, min_points=10), now=end + timedelta(minutes=1))
    return end


# 30 minutes at 9/11 W, then a spike still going on at the last minute examined.
ONGOING = [9.0 + 2 * (i % 2) for i in range(30)] + [100.0, 120.0, 100.0]


async def test_find_anomalies_shows_an_ongoing_anomaly_with_a_null_end(
    mcp: Client, register: Callable[..., Any], live_api: str, api_settings: Settings
) -> None:
    t = datetime(2026, 10, 8, 3, tzinfo=UTC)
    node, other = register(), register()
    end = spike_then_detect(api_settings, live_api, [node, other], t, ONGOING)

    found = await call(mcp, "find_anomalies", window="1h", node=node.name, end=end.isoformat())

    assert found == {
        "start": "2026-10-08T02:33:00Z",
        "end": "2026-10-08T03:33:00Z",
        "anomalies": [
            {
                "node_id": str(node.node_id),
                "node": node.name,
                "metric": "cpu.package.power_w",
                "start": "2026-10-08T03:30:00Z",
                "end": None,
                "peak_z": found["anomalies"][0]["peak_z"],
                "peak_value": 120.0,
                "detector_version": (
                    "zscore-1(window=20,threshold=4,min_points=10,min_std_ratio=0.01)"
                ),
            }
        ],
    }
    assert found["anomalies"][0]["peak_z"] > 4


async def test_find_anomalies_across_the_fleet_names_each_node(
    mcp: Client, register: Callable[..., Any], live_api: str, api_settings: Settings
) -> None:
    t = datetime(2026, 10, 9, 3, tzinfo=UTC)
    first, second = register(), register()
    end = spike_then_detect(api_settings, live_api, [first, second], t, ONGOING)

    found = await call(mcp, "find_anomalies", window="1h", end=end.isoformat())

    # Other tests' ongoing Anomalies overlap this window too (they never end), so keep ours.
    ours = {first.name, second.name}
    assert sorted(
        (a["node"], a["start"], a["end"]) for a in found["anomalies"] if a["node"] in ours
    ) == [
        (first.name, "2026-10-09T03:30:00Z", None),
        (second.name, "2026-10-09T03:30:00Z", None),
    ]


async def test_get_events_around_brings_processes_attribution_and_anomalies_together(
    mcp: Client, register: Callable[..., Any], live_api: str
) -> None:
    t = datetime(2026, 10, 6, 3, tzinfo=UTC)
    node = register()
    times = every_second(t, 10)
    node.ingest(
        live_api,
        [(s, "cpu.package.power_w", 40.0) for s in times],
        [p for s in times for p in snapshot(s, (100, "stress-ng", 300.0), (200, "bash", 100.0))],
    )

    events = await call(
        mcp,
        "get_events_around",
        node=node.name,
        timestamp=(t + timedelta(seconds=5)).isoformat(),
        window="5s",
    )

    assert (events["node"], events["start"], events["end"]) == (
        node.name,
        "2026-10-06T03:00:00Z",
        "2026-10-06T03:00:10Z",
    )
    # Steady power: the detector finds nothing.
    assert events["anomalies"]["anomalies"] == []
    top = events["processes"]["top"]
    assert [(p["name"], p["cpu_pct_avg"], p["seen"]) for p in top] == [
        ("stress-ng", 300.0, 10),
        ("bash", 100.0, 10),
    ]
    attribution = events["attribution"]
    assert attribution["estimate"] is True
    assert attribution["method"] == "cpu-gpu-time-share"
    # 40 W split 3:1 by CPU share over 10 s: stress-ng 30 W, 300 J, 30 CPU-s; bash 10 W.
    assert [
        (p["name"], p["share"], p["power_w"], p["energy_j"], p["cpu_seconds"])
        for p in attribution["processes"]
    ] == [("stress-ng", 0.75, 30.0, 300.0, 30.0), ("bash", 0.25, 10.0, 100.0, 10.0)]


async def test_get_events_around_includes_an_ongoing_anomaly_that_began_before_the_window(
    mcp: Client, register: Callable[..., Any], live_api: str, api_settings: Settings
) -> None:
    t = datetime(2026, 10, 10, 3, tzinfo=UTC)
    node = register()
    end = spike_then_detect(api_settings, live_api, [node], t, ONGOING)

    # The window [03:32, 03:34) starts after the Anomaly (03:30, still going on) did.
    events = await call(
        mcp,
        "get_events_around",
        node=node.name,
        timestamp=end.isoformat(),
        window="1m",
    )

    assert [
        (a["metric"], a["start"], a["end"], a["peak_value"])
        for a in events["anomalies"]["anomalies"]
    ] == [("cpu.package.power_w", "2026-10-10T03:30:00Z", None, 120.0)]
    assert "available" not in events["anomalies"]


async def test_every_tool_declares_a_structured_output_schema(mcp: Client) -> None:
    tools = (await mcp.list_tools()).tools

    assert sorted(t.name for t in tools) == [
        "compare_nodes",
        "describe_node",
        "find_anomalies",
        "get_events_around",
        "get_metrics",
        "get_power_efficiency",
        "list_nodes",
    ]
    for tool in tools:
        assert tool.output_schema is not None, tool.name
        assert tool.output_schema["type"] == "object", tool.name
        assert tool.description, tool.name


async def test_incident_summary_prompt_walks_the_client_through_gathering_evidence(
    mcp: Client,
) -> None:
    prompt = await mcp.get_prompt(
        "incident_summary", {"node": "sim-3", "timestamp": "2026-12-01T14:05:00Z"}
    )

    (message,) = prompt.messages
    assert message.role == "user"
    text: str = message.content.text  # type: ignore[union-attr]
    assert "sim-3" in text
    assert "2026-12-01T14:05:00Z" in text
    for tool in ("describe_node", "get_events_around", "get_metrics", "compare_nodes"):
        assert f"`{tool}`" in text
    assert "estimate" in text


async def test_an_unreachable_api_is_a_tool_error_not_a_crash() -> None:
    async with Client(build_server("http://127.0.0.1:9")) as mcp:  # discard port: nothing there
        error = await tool_error(mcp, "list_nodes")

    assert "Could not reach the platform API at http://127.0.0.1:9" in error
