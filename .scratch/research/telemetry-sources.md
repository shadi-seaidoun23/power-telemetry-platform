# Telemetry sources for the collector (Linux CPU/GPU power, clocks, temps, utilization)

Researched 2026-12-06. Public sources only (kernel.org docs, Linux kernel source on the GitHub mirror, vendor public docs/GitHub, PyPI, local `man` page). Claims marked **[inference]** are my reasoning, not something a source states.

## Key takeaways for the plan

1. CPU package power on Linux: read the `energy_uj` counters (µJ) under `/sys/class/powercap/intel-rapl:*`, take deltas, and correct for wrap with `max_energy_range_uj`. This works on Intel, and on AMD Zen 1-5 (families 17h, 19h, 1Ah) from kernel 5.11.
2. Since the CVE-2020-8694 fix, `energy_uj` is root-only (mode 0400). Grant access with a udev rule that sets a group and mode 0440. Don't run the collector as root.
3. Temperatures and clocks come from hwmon: `coretemp` (Intel) and `k10temp` (AMD CPU) give temps in m°C. `amdgpu` gives `power1_average`/`power1_input` (µW), `freq1_input` (Hz) and `temp1_input` (m°C), plus `gpu_busy_percent` in the device directory.
4. NVIDIA: use NVML through `nvidia-ml-py`, NVIDIA's official package. The old `pynvml` PyPI project is deprecated. NVIDIA says nvidia-smi output "is not guaranteed to be backwards compatible", so don't parse it.
5. AMD GPU: AMD SMI (`amdsmi`) is "the successor to ROCm SMI", which only gets critical fixes from ROCm 7.0. The 27.x wheel bundles the native library. Plain sysfs/hwmon needs no dependency at all, so make it the baseline and treat amdsmi as an optional extra.
6. Per-process attribution: you can get per-process CPU time/% (psutil, `/proc`), per-process GPU engine-ns (DRM fdinfo for amdgpu/i915/xe) and NVML process lists/samples. No public source meters per-process power, so attribution has to be modelled (for example, split power by CPU-time share).
7. Containers: bind-mount `/sys/class/powercap` (and hwmon) read-only. The NVIDIA Container Toolkit exposes GPUs to Docker. Stock KVM guests read RAPL MSRs as 0, and WSL2's nvidia-smi/NVML is limited. Collect on bare metal or in the host, not in a VM.
8. macOS: `powermetrics` refuses to run without superuser (tested on an M1: "must be invoked as the superuser"). Apple says its power values are estimates. psutil temperature sensors don't work on macOS.
9. A laptop plus one desktop gives you real CPU energy/temps/clocks and one GPU vendor's telemetry. Multi-node fleets, datacenter GPUs, other GPU vendors, faults/throttling events and long histories have to be simulated or replayed.
10. Python vs Go: both have official NVIDIA bindings (`nvidia-ml-py`, `NVIDIA/go-nvml`, which needs cgo and dlopens libnvidia-ml). AMD SMI ships official Python and Go bindings, but the Go one needs ROCm/cgo. For a portfolio, Python (psutil + nvidia-ml-py + sysfs) is the fastest path. Go is a good fit for a sysfs-only agent.

---

## 1. RAPL via powercap sysfs

