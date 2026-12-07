"""NVML Source: NVIDIA's library (`nvidia-ml-py`) is the system boundary, so a fake stands in.

The fake has the `pynvml` names the Source uses, with NVML's units: power in milliwatts,
temperature in degrees Celsius, clocks in MHz, utilization in percent.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from ptp_collector.nvml import NvmlSource

T0 = datetime(2026, 12, 7, 9, tzinfo=UTC)


class NVMLError(Exception):
    pass


@dataclass
class FakeGpu:
    power_mw: int | None = 87_500
    temp_c: int = 66
    clock_mhz: int = 1_800
    util_pct: int = 92


class FakeNvml:
    NVMLError = NVMLError
    NVML_TEMPERATURE_GPU = 0
    NVML_CLOCK_GRAPHICS = 0

    def __init__(self, gpus: list[FakeGpu], init_error: str | None = None) -> None:
        self.gpus = gpus
        self.init_error = init_error

    def nvmlInit(self) -> None:
        if self.init_error:
            raise NVMLError(self.init_error)

    def nvmlDeviceGetCount(self) -> int:
        return len(self.gpus)

    def nvmlDeviceGetHandleByIndex(self, index: int) -> FakeGpu:
        return self.gpus[index]

    def nvmlDeviceGetPowerUsage(self, gpu: FakeGpu) -> int:
        if gpu.power_mw is None:
            raise NVMLError("Not Supported")
        return gpu.power_mw

    def nvmlDeviceGetTemperature(self, gpu: FakeGpu, sensor: int) -> int:
        assert sensor == self.NVML_TEMPERATURE_GPU
        return gpu.temp_c

    def nvmlDeviceGetClockInfo(self, gpu: FakeGpu, clock: int) -> int:
        assert clock == self.NVML_CLOCK_GRAPHICS
        return gpu.clock_mhz

    def nvmlDeviceGetUtilizationRates(self, gpu: FakeGpu) -> SimpleNamespace:
        return SimpleNamespace(gpu=gpu.util_pct, memory=10)


def not_installed() -> FakeNvml:
    raise ImportError("No module named 'pynvml'")


@pytest.mark.parametrize(
    ("load", "reason"),
    [
        (not_installed, "nvidia-ml-py is not installed"),
        (
            lambda: FakeNvml([], init_error="NVML Shared Library Not Found"),
            "NVML did not start: NVML Shared Library Not Found",
        ),
        (lambda: FakeNvml([]), "NVML found no NVIDIA GPU"),
    ],
    ids=["no library", "no driver", "no GPU"],
)
def test_nvml_is_unavailable_without_the_library_or_a_gpu(load: object, reason: str) -> None:
    probe = NvmlSource(load=load).probe()  # type: ignore[arg-type]

    assert not probe.available
    assert probe.reason == reason


def test_each_nvidia_gpu_reports_power_temperature_clock_and_load() -> None:
    source = NvmlSource(load=lambda: FakeNvml([FakeGpu(), FakeGpu(power_mw=301_250, util_pct=4)]))

    probe = source.probe()
    samples = {s.metric: s.value for s in source.read(T0).samples}

    assert probe.available
    assert {(m.name, m.unit, m.source) for m in probe.metrics} == {
        (f"gpu.{i}.{metric}", unit, "nvml")
        for i in (0, 1)
        for metric, unit in (
            ("power_w", "W"),
            ("temp_c", "°C"),
            ("freq_mhz", "MHz"),
            ("util_pct", "%"),
        )
    }
    assert samples == {
        "gpu.0.power_w": 87.5,
        "gpu.0.temp_c": 66.0,
        "gpu.0.freq_mhz": 1800.0,
        "gpu.0.util_pct": 92.0,
        "gpu.1.power_w": 301.25,
        "gpu.1.temp_c": 66.0,
        "gpu.1.freq_mhz": 1800.0,
        "gpu.1.util_pct": 4.0,
    }


def test_a_query_the_gpu_does_not_support_is_left_out() -> None:
    source = NvmlSource(load=lambda: FakeNvml([FakeGpu(power_mw=None)]))

    probe = source.probe()

    assert "gpu.0.power_w" not in {m.name for m in probe.metrics}
    assert "gpu.0.power_w" not in {s.metric for s in source.read(T0).samples}
    assert "gpu.0.temp_c" in {s.metric for s in source.read(T0).samples}
