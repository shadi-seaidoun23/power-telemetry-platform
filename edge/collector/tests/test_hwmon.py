"""hwmon Sources on fake sysfs trees: CPU temperatures (coretemp, k10temp) and amdgpu."""

from datetime import UTC, datetime

from ptp_collector.fake_sysfs import FakeSys
from ptp_collector.hwmon import AmdGpuSource, CpuTempSource
from ptp_collector.source import Source

T0 = datetime(2026, 12, 7, 9, tzinfo=UTC)


def values(source: Source) -> dict[str, float]:
    return {s.metric: s.value for s in source.read(T0).samples}


def test_intel_cpu_temperature_is_the_hottest_package(sysfs: FakeSys) -> None:
    sysfs.hwmon(0, "acpitz", {"temp1_input": 27800})
    for index, package_mc in ((1, 54000), (2, 61500)):
        sysfs.hwmon(
            index,
            "coretemp",
            {
                "temp1_label": f"Package id {index - 1}",
                "temp1_input": package_mc,
                "temp2_label": "Core 0",
                "temp2_input": 70000,
            },
        )
    source = CpuTempSource(sysfs.root)

    probe = source.probe()

    assert [(m.name, m.unit, m.source) for m in probe.metrics] == [("cpu.temp_c", "°C", "hwmon")]
    assert values(source) == {"cpu.temp_c": 61.5}


def test_amd_cpu_temperature_prefers_tdie_to_the_offset_tctl(sysfs: FakeSys) -> None:
    """k10temp's Tctl is a control value that may carry an offset; Tdie is the die itself."""
    sysfs.hwmon(
        0,
        "k10temp",
        {
            "temp1_label": "Tctl",
            "temp1_input": 75000,
            "temp2_label": "Tdie",
            "temp2_input": 65000,
            "temp3_label": "Tccd1",
            "temp3_input": 80000,
        },
    )
    source = CpuTempSource(sysfs.root)
    source.probe()

    assert values(source) == {"cpu.temp_c": 65.0}


def test_amd_cpu_temperature_falls_back_to_tctl(sysfs: FakeSys) -> None:
    sysfs.hwmon(0, "k10temp", {"temp1_label": "Tctl", "temp1_input": 61250})
    source = CpuTempSource(sysfs.root)
    source.probe()

    assert values(source) == {"cpu.temp_c": 61.25}


def test_a_machine_without_a_cpu_temperature_sensor_has_no_cpu_temp(sysfs: FakeSys) -> None:
    sysfs.hwmon(0, "acpitz", {"temp1_input": 27800})

    probe = CpuTempSource(sysfs.root).probe()

    assert not probe.available
    assert probe.reason == f"no coretemp or k10temp hwmon entry under {sysfs.root}/class/hwmon"


def amd_gpu(sysfs: FakeSys, index: int, power_files: dict[str, object]) -> None:
    sysfs.hwmon(
        index,
        "amdgpu",
        {**power_files, "freq1_input": 1_850_000_000, "temp1_input": 63000},
        device={"gpu_busy_percent": 37},
    )


def test_an_amd_gpu_with_only_the_input_power_file_reports_its_power_clock_temp_and_load(
    sysfs: FakeSys,
) -> None:
    amd_gpu(sysfs, 3, {"power1_input": 45_250_000})
    source = AmdGpuSource(sysfs.root)

    probe = source.probe()

    assert sorted((m.name, m.unit, m.source) for m in probe.metrics) == [
        ("gpu.0.freq_mhz", "MHz", "amdgpu"),
        ("gpu.0.power_w", "W", "amdgpu"),
        ("gpu.0.temp_c", "°C", "amdgpu"),
        ("gpu.0.util_pct", "%", "amdgpu"),
    ]
    assert values(source) == {
        "gpu.0.power_w": 45.25,
        "gpu.0.freq_mhz": 1850.0,
        "gpu.0.temp_c": 63.0,
        "gpu.0.util_pct": 37.0,
    }


def test_an_amd_gpu_with_only_the_average_power_file_reports_that(sysfs: FakeSys) -> None:
    amd_gpu(sysfs, 0, {"power1_average": 120_000_000})
    source = AmdGpuSource(sysfs.root)
    source.probe()

    assert values(source)["gpu.0.power_w"] == 120.0


def test_an_amd_gpu_with_both_power_files_reports_the_average(sysfs: FakeSys) -> None:
    amd_gpu(sysfs, 0, {"power1_average": 80_000_000, "power1_input": 95_500_000})
    source = AmdGpuSource(sysfs.root)
    source.probe()

    assert values(source)["gpu.0.power_w"] == 80.0


def test_each_amd_gpu_gets_its_own_number(sysfs: FakeSys) -> None:
    amd_gpu(sysfs, 2, {"power1_input": 10_000_000})
    amd_gpu(sysfs, 10, {"power1_input": 200_000_000})
    source = AmdGpuSource(sysfs.root)
    source.probe()

    reported = values(source)

    assert (reported["gpu.0.power_w"], reported["gpu.1.power_w"]) == (10.0, 200.0)


def test_a_machine_without_an_amd_gpu_has_no_amdgpu(sysfs: FakeSys) -> None:
    sysfs.hwmon(0, "coretemp", {"temp1_label": "Package id 0", "temp1_input": 50000})

    probe = AmdGpuSource(sysfs.root).probe()

    assert not probe.available
    assert probe.reason == f"no amdgpu GPU under {sysfs.root}/class/hwmon"
