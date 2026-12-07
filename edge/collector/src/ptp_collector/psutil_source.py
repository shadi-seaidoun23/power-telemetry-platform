"""psutil Source: CPU and memory use, CPU clock, and the top processes by CPU.

Works on Linux and macOS (the only Source on a Mac). psutil measures CPU use between two
calls, so `probe` takes the first measurement and each `read` reports the interval since the
previous one. Processes this user may not inspect (other users' on macOS) are left out.
"""

from datetime import datetime

import psutil

from ptp_collector.source import Probe, SourceRead
from ptp_contracts import MetricCapability, ProcessSnapshot, Sample

TOP_PROCESSES = 5


class PsutilSource:
    name = "psutil"

    def __init__(self, *, top: int = TOP_PROCESSES) -> None:
        self._top = top
        self._has_freq = False

    def probe(self) -> Probe:
        psutil.cpu_percent(None)
        self._busiest()
        self._has_freq = _cpu_freq_mhz() is not None
        metrics = [
            MetricCapability(name="cpu.util_pct", unit="%", source=self.name),
            MetricCapability(name="mem.used_pct", unit="%", source=self.name),
        ]
        if self._has_freq:
            metrics.append(MetricCapability(name="cpu.freq_mhz", unit="MHz", source=self.name))
        return Probe.found(self.name, metrics)

    def read(self, time: datetime) -> SourceRead:
        samples = [
            Sample(time=time, metric="cpu.util_pct", value=psutil.cpu_percent(None)),
            Sample(time=time, metric="mem.used_pct", value=psutil.virtual_memory().percent),
        ]
        freq = _cpu_freq_mhz() if self._has_freq else None
        if freq is not None:
            samples.append(Sample(time=time, metric="cpu.freq_mhz", value=freq))
        processes = [
            ProcessSnapshot(time=time, rank=rank, pid=pid, name=name, cpu_pct=cpu)
            for rank, (cpu, pid, name) in enumerate(self._busiest(), start=1)
        ]
        return SourceRead(samples, processes)

    def _busiest(self) -> list[tuple[float, int, str]]:
        """The top processes by CPU use since the last call (psutil keeps each process's
        previous CPU times between `process_iter` calls); processes using none are left out."""
        seen = []
        for proc in psutil.process_iter(["name"]):
            try:
                cpu = proc.cpu_percent(None)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            if cpu > 0:
                seen.append((cpu, proc.pid, _process_name(proc)))
        seen.sort(key=lambda p: (-p[0], p[1]))
        return seen[: self._top]


def _process_name(proc: psutil.Process) -> str:
    name = str(proc.info.get("name") or "").replace("\x00", "")[:256]
    return name or f"pid-{proc.pid}"


def _cpu_freq_mhz() -> float | None:
    """The current CPU clock, or None where psutil cannot tell (some builds, such as on
    CI macOS runners, have no `cpu_freq` at all)."""
    cpu_freq = getattr(psutil, "cpu_freq", None)
    if cpu_freq is None:
        return None
    try:
        freq = cpu_freq()
    except (OSError, NotImplementedError, RuntimeError):
        return None
    if freq is None or freq.current <= 0:
        return None
    return float(freq.current)
