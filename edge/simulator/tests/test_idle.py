"""Seam 4: what a Simulated node playing `idle` generates and hands to the sender."""

from datetime import UTC, datetime, timedelta

from ptp_contracts import Sample, SampleBatch
from ptp_sender import BatchingSender
from ptp_simulator import IdleScenario, run

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)

# Plausible ranges for an idle desktop, from public hardware figures (not from the code).
IDLE_RANGES = {
    "cpu.package.power_w": (3.0, 20.0),
    "cpu.util_pct": (0.0, 10.0),
    "cpu.temp_c": (30.0, 55.0),
    "cpu.freq_mhz": (800.0, 2500.0),
    "mem.used_pct": (10.0, 40.0),
}


def test_idle_reports_each_metric_once_per_tick_within_idle_ranges() -> None:
    scenario = IdleScenario(seed=1)

    for i in range(600):
        t = T0 + timedelta(seconds=i)
        samples = scenario.samples_at(t)
        assert sorted(s.metric for s in samples) == sorted(IDLE_RANGES)
        for s in samples:
            low, high = IDLE_RANGES[s.metric]
            assert low <= s.value <= high, s
            assert s.time == t


def test_idle_values_are_noisy_but_repeatable_for_a_seed() -> None:
    def power_series(seed: int) -> list[float]:
        scenario = IdleScenario(seed=seed)
        return [
            next(s.value for s in scenario.samples_at(T0) if s.metric == "cpu.package.power_w")
            for _ in range(20)
        ]

    assert power_series(7) == power_series(7)
    assert power_series(7) != power_series(8)
    assert len(set(power_series(7))) > 1


class FakeTime:
    """Wall clock, monotonic clock and sleep that advance together without waiting."""

    def __init__(self) -> None:
        self.elapsed = 0.0

    def wall(self) -> datetime:
        return T0 + timedelta(seconds=self.elapsed)

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds


def test_a_15_second_idle_run_sends_a_batch_every_5_seconds_stamped_with_node_time() -> None:
    time = FakeTime()
    sent: list[SampleBatch] = []
    sender = BatchingSender(sent.append, clock=time.monotonic)

    run(IdleScenario(seed=1), sender, duration_s=15, wall=time.wall, sleep=time.sleep)

    assert [len(b.samples) for b in sent] == [25, 25, 25]
    power: list[Sample] = [s for b in sent for s in b.samples if s.metric == "cpu.package.power_w"]
    assert [s.time for s in power] == [T0 + timedelta(seconds=i) for i in range(15)]
