"""Seam 4: what each scenario generates, checked against the Injected faults it reports.

Expected levels come from public hardware figures for a desktop CPU (idle package power
under ~20 W, a full-load package at 80-130 W, throttling near 90-100 °C, clocks of roughly
1-5 GHz), not from the code's own formulas.
"""

from datetime import UTC, datetime, timedelta

import pytest

from ptp_contracts import Sample
from ptp_simulator import SCENARIOS, DesktopScenario, FaultSchedule, InjectedFaultWindow

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)
SCHEDULE = FaultSchedule(first_at_s=300, duration_s=120, every_s=600, jitter_s=30)


def play(name: str, seconds: int, seed: int = 1) -> tuple[list[list[Sample]], DesktopScenario]:
    scenario = SCENARIOS[name](seed=seed, schedule=SCHEDULE)
    ticks = [scenario.samples_at(T0 + timedelta(seconds=i)) for i in range(seconds)]
    return ticks, scenario


def series(ticks: list[list[Sample]], metric: str) -> list[Sample]:
    return [s for tick in ticks for s in tick if s.metric == metric]


def inside(t: datetime, faults: list[InjectedFaultWindow], margin_s: float = 0) -> bool:
    pad = timedelta(seconds=margin_s)
    return any(f.start - pad <= t < f.end + pad for f in faults)


def mean(values: list[float]) -> float:
    return sum(values) / len(values)


def test_power_spike_injects_spikes_where_its_faults_say_and_nowhere_else() -> None:
    ticks, scenario = play("power-spike", 1800)
    faults = scenario.injected_faults(until=T0 + timedelta(seconds=1800))

    assert [f.kind for f in faults] == ["power-spike"] * 3
    assert all(f.end - f.start == timedelta(seconds=120) for f in faults)
    assert all(f.workload for f in faults)
    assert faults[0].metrics[0] == "cpu.package.power_w"
    power = series(ticks, "cpu.package.power_w")
    util = series(ticks, "cpu.util_pct")
    for p, u in zip(power, util, strict=True):
        if inside(p.time, faults):
            assert p.value > 60, p
            assert u.value > 70, u
        elif not inside(p.time, faults, margin_s=60):
            assert p.value < 25, p


def test_thermal_throttle_runs_hot_and_lowers_clocks_during_its_faults() -> None:
    ticks, scenario = play("thermal-throttle", 1200)
    faults = scenario.injected_faults(until=T0 + timedelta(seconds=1200))

    assert [f.kind for f in faults] == ["thermal-throttle"] * 2
    assert faults[0].metrics[:2] == ("cpu.temp_c", "cpu.freq_mhz")
    temp = series(ticks, "cpu.temp_c")
    freq = series(ticks, "cpu.freq_mhz")
    # Settled part of each fault (the temperature needs ~a minute to climb) vs well outside.
    settled = [
        f.__class__(f.kind, f.start + timedelta(seconds=60), f.end, (), None) for f in faults
    ]
    hot = [i for i, s in enumerate(temp) if inside(s.time, settled)]
    normal = [i for i, s in enumerate(temp) if not inside(s.time, faults, margin_s=120)]
    assert hot and normal
    assert all(temp[i].value >= 85 for i in hot)
    assert all(temp[i].value < 85 for i in normal)
    assert mean([freq[i].value for i in hot]) < 0.8 * mean([freq[i].value for i in normal])
    assert all(freq[i].value > 3500 for i in normal)


