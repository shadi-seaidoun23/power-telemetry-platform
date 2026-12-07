"""Simulated nodes: generate realistic Samples and send them through the edge sender.

`plan_fleet` + `start_fleet` run N Nodes, each playing a scenario from `SCENARIOS`, and write
a ground-truth file of their Injected faults (format: `ptp_simulator.ground_truth`).
"""

from ptp_simulator.ground_truth import GroundTruth, GroundTruthNode, InjectedFault
from ptp_simulator.processes import ProcessTable
from ptp_simulator.runner import (
    NodePlan,
    ProcessScenario,
    RunningNode,
    Scenario,
    plan_fleet,
    run,
    start,
    start_fleet,
)
from ptp_simulator.scenarios import (
    SCENARIOS,
    DesktopScenario,
    FaultSchedule,
    IdleScenario,
    InjectedFaultWindow,
    Phase,
)

__all__ = [
    "SCENARIOS",
    "DesktopScenario",
    "FaultSchedule",
    "GroundTruth",
    "GroundTruthNode",
    "IdleScenario",
    "InjectedFault",
    "InjectedFaultWindow",
    "NodePlan",
    "Phase",
    "ProcessScenario",
    "ProcessTable",
    "RunningNode",
    "Scenario",
    "plan_fleet",
    "run",
    "start",
    "start_fleet",
]
