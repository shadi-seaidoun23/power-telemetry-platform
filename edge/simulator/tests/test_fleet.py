"""Seam 4: a fleet of Simulated nodes against a fake API; the ground-truth file it writes is
checked against the Samples the API actually received."""

import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
import pytest

from ptp_contracts import Sample, SampleBatch
from ptp_sender import SenderConfig
from ptp_simulator import FaultSchedule, GroundTruth, InjectedFault, plan_fleet, start_fleet

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)
SCHEDULE = FaultSchedule(first_at_s=300, duration_s=120, every_s=600, jitter_s=30)
ALL = ["idle", "steady-load", "power-spike", "thermal-throttle", "goes-offline"]


class FakeTime:
    def __init__(self) -> None:
        self.elapsed = 0.0

    def wall(self) -> datetime:
        return T0 + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds


class FakeApi:
    """Registers Nodes and stores ingested Samples per Node, noting when each batch arrived."""

    def __init__(self, time: FakeTime) -> None:
        self._time = time
        self.registrations: list[dict[str, Any]] = []
        self._node_by_token: dict[str, str] = {}
        self.samples: dict[str, list[Sample]] = defaultdict(list)
        self.arrivals: dict[str, list[datetime]] = defaultdict(list)
        self._batch_ids: set[str] = set()

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/nodes/register":
            body = json.loads(request.content)
            self.registrations.append(body)
            node_id, token = str(uuid4()), uuid4().hex
            self._node_by_token[token] = node_id
            return httpx2.Response(201, json={"node_id": node_id, "token": token})
        assert request.url.path == "/v1/ingest"
        node_id = self._node_by_token[request.headers["Authorization"].removeprefix("Bearer ")]
        batch = SampleBatch.model_validate_json(request.content)
        duplicate = str(batch.batch_id) in self._batch_ids
        if not duplicate:
            self._batch_ids.add(str(batch.batch_id))
            self.samples[node_id].extend(batch.samples)
            self.arrivals[node_id].append(self._time.wall())
        return httpx2.Response(
            200,
            json={
                "batch_id": str(batch.batch_id),
                "accepted": len(batch.samples),
                "duplicate": duplicate,
                "committed_at": self._time.wall().isoformat(),
            },
        )


def values(api: FakeApi, node_id: str, metric: str, start: datetime, end: datetime) -> list[float]:
    return [s.value for s in api.samples[node_id] if s.metric == metric and start <= s.time < end]


@pytest.fixture(scope="module")
def fleet_run(tmp_path_factory: pytest.TempPathFactory) -> tuple[FakeApi, GroundTruth, Path]:
    tmp_path = tmp_path_factory.mktemp("fleet")
    time = FakeTime()
    api = FakeApi(time)
    ground_truth_file = tmp_path / "ground-truth.json"
    with httpx2.Client(base_url="http://api", transport=httpx2.MockTransport(api.handle)) as http:
        start_fleet(
            http,
            plan_fleet(nodes=10, scenarios=ALL, seed=5, schedule=SCHEDULE),
            credentials_dir=tmp_path / "creds",
            config=SenderConfig(spool_dir=tmp_path / "spool", retry_max_delay_s=20),
            ground_truth_file=ground_truth_file,
            duration_s=1200,
            wall=time.wall,
            sleep=time.sleep,
            clock=time.monotonic,
        )
    truth = GroundTruth.model_validate_json(ground_truth_file.read_bytes())
    return api, truth, tmp_path


def test_a_fleet_registers_each_node_with_its_capabilities_and_scenario(
    fleet_run: tuple[FakeApi, GroundTruth, Path],
) -> None:
    api, truth, _ = fleet_run

    assert [r["name"] for r in api.registrations] == [f"sim-{i}" for i in range(1, 11)]
    assert {r["kind"] for r in api.registrations} == {"simulated"}
    for r in api.registrations:
        assert {m["name"] for m in r["capabilities"]["metrics"]} >= {
            "cpu.package.power_w",
            "cpu.util_pct",
            "cpu.temp_c",
            "cpu.freq_mhz",
        }
    assert [n.scenario for n in truth.nodes] == ALL * 2
    assert truth.run_start == T0
    assert truth.run_end == T0 + timedelta(seconds=1200)


def test_the_ground_truth_lists_two_faults_per_faulty_node_and_none_for_the_others(
    fleet_run: tuple[FakeApi, GroundTruth, Path],
) -> None:
    _, truth, _ = fleet_run
    by_node: dict[str, list[InjectedFault]] = defaultdict(list)
    for f in truth.faults:
        by_node[f.node_name].append(f)

    expected_kind = {"power-spike": "power-spike", "thermal-throttle": "thermal-throttle"}
    expected_kind["goes-offline"] = "offline"
    for node in truth.nodes:
        faults = by_node[node.name]
        if node.scenario in expected_kind:
            assert [f.kind for f in faults] == [expected_kind[node.scenario]] * 2, node
            assert all(f.node_id == node.node_id and f.scenario == node.scenario for f in faults)
        else:
            assert faults == [], node


