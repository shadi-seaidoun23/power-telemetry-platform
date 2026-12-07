"""Scenarios a Simulated node can play, each with the Injected faults it plans.

Every scenario drives one simple desktop model once a second. A scenario is a baseline
`Phase` (how busy the Node is, how well it is cooled, which named workload runs) and,
for the scenarios with an Injected fault, a fault `Phase` played in the windows of a
`FaultSchedule`. Times in a schedule count from the scenario's first Sample.

| scenario           | baseline                 | Injected fault (kind)                         |
|--------------------|--------------------------|-----------------------------------------------|
| `idle`             | ~2 % CPU, ~8 W           | none                                          |
| `steady-load`      | ~55 % CPU (`postgres`)   | none                                          |
| `power-spike`      | ~5 % CPU, ~8 W           | `power-spike`: ~95 % CPU, ~100 W (`blender`)  |
| `thermal-throttle` | ~85 % CPU (`stress-ng`)  | `thermal-throttle`: cooling fails, the        |
|                    |                          | temperature climbs to ~90 °C, clocks drop     |
| `goes-offline`     | ~2 % CPU, ~8 W           | `offline`: Samples are still taken but none   |
|                    |                          | is sent; the spool drains afterwards          |

The named workload is the process behind the load at a moment (`workload_at`). Process
snapshots (`processes_at`, from ticket 07's `ProcessTable`) give it most of the tick's CPU, so
Attribution for a power spike points at `blender`; background desktop processes share the rest.
"""

import random
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar, Literal

from ptp_contracts import Capabilities, MetricCapability, ProcessSnapshot, Sample
from ptp_simulator.processes import ProcessTable

FaultKind = Literal["power-spike", "thermal-throttle", "offline"]

# What a Simulated node reports, as if a Collector had found these Sources on a desktop.
DESKTOP = Capabilities(
    metrics=[
        MetricCapability(name="cpu.package.power_w", unit="W", source="powercap"),
        MetricCapability(name="cpu.util_pct", unit="%", source="psutil"),
        MetricCapability(name="cpu.temp_c", unit="°C", source="hwmon"),
        MetricCapability(name="cpu.freq_mhz", unit="MHz", source="psutil"),
        MetricCapability(name="mem.used_pct", unit="%", source="psutil"),
    ]
)

# Desktop model constants (a typical 8-16 core desktop CPU).
_IDLE_POWER_W = 8.0
_DYNAMIC_POWER_W = 110.0  # extra package power at 100 % CPU and full boost clock
_MIN_FREQ_MHZ = 1400.0
_MAX_FREQ_MHZ = 4500.0
_AMBIENT_C = 32.0
_C_PER_W = 0.4  # steady-state temperature rise per watt with working cooling
_THROTTLE_FROM_C = 85.0  # above this the CPU cuts its clock, more the hotter it gets...
_THROTTLE_FULL_C = 97.0  # ...up to the most it will cut, here
_MAX_THROTTLE = 0.6  # the clock never drops below 40 % of what the load asks for
_WORKLOAD_SHARE = 0.9  # of the busy CPU, what the named workload uses


@dataclass(frozen=True)
class Phase:
    util_pct: float
    """Mean CPU utilisation."""
    mem_pct: float = 22.0
    cooling: float = 1.0
    """1 is working cooling; lower means a failed fan or clogged heatsink."""
    workload: str | None = None
    """The named process behind the load, if any."""
    offline: bool = False
    """True while the Node cannot reach the platform."""


@dataclass(frozen=True)
class FaultSchedule:
    """When a scenario's Injected faults happen, in seconds from its first Sample.

    The first fault starts at `first_at_s` plus a per-Node random shift of up to `jitter_s`
    (so a fleet's faults do not all line up), lasts `duration_s` and repeats every `every_s`.
    The defaults leave the anomaly detector 10 minutes of baseline first.
    """

    first_at_s: float = 600.0
    duration_s: float = 180.0
    every_s: float = 1200.0
    jitter_s: float = 60.0

    def __post_init__(self) -> None:
        if not (self.first_at_s >= 0 and 0 < self.duration_s < self.every_s):
            raise ValueError("need first_at_s >= 0 and 0 < duration_s < every_s")
        if self.jitter_s < 0:
            raise ValueError("jitter_s must not be negative")


