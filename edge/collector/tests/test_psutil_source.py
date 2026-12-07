"""psutil Source, read from the real machine (psutil works on macOS, Linux and CI alike)."""

import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import psutil
import pytest

from ptp_collector.psutil_source import PsutilSource

T0 = datetime(2026, 12, 7, 9, tzinfo=UTC)


@pytest.fixture
def busy_process() -> Iterator[int]:
    """A child process that keeps one core busy until the test ends."""
    child = subprocess.Popen([sys.executable, "-c", "while True: pass"])
    try:
        yield child.pid
    finally:
        child.kill()
        child.wait()


def test_cpu_and_memory_use_are_reported_in_percent() -> None:
    source = PsutilSource()

    probe = source.probe()
    result = source.read(T0)

    declared = {m.name: (m.unit, m.source) for m in probe.metrics}
    assert declared["cpu.util_pct"] == ("%", "psutil")
    assert declared["mem.used_pct"] == ("%", "psutil")
    assert declared.get("cpu.freq_mhz", ("MHz", "psutil")) == ("MHz", "psutil")
    values = {s.metric: s.value for s in result.samples}
    assert set(values) == set(declared)
    assert 0 <= values["cpu.util_pct"] <= 100
    assert 0 < values["mem.used_pct"] < 100
    assert all(s.time == T0 for s in result.samples)


def test_the_top_five_processes_by_cpu_come_with_each_read(busy_process: int) -> None:
    source = PsutilSource()
    source.probe()
    time.sleep(1.0)

    processes = source.read(T0).processes

    assert 1 <= len(processes) <= 5
    assert [p.rank for p in processes] == list(range(1, len(processes) + 1))
    assert [p.cpu_pct for p in processes] == sorted((p.cpu_pct for p in processes), reverse=True)
    busy = next(p for p in processes if p.pid == busy_process)
    assert busy.cpu_pct > 50
    assert all(p.time == T0 and p.gpu_pct is None for p in processes)


def test_a_psutil_without_cpu_freq_still_reports_cpu_and_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Some psutil builds (seen on CI macOS runners) have no `cpu_freq` at all; the Source
    then leaves the CPU clock out, as when `cpu_freq` returns None."""
    monkeypatch.delattr(psutil, "cpu_freq", raising=False)
    source = PsutilSource()

    probe = source.probe()
    result = source.read(T0)

    assert {m.name for m in probe.metrics} == {"cpu.util_pct", "mem.used_pct"}
    assert {s.metric for s in result.samples} == {"cpu.util_pct", "mem.used_pct"}
