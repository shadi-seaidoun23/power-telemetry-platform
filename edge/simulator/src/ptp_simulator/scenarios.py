"""Scenarios a Simulated node can play. Only `idle` exists so far; ticket 08 adds the rest."""

import random
from datetime import datetime

from ptp_contracts import Capabilities, MetricCapability, Sample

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

    def samples_at(self, time: datetime) -> list[Sample]:
        """One Sample per metric, taken at `time`."""
        rng = self._rng
        util_pct = _clamp(rng.gammavariate(2.0, 1.0), 0.0, 10.0)
        power_w = _clamp(8.0 + 0.3 * util_pct + rng.gauss(0.0, 0.6), 3.0, 20.0)
        # Temperature drifts slowly towards a level set by power, with sensor noise.
        self._temp_c += 0.05 * ((32.0 + power_w) - self._temp_c) + rng.gauss(0.0, 0.2)
        self._temp_c = _clamp(self._temp_c, 30.0, 55.0)
        mem_pct = _clamp(22.0 + rng.gauss(0.0, 0.3), 10.0, 40.0)
        return [
            Sample(time=time, metric="cpu.package.power_w", value=round(power_w, 3)),
            Sample(time=time, metric="cpu.util_pct", value=round(util_pct, 2)),
            Sample(time=time, metric="cpu.temp_c", value=round(self._temp_c, 1)),
            Sample(time=time, metric="mem.used_pct", value=round(mem_pct, 2)),
        ]


SCENARIOS = {IdleScenario.name: IdleScenario}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