@dataclass(frozen=True)
class InjectedFaultWindow:
    """One Injected fault as a scenario played it, in Node (Sample) time: [start, end)."""

    kind: FaultKind
    start: datetime
    end: datetime
    metrics: tuple[str, ...]
    """Metrics whose Samples depart from the baseline, the main one first; none for offline."""
    workload: str | None


class DesktopScenario:
    """A scenario on the desktop model. Subclasses set the class attributes below."""

    name: ClassVar[str]
    baseline: ClassVar[Phase]
    fault: ClassVar[Phase | None] = None
    fault_kind: ClassVar[FaultKind | None] = None
    fault_metrics: ClassVar[tuple[str, ...]] = ()
    capabilities: ClassVar[Capabilities] = DESKTOP

    def __init__(self, seed: int | None = None, schedule: FaultSchedule | None = None) -> None:
        self._rng = random.Random(seed)
        self.schedule = schedule or FaultSchedule()
        self._shift_s = float(random.Random(seed).randint(0, int(self.schedule.jitter_s)))
        self._started_at: datetime | None = None
        self._temp_c: float | None = None
        self._util_pct = 0.0
        self._last_tick: datetime | None = None
        self._processes = ProcessTable(
            None if seed is None else random.Random(seed).getrandbits(32)
        )

    # -- the plan ----------------------------------------------------------------------

    @property
    def started_at(self) -> datetime | None:
        """Time of the first Sample; the schedule counts from it."""
        return self._started_at

    def _offsets(self) -> Iterator[tuple[float, float]]:
        s = self.schedule
        start = s.first_at_s + self._shift_s
        while True:
            yield start, start + s.duration_s
            start += s.every_s

    def _in_fault(self, time: datetime) -> bool:
        if self.fault is None:
            return False
        offset = (time - self._anchor(time)).total_seconds()
        for start, end in self._offsets():
            if offset < start:
                return False
            if offset < end:
                return True
        return False  # pragma: no cover (the generator never ends)

    def phase_at(self, time: datetime) -> Phase:
        if self._in_fault(time):
            assert self.fault is not None
            return self.fault
        return self.baseline

    def workload_at(self, time: datetime) -> str | None:
        """The named process behind the load at `time` (for process snapshots)."""
        return self.phase_at(time).workload

    def offline_at(self, time: datetime) -> bool:
        """True while this Node must not reach the platform."""
        return self.phase_at(time).offline

    def offline_now(self) -> bool:
        """True while the latest tick is in an outage. Sends follow the ticks, not the wall
        clock, so the flush after the last tick is not held back by an outage due later."""
        return self._last_tick is not None and self.offline_at(self._last_tick)

    def injected_faults(self, until: datetime) -> list[InjectedFaultWindow]:
        """The Injected faults that started before `until`, the last one cut at `until`."""
        if self.fault is None or self.fault_kind is None or self._started_at is None:
            return []
        faults = []
        for start_s, end_s in self._offsets():
            start = self._started_at + timedelta(seconds=start_s)
            if start >= until:
                break
            end = min(until, self._started_at + timedelta(seconds=end_s))
            faults.append(
                InjectedFaultWindow(
                    self.fault_kind, start, end, self.fault_metrics, self.fault.workload
                )
            )
        return faults

    # -- the Samples --------------------------------------------------------------------

    def _anchor(self, time: datetime) -> datetime:
        if self._started_at is None:
            self._started_at = time
        return self._started_at

    def samples_at(self, time: datetime) -> list[Sample]:
        """One Sample per metric, taken at `time` (call once a second, in time order)."""
        phase = self.phase_at(time)
        self._last_tick = time
        rng = self._rng
        if phase.util_pct < 10:
            util = rng.gammavariate(2.0, phase.util_pct / 2.0)
        else:
            util = rng.gauss(phase.util_pct, 1.0 + 0.04 * phase.util_pct)
        util = _clamp(util, 0.0, 100.0)
        self._util_pct = round(util, 2)

        # The clock follows the load, minus whatever thermal throttling takes away.
        temp_c = self._temp_c if self._temp_c is not None else _AMBIENT_C
        over = (temp_c - _THROTTLE_FROM_C) / (_THROTTLE_FULL_C - _THROTTLE_FROM_C)
        throttle = _MAX_THROTTLE * _clamp(over, 0.0, 1.0)
        wanted_mhz = _MIN_FREQ_MHZ + (_MAX_FREQ_MHZ - _MIN_FREQ_MHZ) * min(1.0, util / 60.0)
        freq = _clamp(wanted_mhz * (1.0 - throttle) + rng.gauss(0.0, 40.0), 800.0, _MAX_FREQ_MHZ)

        power = _IDLE_POWER_W + _DYNAMIC_POWER_W * (util / 100.0) * (freq / _MAX_FREQ_MHZ) ** 2
        power = _clamp(power + rng.gauss(0.0, 0.6 + 0.02 * power), 3.0, 200.0)

        # Temperature drifts towards a level set by power and cooling, with measurement noise.
        target_c = _AMBIENT_C + _C_PER_W * power / phase.cooling
        if self._temp_c is None:
            self._temp_c = _AMBIENT_C + _C_PER_W * power
        self._temp_c += 0.03 * (target_c - self._temp_c) + rng.gauss(0.0, 0.2)
        self._temp_c = _clamp(self._temp_c, 25.0, 105.0)

        mem = _clamp(phase.mem_pct + rng.gauss(0.0, 0.3), 1.0, 99.0)
        return [
            Sample(time=time, metric="cpu.package.power_w", value=round(power, 3)),
            Sample(time=time, metric="cpu.util_pct", value=self._util_pct),
            Sample(time=time, metric="cpu.temp_c", value=round(self._temp_c, 1)),
            Sample(time=time, metric="cpu.freq_mhz", value=round(freq)),
            Sample(time=time, metric="mem.used_pct", value=round(mem, 2)),
        ]

    def processes_at(self, time: datetime) -> list[ProcessSnapshot]:
        """The top 5 processes at `time` (call right after `samples_at`): the named workload,
        if any, takes most of the tick's CPU; background desktop processes share the rest."""
        workload = self.workload_at(time)
        cores = self._processes.cores
        workloads = {} if workload is None else {workload: _WORKLOAD_SHARE * self._util_pct * cores}
        return self._processes.snapshot(time, busy_pct=self._util_pct, workloads=workloads)


