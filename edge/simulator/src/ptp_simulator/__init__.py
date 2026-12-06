"""Simulated nodes: generate realistic Samples and send them through the edge sender."""

from ptp_simulator.runner import Scenario, run, start
from ptp_simulator.scenarios import SCENARIOS, IdleScenario

__all__ = ["SCENARIOS", "IdleScenario", "Scenario", "run", "start"]
