"""`make demo`'s history: the demo fleet's past minutes, played against a fake API at the HTTP
boundary. The detector needs a baseline of 15+ one-minute points before it can flag anything,
so the demo replays that history first; these tests check what the API receives."""

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from demo_history import DEMO_SCENARIOS, backfill

from ptp_contracts import Sample, SampleBatch

NOW = datetime(2026, 12, 7, 15, 30, 20, tzinfo=UTC)


class FakeApi:
    """Registers Nodes (the same name again gets the same ID) and keeps their Samples."""

    def __init__(self) -> None:
        self.names: dict[str, str] = {}
        self._name_by_token: dict[str, str] = {}
        self.samples: dict[str, list[Sample]] = defaultdict(list)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/nodes/register":
            body: dict[str, Any] = json.loads(request.content)
            node_id = self.names.setdefault(body["name"], str(uuid4()))
            token = uuid4().hex
            self._name_by_token[token] = body["name"]
            return httpx2.Response(201, json={"node_id": node_id, "token": token})
        assert request.url.path == "/v1/ingest"
        name = self._name_by_token[request.headers["Authorization"].removeprefix("Bearer ")]
        batch = SampleBatch.model_validate_json(request.content)
        self.samples[name].extend(batch.samples)
        return httpx2.Response(
            200,
            json={
                "batch_id": str(batch.batch_id),
                "accepted": len(batch.samples),
                "duplicate": False,
                "committed_at": NOW.isoformat(),
            },
        )


@pytest.fixture(scope="module")
def history(tmp_path_factory: pytest.TempPathFactory) -> FakeApi:
    tmp = tmp_path_factory.mktemp("demo")
    api = FakeApi()
    with httpx2.Client(base_url="http://api", transport=httpx2.MockTransport(api.handle)) as http:
        backfill(http, minutes=20, workdir=tmp, credentials_dir=tmp / "nodes", now=NOW)
    return api


def test_the_five_demo_nodes_get_every_second_of_the_last_minutes_up_to_the_last_whole_minute(
    history: FakeApi,
) -> None:
    assert sorted(history.samples) == ["node-1", "node-2", "node-3", "node-4", "node-5"]
    for name, samples in history.samples.items():
        power = sorted(s.time for s in samples if s.metric == "cpu.package.power_w")
        assert len(power) == 20 * 60, name
        assert power[0] == datetime(2026, 12, 7, 15, 10, tzinfo=UTC), name
        assert power[-1] == datetime(2026, 12, 7, 15, 29, 59, tzinfo=UTC), name


def test_node_3_plays_power_spike_but_its_history_holds_no_spike(history: FakeApi) -> None:
    assert DEMO_SCENARIOS[2] == "power-spike"
    power = [s.value for s in history.samples["node-3"] if s.metric == "cpu.package.power_w"]
    assert max(power) < 40


def test_the_credentials_are_kept_where_the_live_fleet_looks_for_them(tmp_path: Path) -> None:
    """The live fleet (`python -m ptp_simulator --credentials-dir ...`) reads `<name>.json`,
    so it carries on as the same five Nodes instead of registering new ones."""
    api = FakeApi()
    with httpx2.Client(base_url="http://api", transport=httpx2.MockTransport(api.handle)) as http:
        backfill(http, minutes=1, workdir=tmp_path, credentials_dir=tmp_path / "nodes", now=NOW)
    for name, node_id in api.names.items():
        saved = json.loads((tmp_path / "nodes" / f"{name}.json").read_text())
        assert saved["node_id"] == node_id
