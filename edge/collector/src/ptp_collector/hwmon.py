"""hwmon Sources: CPU temperature (coretemp, k10temp) and AMD GPUs (amdgpu).

Each `<root>/class/hwmon/hwmonN` folder names its driver in `name`. Units follow the hwmon
sysfs ABI: temperatures in millidegrees Celsius, power in microwatts, clocks in hertz.
"""

from datetime import datetime
from pathlib import Path

from ptp_collector.source import Probe, SourceRead
from ptp_contracts import MetricCapability, Sample


def _hwmons(root: Path, driver: str) -> list[Path]:
    """The hwmon folders of one driver, in a stable order."""
    found = []
    for hwmon in (root / "class" / "hwmon").glob("hwmon*"):
        try:
            if (hwmon / "name").read_text().strip() == driver:
                found.append(hwmon)
        except OSError:
            continue
    return sorted(found, key=lambda p: int(p.name.removeprefix("hwmon") or 0))


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text())
    except (OSError, ValueError):
        return None


def _temps(hwmon: Path) -> dict[Path, str]:
    """Each `tempN_input` of a hwmon folder with its label (empty when it has none)."""
    temps = {}
    for temp in sorted(hwmon.glob("temp*_input")):
        try:
            label = (hwmon / temp.name.replace("_input", "_label")).read_text().strip()
        except OSError:
            label = ""
        temps[temp] = label
    return temps


class CpuTempSource:
    """`cpu.temp_c`: the hottest CPU package. Intel (coretemp): each `Package id N`. AMD
    (k10temp): `Tdie` where the part has it, else `Tctl`, which may be offset from the real
    die temperature (kernel k10temp doc)."""

    name = "hwmon"

    def __init__(self, root: Path = Path("/sys")) -> None:
        self._root = root
        self._inputs: list[Path] = []

    def probe(self) -> Probe:
        self._inputs = []
        for hwmon in _hwmons(self._root, "coretemp"):
            self._inputs += [
                temp for temp, label in _temps(hwmon).items() if label.startswith("Package id")
            ]
        for hwmon in _hwmons(self._root, "k10temp"):
            by_label = {label: temp for temp, label in _temps(hwmon).items()}
            chosen = by_label.get("Tdie") or by_label.get("Tctl")
            if chosen is not None:
                self._inputs.append(chosen)
        if not self._inputs:
            return Probe.missing(
                self.name,
                f"no coretemp or k10temp hwmon entry under {self._root / 'class' / 'hwmon'}",
            )
        return Probe.found(
            self.name, [MetricCapability(name="cpu.temp_c", unit="°C", source=self.name)]
        )

    def read(self, time: datetime) -> SourceRead:
        temps = [t for t in (_read_int(p) for p in self._inputs) if t is not None]
        if not temps:
            return SourceRead()
        return SourceRead([Sample(time=time, metric="cpu.temp_c", value=max(temps) / 1000)])


# (metric suffix, unit, file relative to the hwmon folder, divisor to the unit)
_AMDGPU_METRICS = (
    ("power_w", "W", ("power1_average", "power1_input"), 1e6),
    ("freq_mhz", "MHz", ("freq1_input",), 1e6),
    ("temp_c", "°C", ("temp1_input",), 1e3),
    ("util_pct", "%", ("device/gpu_busy_percent",), 1),
)


class AmdGpuSource:
    """`gpu.N.power_w`, `gpu.N.freq_mhz` (gfx clock), `gpu.N.temp_c` (edge) and
    `gpu.N.util_pct` for each amdgpu GPU, numbered from 0 in hwmon order.

    Which power file an ASIC has (`power1_average`, `power1_input` or both) varies, so both
    are probed; the average is used when there are both. On an APU the power includes the CPU.
    """

    name = "amdgpu"

    def __init__(self, root: Path = Path("/sys")) -> None:
        self._root = root
        self._files: list[tuple[str, Path, float]] = []

    def probe(self) -> Probe:
        self._files = []
        gpus = _hwmons(self._root, "amdgpu")
        if not gpus:
            return Probe.missing(self.name, f"no amdgpu GPU under {self._root / 'class' / 'hwmon'}")
        for gpu, hwmon in enumerate(gpus):
            for suffix, _unit, candidates, divisor in _AMDGPU_METRICS:
                for candidate in candidates:
                    if _read_int(hwmon / candidate) is not None:
                        self._files.append((f"gpu.{gpu}.{suffix}", hwmon / candidate, divisor))
                        break
        if not self._files:
            return Probe.missing(self.name, "amdgpu GPU found, but none of its files is readable")
        units = {suffix: unit for suffix, unit, _, _ in _AMDGPU_METRICS}
        return Probe.found(
            self.name,
            [
                MetricCapability(name=metric, unit=units[metric.split(".")[-1]], source=self.name)
                for metric, _, _ in self._files
            ],
        )

    def read(self, time: datetime) -> SourceRead:
        samples = []
        for metric, path, divisor in self._files:
            raw = _read_int(path)
            if raw is not None:
                samples.append(Sample(time=time, metric=metric, value=raw / divisor))
        return SourceRead(samples)
