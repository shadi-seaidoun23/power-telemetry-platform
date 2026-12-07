"""The MCP server: seven read-only tools and one prompt over the public `/v1` API.

It makes no LLM calls; the client's model does the reasoning. Every tool returns a Pydantic
model, so results arrive as typed structured output. API errors become tool errors with the
API's own explanation, so the model can correct its call instead of seeing a crash.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from functools import wraps
from typing import Annotated
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ptp_contracts import EfficiencyRanking, MetricComparison, Node, Resolution
from ptp_mcp.api import ApiError, ApiUnreachable, FleetApi
from ptp_mcp.durations import parse_window
from ptp_mcp.models import (
    AnomalyReport,
    EventsAround,
    MetricPoints,
    NodeDescription,
    NodeList,
    NodeSummary,
)

NodeRef = Annotated[str, Field(description="The Node's name (e.g. `sim-1`) or ID.")]

Time = Annotated[
    datetime,
    Field(description="ISO 8601, e.g. `2026-12-01T14:00:00Z`. Without a timezone: UTC."),
]
MetricRef = Annotated[
    str,
    Field(
        description="A metric the Node reports (see `describe_node`), e.g. `cpu.package.power_w`."
    ),
]
Window = Annotated[
    str, Field(description="How far back from `end`: `90s`, `15m`, `1h`, `2d` or ISO 8601 `PT1H`.")
]
End = Annotated[
    datetime | None,
    Field(description="End of the window, ISO 8601 (UTC if no timezone). Default: now."),
]

INSTRUCTIONS = """\
Read-only access to a fleet of Nodes (machines) reporting power and telemetry.
Start with `list_nodes`, then `describe_node` to see which metrics a Node reports: ask only
for those. Times are ISO 8601 with a timezone (UTC if unsure). Attribution (each process's
estimated share of a Node's power) is always an estimate, never a measurement; say so when you
use it."""

INCIDENT_SUMMARY = """\
Investigate what happened on Node `{node}` around {timestamp} and write a short Incident \
summary. Use the tools; don't guess.

1. `describe_node` for `{node}`: which metrics it reports (ask for no others) and whether it \
is stale.
2. `get_events_around` for `{node}` at {timestamp} (window `5m`; widen to `30m` if nothing \
stands out): its Anomalies, top processes and the Attribution of its power.
3. `get_metrics` for the metrics involved, from about 30 minutes before to 30 minutes after \
(resolution `1m`), to see when it started, how high it went and when it ended.
4. `compare_nodes` on the main metric over the same span, to tell a fleet-wide change from \
one Node's problem.
5. If it helps, `find_anomalies` over the surrounding hours, for similar events before.

Then write the Incident summary in at most 150 words:
- **What happened:** metric, peak value with its unit, start and end times (UTC).
- **Likely cause:** the process or workload, and why you think so.
- **Evidence:** the exact numbers and which tool they came from.
- **Confidence and gaps:** say that Attribution (each process's share of power) is an \
estimate, not a measurement; say whether the Anomaly is still going on (`end` null); name any \
data that was missing (for example a metric the Node does not report, or the Node was stale).
"""


def _api_errors_as_tool_errors[**P, R](fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    @wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await fn(*args, **kwargs)
        except ApiUnreachable as e:
            raise ToolError(f"{e} Is the platform running?") from e
        except ApiError as e:
            raise ToolError(f"The platform API refused the request ({e.status}): {e.detail}") from e

    return wrapper


def build_server(api: FleetApi | str) -> MCPServer:
    """The server, reading from `api` (a client, or the API's base URL)."""
    fleet = api if isinstance(api, FleetApi) else FleetApi(api)
    server = MCPServer("ptp-fleet", instructions=INSTRUCTIONS)

    @server.tool()
    @_api_errors_as_tool_errors
    async def list_nodes() -> NodeList:
        """Every Node in the fleet: kind (real or simulated), when it was last heard from,
        whether it is stale (silent for too long), and the metrics it reports."""
        nodes = await fleet.list_nodes()
        return NodeList(nodes=[NodeSummary.of(n) for n in nodes])

    @server.tool()
    @_api_errors_as_tool_errors
    async def describe_node(node: NodeRef) -> NodeDescription:
        """One Node in detail, with its Capabilities: the metrics it can report (with units),
        grouped by the Source they are read from, plus the Sources its Collector could not use
        and why. Ask other tools only for these metrics."""
        return NodeDescription.of(await _resolve(fleet, node))

    @server.tool()
    @_api_errors_as_tool_errors
    async def get_metrics(
        node: NodeRef,
        metric: MetricRef,
        start: Time,
        end: Time,
        resolution: Annotated[
            Resolution,
            Field(
                description="`raw` (every Sample, ~1 per second), `1m` or `1h` (rollups with"
                " avg/min/max per bucket). Use `1m` for hours and `1h` for days."
            ),
        ] = "1m",
    ) -> MetricPoints:
        """One metric of one Node over [start, end), oldest first. A read returns a limited
        number of points: if refused, use a coarser `resolution` or a shorter window."""
        found = await _resolve(fleet, node)
        series = await fleet.metrics(found.node_id, metric, _utc(start), _utc(end), resolution)
        reported = [m.name for m in found.capabilities.metrics]
        if not series.points and metric not in reported:
            raise ToolError(
                f"{found.name} does not report `{metric}`. It reports: {', '.join(reported)}."
            )
        return MetricPoints.of(found, series)

    @server.tool()
    @_api_errors_as_tool_errors
    async def compare_nodes(
        metric: MetricRef, window: Window = "1h", end: End = None
    ) -> MetricComparison:
        """One metric across every Node that reported it in the window, highest average
        first, with p95, min and max: the way to spot the Node that stands out."""
        start, stop = _window(window, end)
        return await fleet.compare(metric, start, stop)

    @server.tool()
    @_api_errors_as_tool_errors
    async def get_power_efficiency(window: Window = "1h", end: End = None) -> EfficiencyRanking:
        """Workloads (processes grouped by name, across Nodes) ranked by estimated energy per
        CPU-second, least efficient first. Built on Attribution, so it is an estimate
        (`estimate: true`); `method` names how it was estimated."""
        start, stop = _window(window, end)
        return await fleet.efficiency(start, stop)

    @server.tool()
    @_api_errors_as_tool_errors
    async def find_anomalies(
        window: Window = "24h",
        node: Annotated[
            str | None, Field(description="Only this Node (name or ID). Default: the fleet.")
        ] = None,
        end: End = None,
        detector_version: Annotated[
            str | None,
            Field(
                description="Only Anomalies found by this detector version, as in each"
                " item's `detector_version`. Default: every version."
            ),
        ] = None,
    ) -> AnomalyReport:
        """Anomalies the platform's detector found overlapping the window: a metric unusually
        far from its rolling baseline (z-score) on a Node. `end` is null while one is still
        going on. After a detector settings change the same event can be listed once per
        `detector_version`. Follow up with `get_events_around`."""
        start, stop = _window(window, end)
        nodes = await fleet.list_nodes()
        node_id = None if node is None else (await _resolve(fleet, node)).node_id
        found = await fleet.anomalies(start, stop, node_id, detector_version)
        return AnomalyReport.of(start, stop, found, {n.node_id: n.name for n in nodes})

    @server.tool()
    @_api_errors_as_tool_errors
    async def get_events_around(
        node: NodeRef,
        timestamp: Annotated[datetime, Field(description="ISO 8601; without a timezone: UTC.")],
        window: Annotated[
            str,
            Field(description="How far either side of `timestamp`: `90s`, `5m`, `1h` (max 6h)."),
        ] = "5m",
    ) -> EventsAround:
        """What a Node was doing around a moment: its Anomalies, its top processes and an
        estimated per-process split of its power (Attribution, always an estimate). The
        evidence for explaining a spike."""
        found = await _resolve(fleet, node)
        at = _utc(timestamp)
        half = _duration(window)
        start, stop = at - half, at + half
        anomalies = await fleet.anomalies(start, stop, found.node_id)
        return EventsAround(
            node_id=found.node_id,
            node=found.name,
            timestamp=at,
            start=start,
            end=stop,
            anomalies=AnomalyReport.of(start, stop, anomalies, {found.node_id: found.name}),
            processes=await fleet.processes(found.node_id, at, half.total_seconds()),
            attribution=await fleet.attribution(found.node_id, start, stop),
        )

    @server.prompt()
    def incident_summary(
        node: Annotated[str, Field(description="The Node's name or ID.")],
        timestamp: Annotated[str, Field(description="When it happened, ISO 8601.")],
    ) -> str:
        """Investigate what happened on a Node around a moment and write a short Incident
        summary, with the evidence behind it."""
        return INCIDENT_SUMMARY.format(node=node, timestamp=timestamp)

    return server


async def _resolve(fleet: FleetApi, ref: str) -> Node:
    """The Node named `ref`, or with ID `ref`."""
    try:
        node_id = UUID(ref)
    except ValueError:
        node_id = None
    if node_id is not None:
        try:
            return await fleet.node(node_id)
        except ApiError as e:
            if e.status != 404:
                raise
    nodes = await fleet.list_nodes()
    for n in nodes:
        if n.name == ref:
            return n
    known = ", ".join(n.name for n in nodes[:50]) or "none"
    raise ToolError(f"No Node named or with ID {ref!r}. Known Nodes: {known}.")


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo is not None else t.replace(tzinfo=UTC)


def _duration(window: str) -> timedelta:
    try:
        return parse_window(window)
    except ValueError as e:
        raise ToolError(str(e)) from None


def _window(window: str, end: datetime | None) -> tuple[datetime, datetime]:
    """[end - window, end), with `end` defaulting to now."""
    length = _duration(window)
    stop = _utc(end) if end is not None else datetime.now(UTC)
    return stop - length, stop
