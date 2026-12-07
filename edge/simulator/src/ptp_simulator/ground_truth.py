"""The ground-truth file: every Injected fault a run of Simulated nodes played.

Written once per run (also on Ctrl-C) as one JSON object; read it back with
`GroundTruth.model_validate_json(path.read_bytes())`. Format `ptp-injected-faults/1`:

```json
{
  "format": "ptp-injected-faults/1",
  "seed": 42,
  "run_start": "2026-12-01T10:00:00Z",
  "run_end": "2026-12-01T11:00:00Z",
  "nodes": [
    {"node_id": "6f1c...", "name": "sim-3", "scenario": "power-spike", "seed": 44}
  ],
  "faults": [
    {
      "node_id": "6f1c...", "node_name": "sim-3", "scenario": "power-spike",
      "kind": "power-spike",
      "start": "2026-12-01T10:10:17Z", "end": "2026-12-01T10:13:17Z",
      "metrics": ["cpu.package.power_w", "cpu.util_pct", "cpu.freq_mhz", "cpu.temp_c"],
      "workload": "blender"
    }
  ]
}
```

- Times are UTC and on the Node's clock, i.e. the same clock as the Samples' `time`, so they
  compare directly with stored Samples and Anomalies. A fault covers [start, end).
- `run_start` is the first Sample's time, `run_end` the time just after the last one. A fault
  still running when the run stopped ends at `run_end`.
- `kind` is `power-spike`, `thermal-throttle` or `offline`. `metrics` lists the metrics whose
  Samples depart from the Node's baseline, the main one first; it is empty for `offline`,
  where the Node sends nothing during the fault and delivers the fault's Samples late, from
  its spool. A `thermal-throttle` fault starts when the cooling fails; the temperature takes
  about a minute to reach the throttle point.
- `workload` is the named process behind the load during the fault (or null).
- `nodes` lists every Node of the run, faulty or not (idle and steady-load Nodes have no
  faults, so any Anomaly on them is a false positive).
"""

from typing import Final, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict

from ptp_simulator.scenarios import FaultKind

FORMAT: Final = "ptp-injected-faults/1"


class GroundTruthNode(BaseModel):
    model_config = ConfigDict(frozen=True)

    node_id: UUID
    name: str
    scenario: str
    seed: int


class InjectedFault(BaseModel):
    model_config = ConfigDict(frozen=True)

    node_id: UUID
    node_name: str
    scenario: str
    kind: FaultKind
    start: AwareDatetime
    end: AwareDatetime
    metrics: list[str]
    workload: str | None


class GroundTruth(BaseModel):
    model_config = ConfigDict(frozen=True)

    format: Literal["ptp-injected-faults/1"] = FORMAT
    seed: int
    run_start: AwareDatetime
    run_end: AwareDatetime
    nodes: list[GroundTruthNode]
    faults: list[InjectedFault]
