"""The Collector over fake sysfs trees: detection, Capabilities, and the once-a-second loop."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from ptp_collector.collector import collect, detect
from ptp_collector.fake_sysfs import FakeClock, FakeSys
from ptp_collector.hwmon import AmdGpuSource, CpuTempSource
from ptp_collector.nvml import NvmlSource
from ptp_collector.powercap import PowercapSource
from ptp_collector.source import Probe, SourceRead
from ptp_contracts import MetricCapability, SampleBatch, UnavailableSource
from ptp_sender import BatchingSender


def no_pynvml() -> object:
    raise ImportError("No module named 'pynvml'")


def intel_desktop(sysfs: FakeSys) -> None:
    """An Intel machine with a readable package counter and coretemp, but no AMD GPU."""
    sysfs.rapl_zone("intel-rapl:0", "package-0", energy_uj=1_000_000)
    sysfs.hwmon(0, "coretemp", {"temp1_label": "Package id 0", "temp1_input": 48000})


def test_detection_registers_what_was_found_and_logs_what_was_skipped_and_why(
    sysfs: FakeSys, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    intel_desktop(sysfs)
    caplog.set_level(logging.INFO)

    detection = detect(
        [
            PowercapSource(sysfs.root, clock=clock),
            CpuTempSource(sysfs.root),
            AmdGpuSource(sysfs.root),
            NvmlSource(load=no_pynvml),
        ]
    )

    caps = detection.capabilities
    assert [(m.name, m.source) for m in caps.metrics] == [
        ("cpu.package.power_w", "powercap"),
        ("cpu.temp_c", "hwmon"),
    ]
    assert caps.unavailable_sources == [
        UnavailableSource(source="amdgpu", reason=f"no amdgpu GPU under {sysfs.root}/class/hwmon"),
        UnavailableSource(source="nvml", reason="nvidia-ml-py is not installed"),
    ]
    assert [s.name for s in detection.sources] == ["powercap", "hwmon"]
    assert "Source powercap found: cpu.package.power_w" in caplog.messages
    assert "Source nvml skipped: nvidia-ml-py is not installed" in caplog.messages


class BrokenProbe:
    name = "broken"

    def probe(self) -> Probe:
        raise OSError("Input/output error")

    def read(self, time: datetime) -> SourceRead:
        raise AssertionError("never read: its probe failed")


def test_a_source_whose_probe_fails_is_skipped_and_the_others_still_count(
    sysfs: FakeSys,
) -> None:
    intel_desktop(sysfs)

    detection = detect([BrokenProbe(), CpuTempSource(sysfs.root)])

    assert [m.name for m in detection.capabilities.metrics] == ["cpu.temp_c"]
    assert detection.capabilities.unavailable_sources == [
        UnavailableSource(source="broken", reason="probe failed: OSError: Input/output error")
    ]


class OneGpuMetric:
    """Stands in for a second GPU Source that numbers its GPUs from 0 too."""

    name = "nvml"

    def probe(self) -> Probe:
        return Probe.found(
            self.name, [MetricCapability(name="gpu.0.power_w", unit="W", source=self.name)]
        )

    def read(self, time: datetime) -> SourceRead:
        raise AssertionError("never read: skipped")


def test_a_source_reporting_a_metric_already_taken_is_skipped(sysfs: FakeSys) -> None:
    sysfs.hwmon(0, "amdgpu", {"power1_input": 20_000_000})

    detection = detect([AmdGpuSource(sysfs.root), OneGpuMetric()])

    assert [m.source for m in detection.capabilities.metrics] == ["amdgpu"]
    assert detection.capabilities.unavailable_sources == [
        UnavailableSource(
            source="nvml", reason="its metric gpu.0.power_w is already reported by amdgpu"
        )
    ]


T0 = datetime(2026, 12, 7, 9, tzinfo=UTC)


class Machine:
    """Time on a fake machine whose CPU package uses 10 J every second."""

    def __init__(self, sysfs: FakeSys, clock: FakeClock) -> None:
        self.counter = sysfs.root / "class/powercap/intel-rapl:0/energy_uj"
        self.clock = clock
        self.start = clock.now

    def wall(self) -> datetime:
        return T0 + timedelta(seconds=self.clock.now - self.start)

    def sleep(self, seconds: float) -> None:
        self.clock.advance(seconds)
        if self.counter.exists():
            used = int(self.counter.read_text()) + round(10_000_000 * seconds)
            self.counter.write_text(f"{used}\n")


def run_collector(
    sysfs: FakeSys, clock: FakeClock, seconds: int, *, before_tick: Callable[[int], object] = id
) -> list[SampleBatch]:
    machine = Machine(sysfs, clock)
    detection = detect([PowercapSource(sysfs.root, clock=clock), CpuTempSource(sysfs.root)])
    batches: list[SampleBatch] = []
    sender = BatchingSender(batches.append, max_interval_s=3600, clock=clock)
    ticks = iter(range(seconds))

    def sleep(s: float) -> None:
        machine.sleep(s)
        before_tick(next(ticks, seconds))

    collect(
        detection.sources,
        sender,
        duration_s=seconds,
        wall=machine.wall,
        sleep=sleep,
        clock=clock,
    )
    return batches


def test_the_collector_sends_each_sources_samples_every_second(
    sysfs: FakeSys, clock: FakeClock
) -> None:
    intel_desktop(sysfs)

    batches = run_collector(sysfs, clock, 3)

    sent = [(s.time - T0, s.metric, s.value) for b in batches for s in b.samples]
    assert sorted(sent) == [
        (timedelta(seconds=0), "cpu.temp_c", 48.0),
        (timedelta(seconds=1), "cpu.package.power_w", 10.0),
        (timedelta(seconds=1), "cpu.temp_c", 48.0),
        (timedelta(seconds=2), "cpu.package.power_w", 10.0),
        (timedelta(seconds=2), "cpu.temp_c", 48.0),
    ]


def test_a_source_that_breaks_mid_run_is_logged_once_and_the_others_keep_sending(
    sysfs: FakeSys, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    intel_desktop(sysfs)
    counter = sysfs.root / "class/powercap/intel-rapl:0/energy_uj"

    def unplug_counter_after_first_tick(tick: int) -> None:
        if tick == 0:
            counter.unlink()

    batches = run_collector(sysfs, clock, 4, before_tick=unplug_counter_after_first_tick)

    sent = [s.metric for b in batches for s in b.samples]
    assert sent.count("cpu.temp_c") == 4
    assert "cpu.package.power_w" not in sent
    failures = [r for r in caplog.records if "Source powercap read failed" in r.getMessage()]
    assert len(failures) == 1
    assert failures[0].levelno == logging.WARNING
