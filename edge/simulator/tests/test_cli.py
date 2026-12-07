"""The Simulated node program's options, as an operator types them."""

from pathlib import Path

import pytest

from ptp_simulator.__main__ import parse_args, plan_from_args


def test_nodes_and_a_scenario_mix_are_dealt_round_robin() -> None:
    args = parse_args(["--nodes", "4", "--scenario", "idle,power-spike", "--seed", "3"])

    plan = plan_from_args(args)

    assert [(p.name, p.scenario.name, p.seed) for p in plan] == [
        ("sim-1", "idle", 3),
        ("sim-2", "power-spike", 4),
        ("sim-3", "idle", 5),
        ("sim-4", "power-spike", 6),
    ]


def test_fault_timing_options_set_each_nodes_schedule() -> None:
    args = parse_args(
        [
            *("--scenario", "power-spike"),
            *("--fault-start", "60", "--fault-duration", "30"),
            *("--fault-every", "90", "--fault-jitter", "0"),
        ]
    )

    (node,) = plan_from_args(args)

    assert node.name == "sim-1"
    assert (node.scenario.schedule.first_at_s, node.scenario.schedule.duration_s) == (60, 30)
    assert (node.scenario.schedule.every_s, node.scenario.schedule.jitter_s) == (90, 0)


def test_defaults_run_one_idle_node_and_write_ground_truth_to_the_state_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    args = parse_args([])

    assert [p.scenario.name for p in plan_from_args(args)] == ["idle"]
    assert args.ground_truth == tmp_path / "ptp" / "ground-truth.json"


@pytest.mark.parametrize(
    "argv",
    [["--scenario", "idle,meltdown"], ["--nodes", "0"], ["--fault-duration", "1500"]],
)
def test_bad_options_are_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        plan_from_args(parse_args(argv))
