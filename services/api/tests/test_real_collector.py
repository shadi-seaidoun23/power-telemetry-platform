"""Seam 1 end to end: the Collector detects Sources on a fake sysfs tree (plus psutil on the
computer running the tests), registers as a real Node with those Capabilities, and its Samples
read back through `/v1`."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ptp_collector import known_sources, start
from ptp_collector.fake_sysfs import FakeClock, FakeSys
from ptp_sender import SenderConfig

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 30, 11, tzinfo=UTC)


def no_pynvml() -> object:
    raise ImportError("No module named 'pynvml'")


def test_a_real_node_registers_what_its_collector_found_and_sends_its_samples(
    api: TestClient, tmp_path: Path
) -> None:
    sysfs = FakeSys(tmp_path / "sys")
    counter = sysfs.rapl_zone("intel-rapl:0", "package-0", energy_uj=0)
    sysfs.hwmon(0, "coretemp", {"temp1_label": "Package id 0", "temp1_input": 52000})
    clock = FakeClock()
    start_s = clock.now

    def sleep(seconds: float) -> None:
        clock.advance(seconds)
        counter.write_text(f"{int(counter.read_text()) + round(35_000_000 * seconds)}\n")

    creds, delivery = start(
        api,
        known_sources(sysfs.root, clock=clock, nvml_load=no_pynvml),
        name="real-e2e",
        credentials_file=tmp_path / "real-e2e.json",
        config=SenderConfig(spool_dir=tmp_path / "spool"),
        duration_s=5,
        wall=lambda: T0 + timedelta(seconds=clock.now - start_s),
        sleep=sleep,
        clock=clock,
    )

    assert delivery.spool_depth == 0
    node = api.get(f"/v1/nodes/{creds.node_id}").json()
    assert node["kind"] == "real"
    declared = {m["name"]: m["source"] for m in node["capabilities"]["metrics"]}
    assert {k: declared[k] for k in ("cpu.package.power_w", "cpu.temp_c", "cpu.util_pct")} == {
        "cpu.package.power_w": "powercap",
        "cpu.temp_c": "hwmon",
        "cpu.util_pct": "psutil",
    }
    assert [s["source"] for s in node["capabilities"]["unavailable_sources"]] == [
        "amdgpu",
        "nvml",
    ]
    power = api.get(
        f"/v1/nodes/{creds.node_id}/metrics",
        params={
            "metric": "cpu.package.power_w",
            "start": T0.isoformat(),
            "end": (T0 + timedelta(minutes=1)).isoformat(),
        },
    ).json()
    assert [p["value"] for p in power["points"]] == [35.0, 35.0, 35.0, 35.0]