class IdleScenario(DesktopScenario):
    """A desktop doing nothing much: low, noisy power and load, a steady temperature."""

    name = "idle"
    baseline = Phase(util_pct=2.0)


class SteadyLoadScenario(DesktopScenario):
    """A desktop doing a database's job under a constant moderate load. No Injected faults."""

    name = "steady-load"
    baseline = Phase(util_pct=55.0, mem_pct=48.0, workload="postgres")


class PowerSpikeScenario(DesktopScenario):
    """A quiet desktop that now and then renders with every core: power jumps ~10x."""

    name = "power-spike"
    baseline = Phase(util_pct=5.0)
    fault = Phase(util_pct=95.0, mem_pct=38.0, workload="blender")
    fault_kind = "power-spike"
    fault_metrics = ("cpu.package.power_w", "cpu.util_pct", "cpu.freq_mhz", "cpu.temp_c")


class ThermalThrottleScenario(DesktopScenario):
    """A Node under sustained heavy load whose cooling fails for a while: the
    temperature climbs to the throttle point and the CPU lowers its clock (and power)."""

    name = "thermal-throttle"
    baseline = Phase(util_pct=85.0, mem_pct=35.0, workload="stress-ng")
    fault = Phase(util_pct=85.0, mem_pct=35.0, cooling=0.45, workload="stress-ng")
    fault_kind = "thermal-throttle"
    fault_metrics = ("cpu.temp_c", "cpu.freq_mhz", "cpu.package.power_w")


class GoesOfflineScenario(DesktopScenario):
    """An idle desktop that loses its network for a while, then catches up from its spool."""

    name = "goes-offline"
    baseline = Phase(util_pct=2.0)
    fault = Phase(util_pct=2.0, offline=True)
    fault_kind = "offline"


SCENARIOS: dict[str, type[DesktopScenario]] = {
    s.name: s
    for s in (
        IdleScenario,
        SteadyLoadScenario,
        PowerSpikeScenario,
        ThermalThrottleScenario,
        GoesOfflineScenario,
    )
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
