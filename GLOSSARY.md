# Power & Telemetry Monitoring

Collects power and telemetry readings from a fleet of machines and lets people and an AI agent investigate what the hardware did and why.

## Language

### Fleet

**Node**:
One machine that reports telemetry to the platform, identified by a stable node ID.
_Avoid_: host, machine, server, device

**Real node**:
A **Node** whose readings come from actual hardware.

**Simulated node**:
A **Node** whose readings are generated, including planned **Injected faults**, so the platform can be exercised at fleet scale.
_Avoid_: fake node, mock node, VM node

**Collector**:
The program on a **Node** that reads its **Sources** and sends **Samples** to the platform.
_Avoid_: agent (reserved for the AI agent), daemon, exporter

### Readings

**Source**:
One place a **Collector** can read hardware data from, such as a CPU energy counter or a GPU management library.
_Avoid_: sensor, provider, backend

**Capabilities**:
The set of **Sources** and metrics a **Node** actually has, as detected by its **Collector** at startup.
_Avoid_: features, hardware profile

**Sample**:
One metric value from one **Node** at one instant.
_Avoid_: reading, data point, event

### Investigation

**Injected fault**:
A deliberate abnormal behaviour played by a **Simulated node**, with a known start, end and kind, used as ground truth.
_Avoid_: test anomaly, fake spike

**Anomaly**:
A stretch of time where a **Node**'s metric departs from its own recent behaviour by more than a set threshold.
_Avoid_: alert, incident, outlier

**Attribution**:
An estimate of how much of a **Node**'s power over a time window belongs to each process running then. Always an estimate, never a measurement.
_Avoid_: per-process power, root cause

**Incident summary**:
A short written account of one or more related **Anomalies**, their likely **Attribution** and the evidence behind it.
_Avoid_: report, postmortem
