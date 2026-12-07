# Collector

The program on a real Node that reads its Sources and sends Samples to the platform.

```sh
make collect                    # until Ctrl-C; the Node is named after this computer's hostname
make collect DURATION=60 NAME=desk API_URL=http://127.0.0.1:8000
python -m ptp_collector --help  # every option (sysfs root, credentials, sender settings)
```

On startup the Collector probes every Source it knows and logs one line for each: found (with
its metrics) or skipped (with the reason). It then registers the Node with its Capabilities:
the metrics found, plus the skipped Sources and why (`capabilities.unavailable_sources`, also
shown by the MCP `describe_node` tool). After that it reads the Sources once a second. If a
Source fails while it runs, that is logged once and the other Sources carry on.

## Sources and metrics

| Source | Metrics | Where from |
|---|---|---|
| `psutil` | `cpu.util_pct` (%), `mem.used_pct` (%), `cpu.freq_mhz` (MHz, where psutil has it), plus the top 5 processes by CPU each second | psutil (Linux and macOS) |
| `powercap` | `cpu.package.power_w` (W): energy used between two reads of the counter divided by the time between them, summed over CPU packages | `<sys>/class/powercap/intel-rapl:N/energy_uj` |
| `hwmon` | `cpu.temp_c` (°C): hottest package. Intel uses `coretemp` "Package id N". AMD uses `k10temp` Tdie, or Tctl if there is no Tdie | `<sys>/class/hwmon/hwmon*/temp*_input` |
| `amdgpu` | `gpu.N.power_w` (W), `gpu.N.freq_mhz` (MHz), `gpu.N.temp_c` (°C), `gpu.N.util_pct` (%) | amdgpu hwmon: `power1_average` if present, else `power1_input`; `freq1_input`, `temp1_input`, `device/gpu_busy_percent` |
| `nvml` | `gpu.N.power_w`, `gpu.N.temp_c`, `gpu.N.freq_mhz`, `gpu.N.util_pct` | NVIDIA's `nvidia-ml-py`. Available only when the NVIDIA driver library loads and finds a GPU |

The metric names and units match the Simulated nodes, so real and simulated Nodes compare
directly.

**sysfs root.** The file-based Sources read under `/sys` by default. To change it, use
`--sys-root` or `PTP_SYS_ROOT`, for example `/host/sys` in a container with the host's
`/sys/class/powercap` and `/sys/class/hwmon` bind-mounted read-only. Tests build fake trees
there.

**Counter wraparound.** `energy_uj` restarts from 0 after `max_energy_range_uj`. When a counter value
is lower than the one before, the Collector adds that range back. If two counter values cannot come
from one counter of that range (for example, a value above the range), it skips that interval.
It never sends a negative power. The first counter value after startup has nothing to compare
against, so power starts one second later.

**macOS.** Only psutil is found. Power figures there come from `powermetrics`, which needs
root, and that is out of scope for the MVP. Processes psutil may not inspect (on macOS,
typically root's and other users') are left out of the top 5.

## Linux: reading the CPU energy counter without root

Since the fix for CVE-2020-8694 (kernel commit 949dd0104c49, "powercap: restrict energy meter
to root access", in stable 5.9.8 and backported to older stable and distro kernels),
`energy_uj` is readable by root only (mode 0400). In that case the Collector logs:

```
WARNING Source powercap skipped: permission denied reading /sys/class/powercap/intel-rapl:0/energy_uj: ...
```

Don't run the Collector as root. Instead, give a group read access with a udev rule, as
[CodeCarbon's RAPL guide](https://docs.codecarbon.io/latest/how-to/enable-rapl/) does:

```sh
sudo groupadd --system powercap
sudo usermod -aG powercap "$USER"          # log in again for the group to apply

sudo tee /etc/udev/rules.d/99-powercap.rules <<'EOF'
SUBSYSTEM=="powercap", ACTION=="add", TEST=="energy_uj", \
  RUN+="/bin/chgrp powercap /sys%p/energy_uj", RUN+="/bin/chmod 0440 /sys%p/energy_uj"
EOF
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=powercap --action=add
ls -l /sys/class/powercap/intel-rapl:0/energy_uj   # -r--r----- root powercap
```

The rule runs again at every boot. A one-off `chmod` would be lost on reboot. Intel's guidance
is not to expose RAPL energy to unprivileged applications. A group keeps that access limited
to the users you choose, while mode 0444 would open it to every user on the machine.

## Linux: AMD Zen needs kernel 5.11 or later

AMD Zen CPUs (families 17h, 19h and 1Ah) have package energy in powercap only from **Linux
5.11**, when the series "powercap: Enable RAPL for AMD Fam17h and Fam19h" was merged. Their
zones are still named `intel-rapl:N`. On AMD, powercap has only package and core energy (no
DRAM domain). On an older kernel the Collector logs `Source powercap skipped: no CPU package
energy counter under /sys/class/powercap`. Check with:

```sh
uname -r                                     # 5.11 or later
cat /sys/class/powercap/intel-rapl:*/name    # package-0, core, ...
```

## What is verified where

The Linux Sources (powercap, hwmon, amdgpu) are tested on fake sysfs trees: wraparound
(property-based), permission denied, no GPU, and amdgpu with only one power file. NVML is
tested with a fake `pynvml` module. psutil and the macOS run are tested on real hardware.
