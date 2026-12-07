"""Drive Simulated nodes once a second and hand their Samples to the edge sender.

`start` runs one Node; `start_fleet` runs many in one loop (no threads) and writes the
ground-truth file of the Injected faults they played (see `ptp_simulator.ground_truth`).
"""

import contextlib
import dataclasses
import logging
import os
import random
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol, runtime_checkable

import httpx2

from ptp_contracts import NodeCredentials, NodeRegistration, ProcessSnapshot, Sample, SampleBatch
from ptp_contracts.samples import IngestResult
from ptp_sender import (
    BatchingSender,
    IngestClient,
    IngestUnavailable,
    ReliableSender,
    SenderConfig,
    SenderMetrics,
    build_sender,
    register,
)
from ptp_simulator.ground_truth import GroundTruth, GroundTruthNode, InjectedFault
from ptp_simulator.scenarios import SCENARIOS, DesktopScenario, FaultSchedule

log = logging.getLogger(__name__)


class Scenario(Protocol):
    def samples_at(self, time: datetime) -> list[Sample]: ...


@runtime_checkable
class ProcessScenario(Protocol):
    """A scenario that also reports its top processes, called right after `samples_at`."""

    def processes_at(self, time: datetime) -> list[ProcessSnapshot]: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class _Span:
    """First and last tick of a run, kept up to date so Ctrl-C still knows them."""

    first: datetime | None = None
    last: datetime | None = None


def _drive(
    nodes: Sequence[tuple[Scenario, BatchingSender]],
    *,
    duration_s: float | None,
    interval_s: float,
    wall: Callable[[], datetime],
    sleep: Callable[[float], None],
    clock: Callable[[], float] | None,
    span: _Span,
) -> None:
    """Every `interval_s`, stamp one time and take each Node's Samples at it. With `clock`,
    sleep only what is left of the interval, so a large fleet does not drift."""
    ticks = None if duration_s is None else round(duration_s / interval_s)
    taken = 0
    next_tick = clock() if clock else 0.0
    try:
        while ticks is None or taken < ticks:
            now = wall()
            span.first = span.first or now
            span.last = now
            for scenario, sender in nodes:
                samples = scenario.samples_at(now)
                processes = (
                    scenario.processes_at(now) if isinstance(scenario, ProcessScenario) else []
                )
                sender.add(samples, processes)
            taken += 1
            if clock:
                next_tick += interval_s
                sleep(max(0.0, next_tick - clock()))
            else:
                sleep(interval_s)
    finally:
        for _, sender in nodes:
            sender.flush()


