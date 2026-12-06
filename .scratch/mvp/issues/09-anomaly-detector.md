# 09: Anomaly detector

**What to build:** A detector job runs every minute over the 1-minute rollups, computes a rolling z-score per (Node, metric), merges consecutive points above threshold into one Anomaly, and stores it. `GET /v1/anomalies` serves them. A scoring script matches Anomalies to Injected faults and reports precision, recall and detection delay.

**Blocked by:** 06, 08

**Status:** ready-for-human

- [ ] Window size and threshold are configurable; each Anomaly records the detector version
- [ ] Anomalies store Node, metric, start, end, peak z-score, peak value and baseline mean/std
- [ ] Re-running the detector over the same data does not create duplicate Anomalies
- [ ] `GET /v1/anomalies?start&end&node` returns them
- [ ] Scoring script prints precision, recall and median detection delay per scenario
- [ ] Test asserts a minimum recall on the `power-spike` scenario; other scores are reported, not asserted
