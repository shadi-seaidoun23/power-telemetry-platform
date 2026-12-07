"""Scenarios a Simulated node can play. Only `idle` exists so far; ticket 08 adds the rest."""

import random
from datetime import datetime

from ptp_contracts import Capabilities, MetricCapability, ProcessSnapshot, Sample
from ptp_simulator.processes import ProcessTable

# What a Simulated node reports, as if a Collector had found these Sources on a desktop.
DESKTOP = Capabilities(
    metrics=[
        MetricCapability(name="cpu.package.power_w", unit="W", source="powercap"),
        MetricCapability(name="cpu.util_pct", unit="%", source="psutil"),
        MetricCapability(name="cpu.temp_c", unit="°C", source="hwmon"),
        MetricCapability(name="mem.used_pct", unit="%", source="psutil"),
    ]
)


class IdleScenario:
    """A desktop doing nothing much: low, noisy power and load, a steady temperature."""

    name = "idle"
    capabilities = DESKTOP

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        self._temp_c = 40.0
        self._util_pct = 0.0
        self._processes = ProcessTable(None if seed is None else seed + 1)

    def samples_at(self, time: datetime) -> list[Sample]:
        """One Sample per metric, taken at `time`."""
        rng = self._rng
        util_pct = _clamp(rng.gammavariate(2.0, 1.0), 0.0, 10.0)
        self._util_pct = round(util_pct, 2)
        power_w = _clamp(8.0 + 0.3 * util_pct + rng.gauss(0.0, 0.6), 3.0, 20.0)
        # Temperature drifts slowly towards a level set by power, with sensor noise.
        self._temp_c += 0.05 * ((32.0 + power_w) - self._temp_c) + rng.gauss(0.0, 0.2)
        self._temp_c = _clamp(self._temp_c, 30.0, 55.0)
        mem_pct = _clamp(22.0 + rng.gauss(0.0, 0.3), 10.0, 40.0)
        return [
            Sample(time=time, metric="cpu.package.power_w", value=round(power_w, 3)),
            Sample(time=time, metric="cpu.util_pct", value=self._util_pct),
            Sample(time=time, metric="cpu.temp_c", value=round(self._temp_c, 1)),
            Sample(time=time, metric="mem.used_pct", value=round(mem_pct, 2)),
        ]

    def processes_at(self, time: datetime) -> list[ProcessSnapshot]:
        """The top 5 processes at `time`: background desktop processes sharing the CPU use
        of the latest `samples_at`."""
        return self._processes.snapshot(time, busy_pct=self._util_pct)


SCENARIOS = {IdleScenario.name: IdleScenario}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