def run(
    scenario: Scenario,
    sender: BatchingSender,
    *,
    duration_s: float | None = None,
    interval_s: float = 1.0,
    wall: Callable[[], datetime] = _utc_now,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Take Samples (and process snapshots, if the scenario has them) every `interval_s`,
    stamped with this Node's clock, until `duration_s` has passed, or forever when it is None;
    whatever is still buffered is sent at the end."""
    _drive(
        [(scenario, sender)],
        duration_s=duration_s,
        interval_s=interval_s,
        wall=wall,
        sleep=sleep,
        clock=None,
        span=_Span(),
    )


class _OutageClient(IngestClient):
    """Fails every send while the scenario says the Node is offline, as a dead link would."""

    def __init__(self, http: httpx2.Client, token: str, offline: Callable[[], bool]) -> None:
        super().__init__(http, token)
        self._offline = offline

    def send(self, batch: SampleBatch) -> IngestResult:
        if self._offline():
            raise IngestUnavailable("simulated network outage")
        return super().send(batch)


@dataclass(frozen=True)
class RunningNode:
    name: str
    scenario: DesktopScenario
    creds: NodeCredentials
    sender: BatchingSender
    delivery: ReliableSender


def _launch(
    http: httpx2.Client,
    scenario: DesktopScenario,
    *,
    name: str,
    credentials_file: Path,
    config: SenderConfig,
    metrics_port: int | None,
    clock: Callable[[], float],
) -> RunningNode:
    """Register the Node with its scenario's Capabilities and build its sender."""
    registration = NodeRegistration(name=name, kind="simulated", capabilities=scenario.capabilities)
    creds = register(http, registration, credentials_file)
    client = _OutageClient(http, creds.token, scenario.offline_now)
    sender, delivery = build_sender(config, http, creds.token, clock=clock, client=client)
    if metrics_port:
        SenderMetrics(delivery).serve(metrics_port)
    return RunningNode(name, scenario, creds, sender, delivery)


def start(
    http: httpx2.Client,
    scenario: DesktopScenario,
    *,
    name: str,
    credentials_file: Path,
    config: SenderConfig,
    duration_s: float | None = None,
    metrics_port: int | None = None,
    wall: Callable[[], datetime] = _utc_now,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[NodeCredentials, ReliableSender]:
    """Start a Simulated node: register it with the scenario's Capabilities, then run it
    until `duration_s` has passed or Ctrl-C.

    With `metrics_port`, the sender's Prometheus metrics are served on 127.0.0.1:PORT.
    Returns the Node's credentials and its sender, whose counters say how delivery went.
    """
    node = _launch(
        http,
        scenario,
        name=name,
        credentials_file=credentials_file,
        config=config,
        metrics_port=metrics_port,
        clock=clock,
    )
    with contextlib.suppress(KeyboardInterrupt):
        _drive(
            [(scenario, node.sender)],
            duration_s=duration_s,
            interval_s=1.0,
            wall=wall,
            sleep=sleep,
            clock=None,
            span=_Span(),
        )
    return node.creds, node.delivery


@dataclass(frozen=True)
class NodePlan:
    """One Node of a fleet: its name and the scenario it plays (seeded with `seed`)."""

    name: str
    scenario: DesktopScenario
    seed: int


def plan_fleet(
    *,
    nodes: int,
    scenarios: Sequence[str],
    name: str | None = None,
    seed: int | None = None,
    schedule: FaultSchedule | None = None,
) -> list[NodePlan]:
    """Deal `scenarios` round-robin over `nodes` Nodes.

    Names: one Node is called `name` (default `sim-1`); several are `<name>-1` ... `<name>-N`
    (default prefix `sim`). Node i (from 0) plays with seed `seed + i`; without a seed, a
    random one is drawn (and recorded in the ground-truth file).
    """
    if nodes < 1:
        raise ValueError("nodes must be at least 1")
    unknown = [s for s in scenarios if s not in SCENARIOS]
    if unknown or not scenarios:
        raise ValueError(f"unknown scenario {unknown}; choose from {sorted(SCENARIOS)}")
    if seed is None:
        seed = random.SystemRandom().randrange(2**31)
    if nodes == 1:
        names = [name or "sim-1"]
    else:
        names = [f"{name or 'sim'}-{i}" for i in range(1, nodes + 1)]
    return [
        NodePlan(
            n,
            SCENARIOS[scenarios[i % len(scenarios)]](seed=seed + i, schedule=schedule),
            seed + i,
        )
        for i, n in enumerate(names)
    ]


def start_fleet(
    http: httpx2.Client,
    plan: Sequence[NodePlan],
    *,
    credentials_dir: Path,
    config: SenderConfig,
    ground_truth_file: Path,
    duration_s: float | None = None,
    metrics_port: int | None = None,
    wall: Callable[[], datetime] = _utc_now,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[RunningNode]:
    """Register every planned Node, run them together until `duration_s` or Ctrl-C, then
    write the ground-truth file of the Injected faults they played.

    Credentials are kept in `<credentials_dir>/<name>.json`. With several Nodes and an
    explicit `config.spool_dir`, each Node spools under `<spool_dir>/<name>`. With
    `metrics_port`, Node i (from 0) serves its sender metrics on `metrics_port + i`.
    """
    running = []
    for i, p in enumerate(plan):
        node_config = config
        if config.spool_dir is not None and len(plan) > 1:
            node_config = dataclasses.replace(config, spool_dir=config.spool_dir / p.name)
        running.append(
            _launch(
                http,
                p.scenario,
                name=p.name,
                credentials_file=credentials_dir / f"{p.name}.json",
                config=node_config,
                metrics_port=metrics_port + i if metrics_port else None,
                clock=clock,
            )
        )
    span = _Span()
    try:
        with contextlib.suppress(KeyboardInterrupt):
            _drive(
                [(n.scenario, n.sender) for n in running],
                duration_s=duration_s,
                interval_s=1.0,
                wall=wall,
                sleep=sleep,
                clock=clock,
                span=span,
            )
    finally:
        if span.first is not None and span.last is not None:
            truth = _ground_truth(plan, running, span.first, span.last + timedelta(seconds=1))
            _write(ground_truth_file, truth)
            log.info(
                "ground truth: %d Injected faults on %d Nodes written to %s",
                len(truth.faults),
                len(running),
                ground_truth_file,
            )
    return running


def _ground_truth(
    plan: Sequence[NodePlan], running: Sequence[RunningNode], start: datetime, end: datetime
) -> GroundTruth:
    nodes: list[GroundTruthNode] = []
    faults: list[InjectedFault] = []
    for p, n in zip(plan, running, strict=True):
        nodes.append(
            GroundTruthNode(
                node_id=n.creds.node_id, name=n.name, scenario=n.scenario.name, seed=p.seed
            )
        )
        faults.extend(
            InjectedFault(
                node_id=n.creds.node_id,
                node_name=n.name,
                scenario=n.scenario.name,
                kind=f.kind,
                start=f.start,
                end=f.end,
                metrics=list(f.metrics),
                workload=f.workload,
            )
            for f in n.scenario.injected_faults(until=end)
        )
    faults.sort(key=lambda f: (f.start, f.node_name))
    return GroundTruth(seed=plan[0].seed, run_start=start, run_end=end, nodes=nodes, faults=faults)


def _write(path: Path, truth: GroundTruth) -> None:
    """Replace the file atomically, so a reader never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(truth.model_dump_json(indent=2) + "\n")
    os.replace(tmp, path)
