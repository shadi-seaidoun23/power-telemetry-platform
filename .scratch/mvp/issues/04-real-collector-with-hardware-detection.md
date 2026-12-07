# 04: Real Collector with hardware detection

**What to build:** The Collector starts on a machine, probes every known Source, logs which were found or skipped and why, registers the resulting Capabilities, and sends real Samples once a second. On macOS it reports psutil data only; on Linux it adds whatever of the CPU energy counter, hwmon temperatures, amdgpu and NVML are present.

**Blocked by:** 03

**Status:** done

- [x] All Sources share one interface: probe (available or not, with a reason) and read (Samples)
- [x] psutil Source: CPU %, memory, and top 5 processes by CPU (handed to the sender for ticket 07)
- [x] CPU energy counter Source: watts from the energy delta per interval, wraparound corrected with the counter's max range; never stores a negative value; reports "permission denied" clearly (verified on fake sysfs trees only)
- [x] hwmon Source: coretemp/k10temp temperatures; amdgpu power (probes both the average and input power files), clocks, temperature, busy % (verified on fake sysfs trees only)
- [x] NVML Source via `nvidia-ml-py`, available only when the library and a GPU are found (GPU readings verified with a fake `pynvml` only; "library not found" also seen for real on macOS)
- [x] Every Source reads under a configurable root folder (default `/sys`)
- [x] Tests on fake sysfs trees: wraparound (with Hypothesis), permission denied, no GPU, amdgpu with only one power file
- [x] README section documents the udev rule for non-root counter access and the kernel 5.11+ requirement for AMD Zen

## Comments

**2026-12-07, implementer (agent):** All boxes done on `ticket/04-real-collector` (from integration/mvp `dc8bf6b`, which is still its tip). **The Linux Sources (powercap, hwmon, amdgpu) are verified only on fake sysfs trees, and NVML only with a fake `pynvml`.** This machine is macOS, and no Linux or NVIDIA hardware was used. psutil and the whole Mac path were verified for real.

What exists (`edge/collector`, `ptp_collector`):
- **Interface** (`source.py`). A Source has a `name` and two methods. `probe() -> Probe` is either `found(metrics)` or `missing(reason)`. `read(time) -> Reading(samples, processes)`. A metric that can't be read on a tick is left out, never made up. File Sources take a `root` (default `/sys`; `--sys-root` / `PTP_SYS_ROOT`).
- **Sources and metrics.** Names and units are the simulator's, so registration does not 409.
  - `psutil`: `cpu.util_pct` %, `mem.used_pct` %, `cpu.freq_mhz` MHz (when psutil has it), plus the top 5 processes by CPU each tick. These are handed to `BatchingSender.add(samples, processes)` with the Samples' timestamp. Processes at 0 % are left out, and so are processes psutil can't inspect.
  - `powercap`: `cpu.package.power_w` W, summed over the `intel-rapl:N` zones named `package-N`. Subzones and psys are ignored.
    - Power is Δ`energy_uj` / Δmonotonic time. When a reading is lower than the one before, `max_energy_range_uj` is added back.
    - If two readings can't come from one counter of that range, or no time has passed, there is no Sample that tick. A value is never negative.
    - The first reading only sets the baseline.
    - The probe reads every counter. On `PermissionError` the reason is `permission denied reading <path>: root-only since CVE-2020-8694; grant a group read access with the udev rule in edge/collector/README.md`.
  - `hwmon`: `cpu.temp_c` °C, the hottest package. coretemp uses `Package id N`; k10temp uses `Tdie`, else `Tctl` (Tctl may be offset).
  - `amdgpu`: `gpu.N.power_w` (`power1_average` if present, else `power1_input`; µW→W), `gpu.N.freq_mhz` (`freq1_input` Hz→MHz), `gpu.N.temp_c`, and `gpu.N.util_pct` (`device/gpu_busy_percent`). GPUs are numbered in numeric hwmon order. Only the files present are declared.
  - `nvml`: the same four `gpu.N.*` metrics through `nvidia-ml-py` (a dependency; it imports as `pynvml`). The Source is unavailable when the package is missing ("nvidia-ml-py is not installed"), when `nvmlInit` fails ("NVML did not start: …"), or when there are 0 GPUs. A query a GPU doesn't support is left out.
- **Collector** (`collector.py`).
  - `detect(sources)` logs `Source X found: metrics` (INFO) or `Source X skipped: reason` (WARNING) and returns the Capabilities plus the Sources to read.
  - A probe that raises is turned into a skip with the reason `probe failed: …`.
  - A Source whose metric another Source already reports (amdgpu and NVML both start at `gpu.0`) is skipped, with a reason.
  - `collect(...)` reads every interval without drifting. A Source whose read raises is logged once when it starts failing and once when it recovers, and the others keep sending. It flushes at the end.
  - `start(http, sources, name=, credentials_file=, config=, ...)` registers the Node as kind `real` through `ptp_sender.register`, then runs `collect` through `build_sender` (the reliable spool from 05/15).
