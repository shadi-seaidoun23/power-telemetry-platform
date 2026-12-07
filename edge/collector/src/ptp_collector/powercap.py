"""CPU energy counter Source: package power from the powercap `energy_uj` counters.

Zones live at `<root>/class/powercap/intel-rapl:N` (also on AMD Zen, kernel 5.11+); a zone
whose `name` is `package-N` counts one CPU package's energy in microjoules. RAPL gives no
instantaneous power, so power is the energy used between two reads divided by the time
between them; `cpu.package.power_w` is the sum over all packages.
"""

import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from ptp_collector.source import Probe, SourceRead
from ptp_contracts import MetricCapability, Sample

METRIC = "cpu.package.power_w"


class PowercapSource:
    name = "powercap"

    def __init__(self, root: Path = Path("/sys"), *, clock: Callable[[], float] = time.monotonic):
        self._root = root
        self._clock = clock
        self._counters: list[tuple[Path, int]] = []
        self._last: tuple[float, list[int]] | None = None

    def probe(self) -> Probe:
        """Available when every package counter can be read; reading `energy_uj` needs root
        unless a udev rule grants a group read access (see the README)."""
        powercap = self._root / "class" / "powercap"
        zones = [
            zone
            for zone in sorted(powercap.glob("intel-rapl:*"))
            if (zone / "name").read_text().strip().startswith("package-")
        ]
        if not zones:
            return Probe.missing(self.name, f"no CPU package energy counter under {powercap}")
        counters = []
        for zone in zones:
            counter = zone / "energy_uj"
            try:
                int(counter.read_text())
                max_range = int((zone / "max_energy_range_uj").read_text())
            except PermissionError:
                return Probe.missing(
                    self.name,
                    f"permission denied reading {counter}: root-only since CVE-2020-8694; "
                    "grant a group read access with the udev rule in edge/collector/README.md",
                )
            except (OSError, ValueError) as exc:
                return Probe.missing(self.name, f"cannot read {zone}: {exc}")
            counters.append((counter, max_range))
        self._counters = counters
        return Probe.found(self.name, [MetricCapability(name=METRIC, unit="W", source=self.name)])

    def read(self, time: datetime) -> SourceRead:
        now = self._clock()
        energies = [int(c.read_text()) for c, _ in self._counters]
        last, self._last = self._last, (now, energies)
        if last is None:
            return SourceRead()
        elapsed = now - last[0]
        used = [
            _used(before, after, max_range)
            for (_, max_range), before, after in zip(self._counters, last[1], energies, strict=True)
        ]
        if elapsed <= 0 or any(u is None for u in used):
            return SourceRead()
        used_uj = sum(u for u in used if u is not None)
        return SourceRead([Sample(time=time, metric=METRIC, value=used_uj / 1e6 / elapsed)])


def _used(before: int, after: int, max_range: int) -> int | None:
    """Energy used between two counter values; the counter restarts from 0 past `max_range`.

    None when the values cannot come from one counter of that range (a value past the range,
    e.g. after a reset or a driver change), since no amount of use explains them.
    """
    if after >= before:
        return after - before
    used = after + max_range - before
    return used if used >= 0 else None