**Files and units** ([kernel powercap doc](https://docs.kernel.org/power/powercap/powercap.html)):
- `energy_uj`: energy counter in µJ. Writing "0" resets it if the counter can be reset; otherwise the file is read-only.
- `max_energy_range_uj` (ro): "Range of the above energy counter in micro-joules". The ABI was added in kernel 3.13 ([ABI sysfs-class-powercap](https://github.com/torvalds/linux/blob/master/Documentation/ABI/testing/sysfs-class-powercap)).
- `constraint_X_power_limit_uw` (µW), `constraint_X_time_window_us` (µs), `constraint_X_name`, `constraint_X_max_power_uw`, `name`, `enabled`.
- Intel RAPL zones have **no `power_uw`**, because RAPL "doesn't provide instantaneous power value" (same doc). Compute power as Δenergy/Δt.
- Zones: `intel-rapl:0` = package, with subzones such as `intel-rapl:0:0` (core) and `dram`/`uncore`/`psys` depending on the CPU. Read `name` to identify each zone (same doc).

**Wraparound**: the hardware counters are 32 bits wide (`#define RAPL_CNTR_WIDTH 32`, `ENERGY_STATUS_MASK GENMASK(31,0)`). `max_energy_range_uj` is derived from that mask times the energy unit ([intel_rapl_common.c](https://github.com/torvalds/linux/blob/master/drivers/powercap/intel_rapl_common.c), `get_max_energy_counter`). Collector rule: `if now < prev: delta = now + max_energy_range_uj - prev`. **[inference]** Sample often enough that the counter can't wrap twice between reads (at high package power it wraps in minutes), so a 1 s interval is safe.

**CVE-2020-8694 permission change**: commit `949dd0104c49` "powercap: restrict energy meter to root access" (Len Brown) changed the `energy_uj` mode from `S_IRUGO` to `S_IRUSR`, giving "Non-privileged users ... read access to power data" as the reason ([commit](https://github.com/torvalds/linux/commit/949dd0104c496fa7c14991a23c03c62e44637e71)). The current tree still has `S_IWUSR | S_IRUSR` / `S_IRUSR` ([powercap_sys.c](https://github.com/torvalds/linux/blob/master/drivers/powercap/powercap_sys.c)). It shipped in stable 5.9.8 ([ChangeLog-5.9.8](https://cdn.kernel.org/pub/linux/kernel/v5.x/ChangeLog-5.9.8)) and was backported to older stable and distro kernels ([Red Hat CVE page](https://access.redhat.com/security/cve/cve-2020-8694)). Intel's guidance is "not expose RAPL interfaces to unprivileged applications" ([Intel advisory](https://intel.com/content/www/us/en/develop/articles/software-security-guidance/advisory-guidance/running-average-power-limit-energy-reporting.html)).

**Granting non-root access**:
- udev rule with group read access, as documented by CodeCarbon ([CodeCarbon: enable RAPL](https://docs.codecarbon.io/latest/how-to/enable-rapl/)):
  ```
  SUBSYSTEM=="powercap", ACTION=="add", TEST=="energy_uj", \
    RUN+="/bin/chgrp <group> /sys%p/energy_uj", RUN+="/bin/chmod 0440 /sys%p/energy_uj"
  ```
  Then run `udevadm control --reload-rules && udevadm trigger --subsystem-match=powercap --action=add`. The same page offers a world-readable 0444 variant but warns against it on shared hosts.
- One-off `chmod` resets on reboot (same page). `sysfsutils` `/etc/sysfs.conf` is another persistent option ([CodeCarbon 3.2 doc](https://docs.codecarbon.io/3.2/how-to/enable-rapl/)).
- Capabilities: **[inference]** sysfs uses ordinary DAC permissions, so the only capability that would help is `CAP_DAC_READ_SEARCH` ("bypass file read permission checks", [capabilities(7)](https://man7.org/linux/man-pages/man7/capabilities.7.html)). That grants read access to every file, which is far broader than a udev group rule. The rule is the better choice. Reading MSRs directly via `/dev/cpu/*/msr` is another root-level route and isn't needed here.

**AMD Zen support**: Victor Ding's (Google) series "powercap: Enable RAPL for AMD Fam17h and Fam19h" was applied by Rafael Wysocki "as 5.11 material" ([LKML v3 cover/replies](https://lore.kernel.org/all/20201027072358.13725-2-victording@google.com/T/), [patchwork](https://patchwork.kernel.org/project/linux-pm/cover/20201007161439.312534-1-kim.phillips@amd.com)). The current source matches AMD families 0x17, 0x19 and 0x1A plus Hygon 0x18. On AMD it exposes only **package** and **core (PP0)** energy, with no DRAM domain and no power limits ([intel_rapl_msr.c](https://github.com/torvalds/linux/blob/master/drivers/powercap/intel_rapl_msr.c) `rapl_msr_priv_amd`). AMD also uses a per-package package counter ([intel_rapl_common.c](https://github.com/torvalds/linux/blob/master/drivers/powercap/intel_rapl_common.c) ~L1726). Note that CodeCarbon's doc says "5.8+" for AMD, which conflicts with the LKML record. Trust 5.11.

## 2. hwmon (`/sys/class/hwmon/hwmon*/`, identified by its `name` file)

Generic ABI ([hwmon sysfs-interface](https://docs.kernel.org/hwmon/sysfs-interface.html)): temperatures in millidegrees C, power in µW, energy (`energy*_input`) in µJ.

**amdgpu** ([amdgpu thermal/power doc](https://docs.kernel.org/gpu/amdgpu/thermal.html)):
| File | Meaning | Unit |
|---|---|---|
| `temp1_input` (edge; also temp2 junction / temp3 mem on dGPUs) | GPU temp | m°C |
| `power1_average` | average SoC power (includes the CPU on APUs) | µW |
| `power1_input` | instantaneous SoC power (includes the CPU on APUs) | µW |
| `power1_cap`, `_cap_min`, `_cap_max` | power cap | µW |
| `in0_input` / `in1_input` | GPU / NB voltage | mV |
| `fan1_input`, `pwm1` | fan | RPM, 0-255 |
| `freq1_input` / `freq2_input` | gfx (sclk) / memory clock | Hz |
| `device/gpu_busy_percent` | GPU load computed by the SMU firmware | % |
| `device/pp_dpm_sclk` | DPM levels; current one marked `*` | MHz |

Which of `power1_average` and `power1_input` exists depends on the ASIC. **[inference]** The collector should try both.

**k10temp** (AMD CPU, [doc](https://docs.kernel.org/hwmon/k10temp.html)): `temp1_input` = Tctl (a control value that is not physical and may be offset), `temp2_input` = Tdie on supported parts, `temp3..10_input` = Tccd1..8 on Fam17h+. Supports families 10h-17h and 19h per the doc, and the source also handles 0x1a ([k10temp.c](https://github.com/torvalds/linux/blob/master/drivers/hwmon/k10temp.c)). It has no power/energy files.

**coretemp** (Intel CPU, [doc](https://docs.kernel.org/hwmon/coretemp.html)): `temp1_*` = package, `tempN_*` per core (N = core_id+2). Exposes `_input`/`_max`/`_crit` in m°C, and `_label` ("Core N" / "Package id Y").

**Intel GPU**: i915 hwmon (`energy1_input` µJ, `power1_max` µW, kernel 6.2) is **discrete-GPU only** ("hwmon is available only for dGfx", [i915_hwmon.c](https://github.com/torvalds/linux/blob/master/drivers/gpu/drm/i915/i915_hwmon.c); [ABI](https://github.com/torvalds/linux/blob/master/Documentation/ABI/testing/sysfs-driver-intel-i915-hwmon)). Laptop iGPU power is included in the RAPL package and, on some CPUs, in the `uncore` subzone ([powermetrics man page](#5) describes the same package scope for Intel).

## 3. Programmatic GPU paths

**NVIDIA**
- Use NVML. NVIDIA's nvidia-smi doc says: "The output of NVSMI is not guaranteed to be backwards compatible", while "NVML and the Python bindings are backwards compatible, and should be the first choice when writing any tools" ([nvidia-smi doc](https://docs.nvidia.com/deploy/nvidia-smi/index.html)).
- Python package: `nvidia-ml-py` (author NVIDIA Corporation; 13.615.71 released 2026-09-25; imports as `pynvml`) ([PyPI nvidia-ml-py](https://pypi.org/project/nvidia-ml-py/)). The separate `pynvml` PyPI project says "This project has been deprecated". Since 12.0.0 it only depends on `nvidia-ml-py` ([PyPI pynvml](https://pypi.org/project/pynvml/)).
- Key calls ([NVML device queries, R470 archive](https://docs.nvidia.com/deploy/archive/R470/nvml-api/group__nvmlDeviceQueries.html)):
  - `nvmlDeviceGetPowerUsage`: mW, Fermi+, ±5% on Fermi/Kepler.
  - `nvmlDeviceGetTotalEnergyConsumption`: mJ since driver reload, Volta+. Prefer this for integration.
  - `nvmlDeviceGetTemperature`: °C.
  - `nvmlDeviceGetClockInfo`: MHz.
  - `nvmlDeviceGetUtilizationRates`: not supported on MIG.
  - nvidia-smi documents "Average Power Draw" (1 s average, Ampere+ except GA100) separately from "Instantaneous Power Draw" ([nvidia-smi doc](https://docs.nvidia.com/deploy/nvidia-smi/index.html)).

**AMD**
- ROCm SMI: the README says "Starting with ROCm 7.0, only critical bug fixes will be applied to ROCm-SMI ... please switch to AMD-SMI". The repo is retired and has moved to ROCm/rocm-systems ([rocm_smi_lib](https://github.com/ROCm/rocm_smi_lib)).
- AMD SMI: "AMD SMI is the successor to ROCm SMI". It provides C++, Python and Go libraries plus a CLI. It supports bare metal and VM guests, with WSL2 support marked experimental ([AMD SMI docs](https://rocm.docs.amd.com/projects/amdsmi/en/latest/)). Source now lives in ROCm/rocm-systems ([ROCm/amdsmi](https://github.com/ROCm/amdsmi)).
  - PyPI `amdsmi` 27.2.0 (2026-11-17, AMD). The 27.x wheels "include the native library", but it still needs `libdrm_amdgpu` for complete results. Linux x86-64 only ([PyPI amdsmi](https://pypi.org/project/amdsmi/)).
  - Python API: `amdsmi_get_power_info` (`average_socket_power` for Navi/MI200 and earlier, `current_socket_power` for MI300+), `amdsmi_get_energy_count`, `amdsmi_get_clock_info`, `amdsmi_get_gpu_activity` (gfx/umc/mm %, or "N/A"), `amdsmi_get_gpu_process_list`. Process names need root ([Python API](https://rocm.docs.amd.com/projects/amdsmi/en/latest/reference/amdsmi-py-api.html)).
- **Recommendation [inference]**: on a consumer Radeon/APU, sysfs/hwmon covers power, temp, clocks and busy%, with zero dependencies. AMD SMI adds energy counters and process lists, and is the supported path if a vendor library is wanted. Avoid new code on rocm-smi.

## 4. Per-process attribution

- **CPU**: psutil `Process.cpu_percent()`. The first call without an interval returns "a meaningless 0.0", and values "can exceed 100.0" with multiple threads. `Process.cpu_times()` gives cumulative seconds ([psutil API](https://psutil.io/api/)). Underlying data comes from `/proc/<pid>/stat` utime/stime ([proc(5)](https://man7.org/linux/man-pages/man5/proc_pid_stat.5.html)).
- **GPU, open-source drivers**: DRM fdinfo at `/proc/<pid>/fdinfo/<fd>` with `drm-driver`, `drm-engine-<name>: <ns>` busy time and memory keys ([DRM client usage stats](https://docs.kernel.org/gpu/drm-usage-stats.html)). amdgpu emits `drm-engine-<ip>` in ns and `drm-memory-vram/gtt` ([amdgpu_fdinfo.c](https://github.com/torvalds/linux/blob/master/drivers/gpu/drm/amd/amdgpu/amdgpu_fdinfo.c)). This is the same source nvtop/intel_gpu_top use. **[inference]** Reading another user's fdinfo needs ptrace-level permission, so the collector sees its own user's processes unless it is privileged.
- **NVIDIA**: `nvmlDeviceGetComputeRunningProcesses` / `GetGraphicsRunningProcesses` return PIDs and memory, Fermi+ ([NVML](https://docs.nvidia.com/deploy/archive/R470/nvml-api/group__nvmlDeviceQueries.html)). `nvmlDeviceGetProcessUtilization` returns per-PID SM/mem/enc/dec samples since a timestamp ([cuda-python NVML binding doc](https://nvidia.github.io/cuda-python/cuda-bindings/13.4.4/module/generated/cuda.bindings.nvml.device_get_process_utilization.html)). An NVIDIA forum reply cautions that per-process accuracy is limited (unofficial: [forum](https://forums.developer.nvidia.com/t/questions-on-per-process-gpu-utilization/265460/1)).
- **AMD SMI**: `amdsmi_get_gpu_process_list` (see section 3).
- **Power per process**: none of these sources give per-process watts. **[inference]** Attribute by share: process CPU-time share × package power, and GPU engine-time share × GPU power. Label the result as an estimate.

## 5. Environments

- **Docker**: bind-mount the host's powercap read-only (`-v /sys/class/powercap:/sys/class/powercap:ro`) ([CodeCarbon](https://docs.codecarbon.io/latest/how-to/enable-rapl/)). NVIDIA GPUs need the NVIDIA Container Toolkit, configured via `nvidia-ctk runtime configure --runtime=docker` ([install guide](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)). **[inference]** `/sys/class/hwmon` and `/sys/class/drm` are visible in the container's sysfs on a Linux host. The `energy_uj` permission still applies, so the container user needs the host group's GID. Docker Desktop on macOS/Windows runs containers inside a VM, so none of this reaches real hardware.
- **KVM/QEMU**: stock KVM returns 0 for RAPL MSRs. QEMU has an opt-in `-accel kvm,rapl=true` that relays host package energy to the guest, Intel hosts only, package domain only ([QEMU RAPL MSR spec](https://qemu.readthedocs.io/en/master/specs/rapl-msr.html); [KVM RFC](https://lore.kernel.org/kvm/20230118142123.461247-1-aharivel@redhat.com/)). **[inference]** VirtualBox/Hyper-V guests similarly have no RAPL/hwmon.
- **WSL2**: "`nvidia-smi` has a limited feature set on WSL" and "NVML does not support all the queries yet". GPU utilization and active compute process queries are among the unsupported ones ([CUDA on WSL guide](https://docs.nvidia.com/cuda/wsl-user-guide/index.html)). AMD SMI WSL2 support is experimental ([AMD SMI docs](https://rocm.docs.amd.com/projects/amdsmi/en/latest/)).
- **macOS**: `powermetrics` gives CPU usage, frequency, C-states and estimated CPU/GPU/ANE power. Its man page says "Average power values reported by powermetrics are estimated and may be inaccurate". It has a `plist` output format (`man powermetrics`, macOS 15). Run without root it fails with "powermetrics must be invoked as the superuser" (tested locally, Apple M1). psutil `sensors_temperatures()` is Linux/FreeBSD only, but `cpu_freq()` and `sensors_battery()` work on macOS ([psutil API](https://psutil.io/api/)).

**Laptop + one desktop: real vs simulated [inference, based on the above]**
- Real on a Linux laptop: RAPL package/core (and on Intel, uncore/psys) energy; CPU temps/clocks; iGPU busy (fdinfo); battery discharge; per-process CPU.
- Real on a Linux desktop with a dGPU: everything above, plus GPU power/energy/temp/clocks/util via NVML or amdgpu hwmon/AMD SMI, and per-process GPU.
- Real on a Mac: estimated CPU/GPU/ANE power via `sudo powermetrics` (needs a privileged helper), plus psutil CPU/process data.
- Simulate or replay: multi-node fleets, datacenter GPUs (MIG, multi-GPU), the GPU vendor you don't own, PSU/wall power (unless you buy a smart plug), fault injection (thermal throttling, counter wrap, sensor dropouts), and long-term history.

## 6. Python vs Go

| | Python | Go |
|---|---|---|
| NVIDIA | `nvidia-ml-py`, official ([PyPI](https://pypi.org/project/nvidia-ml-py/)) | `github.com/NVIDIA/go-nvml`, under the NVIDIA org, Apache-2.0. Generated with cgo/c-for-go, dlopens `libnvidia-ml.so` at `nvml.Init()` (runtime error if missing), compiles without the driver, Linux-only ([go-nvml](https://github.com/NVIDIA/go-nvml)) |
| AMD GPU | `amdsmi` wheel with bundled native lib ([PyPI](https://pypi.org/project/amdsmi/)) | `goamdsmi` in ROCm/rocm-systems. Go 1.20+, needs the amdgpu driver, and `amd_hsmp` for CPU functions. Examples use C types (cgo) ([Go API](https://rocm.docs.amd.com/projects/amdsmi/en/latest/reference/amdsmi-go-api.html)) |
| sysfs/proc | stdlib file reads + psutil | stdlib file reads (+ e.g. gopsutil, not researched) |
| Deploy | needs an interpreter/venv | single static binary, but **[inference]** NVML/AMD SMI bindings force cgo, which removes the static-binary advantage unless they sit behind a build tag |

**[inference]** Suggested split: a Python collector for v1 (fast; psutil + nvidia-ml-py + sysfs). A Go sysfs-only agent is an optional stretch goal that would show off the "single binary" angle.

## Open questions
- Does the owner's laptop/desktop have an NVIDIA or an AMD dGPU? This decides which GPU path to build for real.
- On Intel laptops, which RAPL subzones (`uncore`, `psys`) actually show up varies by model. Check `cat /sys/class/powercap/intel-rapl*/name` on the real machine.
- The amdgpu `power1_average` vs `power1_input` availability per ASIC isn't documented in one table. Probe at runtime.
- The current (non-archive) NVML API reference URL returned 404 during research. Claims cite the R470 archive, so re-check `nvmlDeviceGetPowerUsage` semantics on newer drivers (Ampere+ may report a 1 s average).
