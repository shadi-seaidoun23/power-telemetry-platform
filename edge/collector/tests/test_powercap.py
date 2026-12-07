"""CPU energy counter Source (powercap) on fake sysfs trees."""

import os
from datetime import UTC, datetime

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ptp_collector.fake_sysfs import FakeClock, FakeSys
from ptp_collector.powercap import PowercapSource

T0 = datetime(2026, 12, 7, 9, tzinfo=UTC)


def values(source: PowercapSource) -> dict[str, float]:
    return {s.metric: s.value for s in source.read(T0).samples}


def test_package_power_is_the_energy_used_per_second(sysfs: FakeSys, clock: FakeClock) -> None:
    counter = sysfs.rapl_zone("intel-rapl:0", "package-0", energy_uj=1_000_000)
    source = PowercapSource(sysfs.root, clock=clock)
    assert source.probe().available

    first = values(source)
    clock.advance(2.0)
    counter.write_text("26000000\n")

    assert first == {}
    assert values(source) == {"cpu.package.power_w": 12.5}


@settings(max_examples=200, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    max_range=st.integers(min_value=1_000, max_value=2**40),
    data=st.data(),
    seconds=st.floats(min_value=0.1, max_value=10.0),
)
def test_power_across_a_counter_wraparound_is_the_energy_actually_used(
    sysfs: FakeSys, clock: FakeClock, max_range: int, data: st.DataObject, seconds: float
) -> None:
    """The counter restarts from 0 after `max_energy_range_uj`; any use below one full range
    between two reads is recovered exactly, whether or not it wrapped."""
    before = data.draw(st.integers(min_value=0, max_value=max_range - 1), label="before")
    used = data.draw(st.integers(min_value=0, max_value=max_range - 1), label="used")
    counter = sysfs.rapl_zone(
        "intel-rapl:0", "package-0", energy_uj=before, max_energy_range_uj=max_range
    )
    source = PowercapSource(sysfs.root, clock=clock)
    source.probe()
    values(source)
    clock.advance(seconds)
    counter.write_text(f"{(before + used) % max_range}\n")

    assert values(source)["cpu.package.power_w"] == pytest.approx(used / 1e6 / seconds)


@settings(max_examples=200, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    max_range=st.integers(min_value=1, max_value=2**40),
    before=st.integers(min_value=0, max_value=2**41),
    after=st.integers(min_value=0, max_value=2**41),
)
def test_power_is_never_negative_whatever_the_counter_reads(
    sysfs: FakeSys, clock: FakeClock, max_range: int, before: int, after: int
) -> None:
    """Even a counter beyond its advertised range gives no Sample rather than a negative one."""
    counter = sysfs.rapl_zone(
        "intel-rapl:0", "package-0", energy_uj=before, max_energy_range_uj=max_range
    )
    source = PowercapSource(sysfs.root, clock=clock)
    source.probe()
    values(source)
    clock.advance(1.0)
    counter.write_text(f"{after}\n")

    assert all(v >= 0 for v in values(source).values())


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads files whatever their mode")
def test_a_root_only_counter_is_reported_as_permission_denied(sysfs: FakeSys) -> None:
    """Since CVE-2020-8694 `energy_uj` is mode 0400, root only, unless a udev rule opens it."""
    counter = sysfs.rapl_zone("intel-rapl:0", "package-0", energy_uj=5)
    counter.chmod(0o000)

    probe = PowercapSource(sysfs.root).probe()

    assert not probe.available
    assert probe.reason is not None
    assert "permission denied" in probe.reason
    assert str(counter) in probe.reason


def test_a_machine_without_cpu_energy_counters_has_no_powercap(sysfs: FakeSys) -> None:
    sysfs.write("class/hwmon/hwmon0/name", "acpitz")

    probe = PowercapSource(sysfs.root).probe()

    assert not probe.available
    assert probe.reason == f"no CPU package energy counter under {sysfs.root}/class/powercap"


def test_package_power_adds_up_every_package_and_ignores_subzones(
    sysfs: FakeSys, clock: FakeClock
) -> None:
    zones = [
        sysfs.rapl_zone("intel-rapl:0", "package-0"),
        sysfs.rapl_zone("intel-rapl:0:0", "core"),
        sysfs.rapl_zone("intel-rapl:1", "package-1"),
        sysfs.rapl_zone("intel-rapl:2", "psys"),
    ]
    source = PowercapSource(sysfs.root, clock=clock)
    source.probe()
    values(source)
    clock.advance(1.0)
    for zone, used in zip(zones, (30_000_000, 20_000_000, 15_000_000, 99_000_000), strict=True):
        zone.write_text(f"{used}\n")

    assert values(source) == {"cpu.package.power_w": 45.0}
