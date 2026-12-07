"""NVML Source: NVIDIA GPUs through NVIDIA's own Python binding, `nvidia-ml-py`.

The binding (imported as `pynvml`) loads the driver's `libnvidia-ml` when NVML starts, so the
Source is available only when both the package and an NVIDIA driver with at least one GPU are
present. NVML is a library, not files, so it does not use the sysfs root folder.
"""

import importlib
from collections.abc import Callable
from datetime import datetime
from typing import Any

from ptp_collector.source import Probe, SourceRead
from ptp_contracts import MetricCapability, Sample

# (metric suffix, unit, query of one GPU handle, giving the value in that unit)
_Query = Callable[[Any, Any], float]
_METRICS: tuple[tuple[str, str, _Query], ...] = (
    ("power_w", "W", lambda nvml, gpu: nvml.nvmlDeviceGetPowerUsage(gpu) / 1000),
    (
        "temp_c",
        "°C",
        lambda nvml, gpu: nvml.nvmlDeviceGetTemperature(gpu, nvml.NVML_TEMPERATURE_GPU),
    ),
    (
        "freq_mhz",
        "MHz",
        lambda nvml, gpu: nvml.nvmlDeviceGetClockInfo(gpu, nvml.NVML_CLOCK_GRAPHICS),
    ),
    ("util_pct", "%", lambda nvml, gpu: nvml.nvmlDeviceGetUtilizationRates(gpu).gpu),
)


def _import_pynvml() -> Any:
    return importlib.import_module("pynvml")


class NvmlSource:
    name = "nvml"

    def __init__(self, *, load: Callable[[], Any] = _import_pynvml) -> None:
        self._load = load
        self._nvml: Any = None
        self._queries: list[tuple[str, Any, _Query]] = []

    def probe(self) -> Probe:
        try:
            nvml = self._load()
        except ImportError:
            return Probe.missing(self.name, "nvidia-ml-py is not installed")
        try:
            nvml.nvmlInit()
            count = nvml.nvmlDeviceGetCount()
        except nvml.NVMLError as exc:
            return Probe.missing(self.name, f"NVML did not start: {exc}")
        if count == 0:
            return Probe.missing(self.name, "NVML found no NVIDIA GPU")
        self._nvml = nvml
        self._queries = []
        units = {}
        for index in range(count):
            gpu = nvml.nvmlDeviceGetHandleByIndex(index)
            for suffix, unit, query in _METRICS:
                try:
                    query(nvml, gpu)
                except nvml.NVMLError:
                    continue  # not supported on this GPU (or under MIG)
                metric = f"gpu.{index}.{suffix}"
                units[metric] = unit
                self._queries.append((metric, gpu, query))
        if not self._queries:
            return Probe.missing(self.name, "NVML found GPUs but none answered a query")
        return Probe.found(
            self.name,
            [MetricCapability(name=m, unit=u, source=self.name) for m, u in units.items()],
        )

    def read(self, time: datetime) -> SourceRead:
        samples = []
        for metric, gpu, query in self._queries:
            try:
                value = float(query(self._nvml, gpu))
            except self._nvml.NVMLError:
                continue
            samples.append(Sample(time=time, metric=metric, value=value))
        return SourceRead(samples)