def test_power_spikes_and_throttling_appear_in_the_delivered_samples_where_the_truth_says(
    fleet_run: tuple[FakeApi, GroundTruth, Path],
) -> None:
    api, truth, _ = fleet_run
    minute = timedelta(minutes=1)
    checked = 0
    for f in truth.faults:
        node = str(f.node_id)
        before = (f.start - 2 * minute, f.start - minute / 2)
        if f.kind == "power-spike":
            assert min(values(api, node, "cpu.package.power_w", f.start, f.end)) > 60
            assert max(values(api, node, "cpu.package.power_w", *before)) < 25
            checked += 1
        elif f.kind == "thermal-throttle":
            settled = (f.start + minute, f.end)
            assert min(values(api, node, "cpu.temp_c", *settled)) > 84
            assert max(values(api, node, "cpu.temp_c", *before)) < 80
            throttled = values(api, node, "cpu.freq_mhz", *settled)
            normal = values(api, node, "cpu.freq_mhz", *before)
            assert sum(throttled) / len(throttled) < 0.85 * sum(normal) / len(normal)
            checked += 1
    assert checked == 8


def test_an_offline_node_sends_nothing_during_its_fault_then_drains_its_spool(
    fleet_run: tuple[FakeApi, GroundTruth, Path],
) -> None:
    api, truth, _ = fleet_run
    offline = [f for f in truth.faults if f.kind == "offline"]
    assert len(offline) == 4

    for f in offline:
        node = str(f.node_id)
        assert not [t for t in api.arrivals[node] if f.start <= t < f.end]
        # Every second of the outage was still sampled and arrived afterwards.
        delivered = sorted({s.time for s in api.samples[node] if f.start <= s.time < f.end})
        assert len(delivered) == (f.end - f.start).total_seconds()
        assert any(f.end <= t < f.end + timedelta(minutes=1) for t in api.arrivals[node])


def test_every_node_delivers_each_second_of_the_run_exactly_once(
    fleet_run: tuple[FakeApi, GroundTruth, Path],
) -> None:
    api, truth, _ = fleet_run
    for node in truth.nodes:
        times = [s.time for s in api.samples[str(node.node_id)] if s.metric == "cpu.util_pct"]
        assert sorted(times) == [T0 + timedelta(seconds=i) for i in range(1200)], node.name


def test_plan_fleet_deals_scenarios_round_robin_with_distinct_seeds() -> None:
    plan = plan_fleet(nodes=3, scenarios=["idle", "power-spike"], seed=9)

    assert [(p.name, p.scenario.name) for p in plan] == [
        ("sim-1", "idle"),
        ("sim-2", "power-spike"),
        ("sim-3", "idle"),
    ]
    assert len({p.seed for p in plan}) == 3
    assert [p.name for p in plan_fleet(nodes=1, scenarios=["idle"], name="desk")] == ["desk"]
    assert [p.name for p in plan_fleet(nodes=2, scenarios=["idle"], name="lab")] == [
        "lab-1",
        "lab-2",
    ]
    with pytest.raises(ValueError, match="unknown scenario"):
        plan_fleet(nodes=1, scenarios=["meltdown"])


def test_nodes_playing_the_same_scenario_differ_in_values_and_fault_times(
    fleet_run: tuple[FakeApi, GroundTruth, Path],
) -> None:
    api, truth, _ = fleet_run
    for scenario in ("power-spike", "thermal-throttle", "goes-offline"):
        a, b = [n for n in truth.nodes if n.scenario == scenario]
        assert values(
            api, str(a.node_id), "cpu.package.power_w", T0, T0 + timedelta(minutes=1)
        ) != (values(api, str(b.node_id), "cpu.package.power_w", T0, T0 + timedelta(minutes=1)))
        starts = {f.start for f in truth.faults if f.node_id in (a.node_id, b.node_id)}
        assert len(starts) == 4, scenario


def test_an_outage_due_just_after_the_last_tick_does_not_hold_back_the_final_batch(
    tmp_path: Path,
) -> None:
    time = FakeTime()
    api = FakeApi(time)
    outage_at_end = FaultSchedule(first_at_s=40, duration_s=10, every_s=60, jitter_s=0)
    with httpx2.Client(base_url="http://api", transport=httpx2.MockTransport(api.handle)) as http:
        (node,) = start_fleet(
            http,
            plan_fleet(nodes=1, scenarios=["goes-offline"], seed=1, schedule=outage_at_end),
            credentials_dir=tmp_path / "creds",
            config=SenderConfig(spool_dir=tmp_path / "spool"),
            ground_truth_file=tmp_path / "truth.json",
            duration_s=40,
            wall=time.wall,
            sleep=time.sleep,
            clock=time.monotonic,
        )

    assert node.delivery.spool_depth == 0
    assert GroundTruth.model_validate_json((tmp_path / "truth.json").read_bytes()).faults == []
