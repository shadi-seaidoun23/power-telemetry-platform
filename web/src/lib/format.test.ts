import { describe, expect, test } from "vitest";
import { formatDuration, formatLastSeen, formatValue, summarizeCapabilities } from "./format";

const NOW = Date.parse("2026-12-07T14:00:00Z");

describe("formatLastSeen", () => {
  test("a Node that never sent anything was never seen", () => {
    expect(formatLastSeen(null, NOW)).toBe("never");
  });
  test("seconds ago", () => {
    expect(formatLastSeen("2026-12-07T13:59:48Z", NOW)).toBe("12 s ago");
  });
  test("minutes, hours and days ago, rounded down", () => {
    expect([
      formatLastSeen("2026-12-07T13:55:30Z", NOW),
      formatLastSeen("2026-12-07T10:59:00Z", NOW),
      formatLastSeen("2026-12-05T13:00:00Z", NOW),
    ]).toEqual(["4 min ago", "3 h ago", "2 d ago"]);
  });
  test("a clock slightly ahead of ours reads as just seen, not negative", () => {
    expect(formatLastSeen("2026-12-07T14:00:02Z", NOW)).toBe("0 s ago");
  });
});

const desktop = {
  metrics: [
    { name: "cpu.package.power_w", unit: "W", source: "powercap" },
    { name: "cpu.util_pct", unit: "%", source: "psutil" },
    { name: "cpu.temp_c", unit: "°C", source: "hwmon" },
    { name: "cpu.core_temp_c", unit: "°C", source: "hwmon" },
  ],
};

describe("summarizeCapabilities", () => {
  test("counts metrics and names each Source once, alphabetically", () => {
    expect(summarizeCapabilities(desktop)).toBe("4 metrics from hwmon, powercap, psutil");
  });
  test("one metric", () => {
    expect(summarizeCapabilities({ metrics: [desktop.metrics[0]] })).toBe("1 metric from powercap");
  });
  test("a Node with no Capabilities", () => {
    expect(summarizeCapabilities({ metrics: [] })).toBe("no metrics");
  });
});

describe("formatDuration", () => {
  test("an Anomaly that has ended shows how long it lasted", () => {
    expect([
      formatDuration("2026-12-07T13:20:00Z", "2026-12-07T13:20:45Z"),
      formatDuration("2026-12-07T13:20:00Z", "2026-12-07T13:25:00Z"),
      formatDuration("2026-12-07T11:00:00Z", "2026-12-07T13:30:00Z"),
    ]).toEqual(["45 s", "5 min", "2 h 30 min"]);
  });
  test("an Anomaly without an end is ongoing, with how long it has run so far", () => {
    const now = Date.parse("2026-12-07T13:24:10Z");
    expect(formatDuration("2026-12-07T13:20:00Z", null, now)).toBe("ongoing, 4 min so far");
  });
});

describe("formatValue", () => {
  test("whole units from 100 up, one decimal below", () => {
    expect([formatValue(118.4, "W"), formatValue(41.26, "W"), formatValue(3.04, "W")]).toEqual([
      "118 W",
      "41.3 W",
      "3.0 W",
    ]);
  });
  test("a percentage sits against its number; an unknown unit is left out", () => {
    expect([formatValue(87.25, "%"), formatValue(12, null)]).toEqual(["87.3%", "12.0"]);
  });
});