- **CLI:** `python -m ptp_collector [--name] [--sys-root] [--credentials-dir] [--duration] [--interval]`, plus the simulator's sender options and `--metrics-port`. The default name is the host name made valid.
- **`make collect [NAME=] [DURATION=] [SYS_ROOT=] [API_URL=]`.** It runs until Ctrl-C unless `DURATION` is given on the command line. Simulate's default of 15 doesn't apply to it.
- **Contract change (lead's request, follow-up from ticket 10).** `Capabilities.unavailable_sources: [{source, reason}]` is optional and defaults to `[]`, so old registrations still validate. Responses now always include it. The MCP `describe_node` tool returns it as `unavailable_sources`. No migration was needed, because Capabilities are stored as JSONB.
- **README** `edge/collector/README.md`: Sources and metrics, wraparound, macOS limits, the udev group rule (from CodeCarbon's public guide) with `udevadm` reload and trigger, the CVE-2020-8694 background, and AMD Zen needing kernel 5.11+ with a check.

Verification:
- `make test`: ruff and format clean, `mypy --strict` clean (90 files), **238 passed**, total coverage 94.8 % (`ptp_collector` 81-97 % per file).
- New tests, 31 in `edge/collector/tests`:
  - `test_powercap.py`: watts from a delta; Hypothesis wraparound (200 examples, exact energy recovered across a wrap); Hypothesis never-negative over arbitrary readings, including values past the range; permission denied (chmod 000; skipped when run as root); no counters; two packages summed with subzones ignored.
  - `test_hwmon.py`: coretemp, k10temp Tdie and Tctl fallback, no CPU sensor, amdgpu with only `power1_input`, only `power1_average`, both (average used), two GPUs numbered numerically, no GPU.
  - `test_nvml.py`: no library, no driver, no GPU, two GPUs read, an unsupported query left out.
  - `test_psutil_source.py`: the real machine, and a busy child process shows up in the top 5.
  - `test_collector.py`: found and skipped logged with reasons; a probe that raises; a metric clash; the 1 s loop; a counter unplugged mid-run is logged once while the others keep sending.
  - `test_cli.py` (4).
- Other new tests:
  - `services/api/tests/test_real_collector.py` (1, real API via Testcontainers): a fake tree with powercap and coretemp, plus real psutil. The Node is kind `real`, the Capabilities name the right Sources, amdgpu and nvml are listed as unavailable, and power reads back 35.0 W ×4 through `/v1`.
  - `test_nodes.py` (+2, two exact-dict expectations updated for the new field) and the MCP `test_tools.py` (+1).
- Mutation checks, each of which failed the tests: no wrap correction, no negative guard, no `PermissionError` branch, amdgpu reading only `power1_average` or preferring `power1_input`, lexical hwmon order, and counting every powercap zone.
- **Real run on this Mac.** A Testcontainers TimescaleDB, `python -m ptp_api` on a free port, then `make collect API_URL=… DURATION=15 NAME=mac-real`. No `make up`.
  - Log: `Source psutil found: cpu.util_pct, mem.used_pct, cpu.freq_mhz`. Four Sources were skipped: `powercap: no CPU package energy counter under /sys/class/powercap`, `hwmon: no coretemp or k10temp sensor under /sys/class/hwmon`, `amdgpu: no amdgpu GPU under /sys/class/hwmon`, `nvml: NVML did not start: NVML Shared Library Not Found`.
  - `201` registered. 3 batches of 15 Samples were delivered, with 0 spooled.
  - `/v1/nodes`: `mac-real`, kind real, 3 metrics, and the 4 unavailable Sources with reasons.
  - `/v1/nodes/{id}/metrics`: 15 points each for `cpu.util_pct` (40-49 %), `mem.used_pct` (about 83 %) and `cpu.freq_mhz` (3204).
  - `/processes`: 15 snapshots; the top one was `com.apple.Virtualization.VirtualMachine`.
  - The container was removed, and none were left behind.

Open:
- Real Linux hardware has not been tested. On the first Linux run, check the zone names (`cat /sys/class/powercap/intel-rapl:*/name`) and whether an `intel-rapl-mmio` zone should count. It is ignored now, to avoid double counting.
- A machine with both amdgpu and NVIDIA GPUs keeps amdgpu's `gpu.N` and skips NVML with a reason. To keep both, give NVML an index offset.
- The new response field would be rejected by an *old* copy of `ptp_contracts`, because `Capabilities` uses `extra="forbid"`. Every consumer in the repo shares the package, so this is fine today.
- Ingest still doesn't check Samples against the Capabilities (ticket 03's follow-up).

