"""Seam 4: the process snapshots a Simulated node generates and hands to the sender."""

from datetime import UTC, datetime, timedelta

from ptp_contracts import SampleBatch
from ptp_sender import BatchingSender
from ptp_simulator import IdleScenario, ProcessTable, run

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)

# A desktop's 8 cores: psutil's per-process CPU % can reach 800.
CORES = 8


def test_idle_reports_its_top_5_processes_each_tick_consistent_with_cpu_load() -> None:
    scenario = IdleScenario(seed=1)

    for i in range(300):
        t = T0 + timedelta(seconds=i)
        util = next(s.value for s in scenario.samples_at(t) if s.metric == "cpu.util_pct")
        procs = scenario.processes_at(t)

        assert [p.rank for p in procs] == [1, 2, 3, 4, 5]
        assert all(p.time == t for p in procs)
        cpu = [p.cpu_pct for p in procs]
        assert cpu == sorted(cpu, reverse=True)
        assert all(p.gpu_pct is None for p in procs)  # the idle desktop has no GPU Source
        # The top 5 can't use more than the whole machine did (util is % of all cores).
        assert sum(cpu) <= util * CORES + 0.5
        assert len({p.pid for p in procs}) == 5


def test_a_named_workload_tops_the_list_with_a_stable_pid() -> None:
    table = ProcessTable(seed=2)

    ticks = [
        table.snapshot(T0 + timedelta(seconds=i), busy_pct=95.0, workloads={"stress-ng": 760.0})
        for i in range(10)
    ]

    assert all(t[0].name == "stress-ng" for t in ticks)
    assert all(700.0 <= t[0].cpu_pct <= 800.0 for t in ticks)
    assert len({t[0].pid for t in ticks}) == 1
    # The rest of the machine's 95 % goes to background processes below it.
    assert all(t[1].cpu_pct < t[0].cpu_pct for t in ticks)


def test_workload_gpu_use_is_reported_when_given() -> None:
    table = ProcessTable(seed=3)

    procs = table.snapshot(T0, busy_pct=50.0, workloads={"trainer": 100.0}, gpu={"trainer": 92.0})

    assert procs[0].name == "trainer"
    assert procs[0].gpu_pct == 92.0
    assert all(p.gpu_pct == 0.0 for p in procs[1:])


def test_a_run_sends_each_ticks_processes_with_its_samples() -> None:
    elapsed = [0.0]
    sent: list[SampleBatch] = []
    sender = BatchingSender(sent.append, clock=lambda: elapsed[0])

    def sleep(seconds: float) -> None:
        elapsed[0] += seconds

    run(
        IdleScenario(seed=1),
        sender,
        duration_s=10,
        wall=lambda: T0 + timedelta(seconds=elapsed[0]),
        sleep=sleep,
    )

    assert [len(b.processes) for b in sent] == [25, 25]
    times = sorted({p.time for b in sent for p in b.processes})
    assert times == [T0 + timedelta(seconds=i) for i in range(10)]