def test_thermal_throttle_clocks_fall_as_temperature_rises() -> None:
    ticks, scenario = play("thermal-throttle", 600)
    faults = scenario.injected_faults(until=T0 + timedelta(seconds=600))
    start = faults[0].start
    temp = series(ticks, "cpu.temp_c")
    freq = series(ticks, "cpu.freq_mhz")
    window = [i for i, s in enumerate(temp) if start <= s.time < start + timedelta(seconds=90)]

    # Across the climb, the hotter the CPU, the lower its clock: a strong negative correlation.
    xs = [temp[i].value for i in window]
    ys = [freq[i].value for i in window]
    mx, my = mean(xs), mean(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    var_x = sum((x - mx) ** 2 for x in xs)
    var_y = sum((y - my) ** 2 for y in ys)
    assert cov / (var_x * var_y) ** 0.5 < -0.6


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_every_scenario_is_noisy_but_repeatable_for_a_seed(name: str) -> None:
    def values(seed: int) -> list[float]:
        ticks, _ = play(name, 120, seed=seed)
        return [s.value for tick in ticks for s in tick]

    assert values(7) == values(7)
    assert values(7) != values(8)
    for metric in ("cpu.package.power_w", "cpu.util_pct", "cpu.temp_c", "cpu.freq_mhz"):
        ticks, _ = play(name, 120, seed=7)
        assert len({s.value for s in series(ticks, metric)}) > 10, metric


# Plausible bands for a desktop at the given load, from public figures (see module doc).
BASELINE_RANGES = {
    "idle": {"cpu.package.power_w": (3, 20), "cpu.util_pct": (0, 15), "cpu.temp_c": (30, 50)},
    "steady-load": {
        "cpu.package.power_w": (30, 80),
        "cpu.util_pct": (35, 75),
        "cpu.temp_c": (40, 70),
        "cpu.freq_mhz": (3500, 4500),
    },
}


@pytest.mark.parametrize("name", sorted(BASELINE_RANGES))
def test_scenarios_without_faults_stay_in_their_baseline_band(name: str) -> None:
    ticks, scenario = play(name, 1800)

    assert scenario.injected_faults(until=T0 + timedelta(seconds=1800)) == []
    for metric, (low, high) in BASELINE_RANGES[name].items():
        for s in series(ticks, metric):
            assert low <= s.value <= high, s


def test_each_fault_names_the_workload_running_during_it() -> None:
    _, scenario = play("power-spike", 1200)
    fault = scenario.injected_faults(until=T0 + timedelta(seconds=1200))[0]

    assert scenario.workload_at(fault.start) == fault.workload == "blender"
    assert scenario.workload_at(fault.start - timedelta(seconds=1)) is None
    _, steady = play("steady-load", 10)
    assert steady.workload_at(T0 + timedelta(seconds=5)) == "postgres"


def test_a_run_ending_mid_fault_reports_the_fault_cut_at_the_end() -> None:
    _, scenario = play("power-spike", 400)
    end = T0 + timedelta(seconds=400)
    faults = scenario.injected_faults(until=end)

    assert len(faults) == 1
    assert faults[0].start <= T0 + timedelta(seconds=330)
    assert faults[0].end == end


def test_process_snapshots_show_the_faults_workload_owning_most_of_the_cpu() -> None:
    scenario = SCENARIOS["power-spike"](seed=3, schedule=SCHEDULE)
    snapshots = []
    for i in range(900):
        t = T0 + timedelta(seconds=i)
        util = next(s.value for s in scenario.samples_at(t) if s.metric == "cpu.util_pct")
        snapshots.append((t, util, scenario.processes_at(t)))
    faults = scenario.injected_faults(until=T0 + timedelta(seconds=900))

    for t, util, top in snapshots:
        assert len(top) == 5
        assert sum(p.cpu_pct for p in top) <= util * 8  # never more than the machine used
        if inside(t, faults):
            assert top[0].name == "blender"
            assert top[0].cpu_pct > 0.8 * util * 8
        else:
            assert "blender" not in {p.name for p in top}
    pids = {p.pid for _, _, top in snapshots for p in top if p.name == "blender"}
    assert len(pids) == 1


def test_steady_load_names_its_workload_in_every_snapshot() -> None:
    scenario = SCENARIOS["steady-load"](seed=3, schedule=SCHEDULE)
    for i in range(60):
        t = T0 + timedelta(seconds=i)
        scenario.samples_at(t)
        assert scenario.processes_at(t)[0].name == "postgres"
