# 14: Demo and README

**What to build:** `make demo` runs the 2-minute demo (see PLAN.md): it starts the platform and five Simulated nodes with a power spike, so the viewer sees the Anomaly on the dashboard and asks the agent about it. The README tells the story with measured numbers.

**Blocked by:** 10, 11, 13

**Status:** ready-for-agent

- [ ] `make demo` works from a clean checkout and prints what to do next
- [ ] README: one-paragraph pitch, architecture diagram, quickstart, Claude Desktop setup, ADR links
- [ ] README numbers table filled with real measured values: Samples ingested per minute, end-to-end p50/p99, Node count, detector precision/recall, test coverage, setup time
- [ ] README GIF recorded following the GIF plan in PLAN.md
- [ ] README states the personal-project rule (public sources and own hardware only)
