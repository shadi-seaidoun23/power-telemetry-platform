"""Simulated nodes: generate realistic Samples and send them through the edge sender."""

from ptp_simulator.runner import Scenario, run, start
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
    "IdleScenario",
    "InjectedFaultWindow",
    "Phase",
    "Scenario",
    "run",
    "start",
]
