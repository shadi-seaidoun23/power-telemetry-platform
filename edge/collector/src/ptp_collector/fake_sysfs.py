"""Fake `/sys` trees and a hand-driven clock, for tests of the Sources (and their callers).

Every Source reads under a root folder, so a test builds just the files it needs there.
"""

from pathlib import Path


class FakeClock:
    """Monotonic seconds that only move when a test says so."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeSys:
    """A `/sys` look-alike under a temporary folder, with only the files a test asks for."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def write(self, relative: str, value: object) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{value}\n")
        return path

    def rapl_zone(
        self, zone: str, name: str, *, energy_uj: int = 0, max_energy_range_uj: int = 262143328850
    ) -> Path:
        """A powercap zone such as `intel-rapl:0` named `package-0`."""
        base = f"class/powercap/{zone}"
        self.write(f"{base}/name", name)
        self.write(f"{base}/max_energy_range_uj", max_energy_range_uj)
        return self.write(f"{base}/energy_uj", energy_uj)

    def hwmon(
        self,
        index: int,
        name: str,
        files: dict[str, object],
        device: dict[str, object] | None = None,
    ) -> Path:
        """`class/hwmon/hwmon<index>` with its `name`, `files`, and `device/` files."""
        base = f"class/hwmon/hwmon{index}"
        self.write(f"{base}/name", name)
        for file, value in files.items():
            self.write(f"{base}/{file}", value)
        for file, value in (device or {}).items():
            self.write(f"{base}/device/{file}", value)
        return self.root / base
