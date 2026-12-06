# 08: Simulated-node scenarios

**What to build:** The Simulated node program can run N Nodes at once, each playing a scenario (`idle`, `steady-load`, `power-spike`, `thermal-throttle`, `goes-offline`), and writes a ground-truth file listing every Injected fault with its Node, kind, start and end. It drives the demo, the detector score and later the load test.

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] `--nodes N` and `--scenario` (or a scenario mix) options; each Simulated node registers with plausible Capabilities
- [ ] Each scenario produces realistic, noisy values (power, clocks, temperature, utilisation) with a fixed random seed option
- [ ] `thermal-throttle` lowers clocks as temperature rises; `goes-offline` stops sending for a set period, then resumes and drains its spool
- [ ] Ground-truth file of Injected faults is written in a documented format
- [ ] Tests check that each scenario's Injected faults appear in the generated Samples where the ground truth says
