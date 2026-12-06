# 04: Real Collector with hardware detection

**What to build:** The Collector starts on a machine, probes every known Source, logs which were found or skipped and why, registers the resulting Capabilities, and sends real Samples once a second. On macOS it reports psutil data only; on Linux it adds whatever of the CPU energy counter, hwmon temperatures, amdgpu and NVML are present.

**Blocked by:** 03

**Status:** ready-for-human

- [ ] All Sources share one interface: probe (available or not, with a reason) and read (Samples)
- [ ] psutil Source: CPU %, memory, and top 5 processes by CPU (handed to the sender for ticket 07)
- [ ] CPU energy counter Source: watts from the energy delta per interval, wraparound corrected with the counter's max range; never stores a negative value; reports "permission denied" clearly
- [ ] hwmon Source: coretemp/k10temp temperatures; amdgpu power (probes both the average and input power files), clocks, temperature, busy %
- [ ] NVML Source via `nvidia-ml-py`, available only when the library and a GPU are found
- [ ] Every Source reads under a configurable root folder (default `/sys`)
- [ ] Tests on fake sysfs trees: wraparound (with Hypothesis), permission denied, no GPU, amdgpu with only one power file
- [ ] README section documents the udev rule for non-root counter access and the kernel 5.11+ requirement for AMD Zen
