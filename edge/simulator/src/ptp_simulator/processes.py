"""Process snapshots for Simulated nodes: a Node's top processes at each tick.

A scenario keeps one `ProcessTable` and calls `snapshot` each tick with how busy the machine
is and which named workloads run then (e.g. `{"stress-ng": 760.0}` during a power spike).
The rest of the CPU goes to background desktop processes. Ticket 08's scenarios choose the
workloads; `IdleScenario` uses none.
"""

import random
from collections.abc import Mapping
from datetime import datetime

from ptp_contracts import ProcessSnapshot

# Background processes of a Linux desktop and their typical relative CPU use.
DESKTOP_BACKGROUND: dict[str, float] = {
    "gnome-shell": 4.0,
    "Xorg": 3.0,
    "firefox": 6.0,
    "code": 3.0,
    "pipewire": 1.5,
    "systemd-journald": 0.5,
    "NetworkManager": 0.4,
    "tracker-miner-fs": 0.8,
}

# Share of the background CPU that the background processes above account for; the rest
# belongs to the long tail of processes outside any top N.
_BACKGROUND_COVERAGE = 0.9


class ProcessTable:
    """The processes of one Simulated node, each keeping its PID from tick to tick."""

    def __init__(
        self,
        seed: int | None = None,
        *,
        cores: int = 8,
        background: Mapping[str, float] = DESKTOP_BACKGROUND,
        top_n: int = 5,
    ) -> None:
        self._rng = random.Random(seed)
        self.cores = cores
        self._background = dict(background)
        self._top_n = top_n
        self._pids: dict[str, int] = {}

    def snapshot(
        self,
        time: datetime,
        *,
        busy_pct: float,
        workloads: Mapping[str, float] | None = None,
        gpu: Mapping[str, float] | None = None,
    ) -> list[ProcessSnapshot]:
        """The top processes at `time`, busiest first.

        `busy_pct` is the whole machine's CPU use (as `cpu.util_pct`, 0-100). `workloads`
        maps a process name to its CPU use in percent of one core (up to `cores` x 100).
        `gpu` maps names to GPU use in percent; given at all, the other processes report 0.
        """
        rng = self._rng
        capacity = self.cores * 100.0
        cpu: dict[str, float] = {}
        for name, pct in (workloads or {}).items():
            cpu[name] = min(capacity, max(0.0, pct * (1 + rng.gauss(0.0, 0.01))))
        rest = max(0.0, busy_pct * self.cores - sum(cpu.values())) * _BACKGROUND_COVERAGE
        weights = {n: w * rng.gammavariate(4.0, 0.25) for n, w in self._background.items()}
        total_weight = sum(weights.values())
        for name, weight in weights.items():
            if name not in cpu:
                cpu[name] = rest * weight / total_weight
        # Rounded down, so the top N never adds up to more than the machine used.
        rounded = {name: int(pct * 10) / 10 for name, pct in cpu.items()}
        top = sorted(rounded, key=lambda n: (-rounded[n], n))[: self._top_n]
        return [
            ProcessSnapshot(
                time=time,
                rank=rank,
                pid=self._pid(name),
                name=name,
                cpu_pct=rounded[name],
                gpu_pct=None if gpu is None else gpu.get(name, 0.0),
            )
            for rank, name in enumerate(top, start=1)
        ]

    def _pid(self, name: str) -> int:
        if name not in self._pids:
            taken = set(self._pids.values())
            pid = self._rng.randint(300, 60_000)
            while pid in taken:
                pid += 1
            self._pids[name] = pid
        return self._pids[name]
