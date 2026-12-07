import { describe, expect, test } from "vitest";
import { anomalySpans, powerMetrics, toChartPoints } from "./chart";

describe("powerMetrics", () => {
  test("lists the metrics measured in watts, CPU package power first", () => {
    const capabilities = {
      metrics: [
        { name: "gpu.0.power_w", unit: "W", source: "amdgpu" },
        { name: "cpu.util_pct", unit: "%", source: "psutil" },
        { name: "cpu.package.power_w", unit: "W", source: "powercap" },
      ],
    };
    expect(powerMetrics(capabilities)).toEqual(["cpu.package.power_w", "gpu.0.power_w"]);
  });
  test("a Node without a power Source has none", () => {
    const capabilities = { metrics: [{ name: "cpu.util_pct", unit: "%", source: "psutil" }] };
    expect(powerMetrics(capabilities)).toEqual([]);
  });
});

describe("toChartPoints", () => {
  test("raw Samples become timestamped values", () => {
    const points = [
      { time: "2026-12-07T14:00:00Z", value: 41.5 },
      { time: "2026-12-07T14:00:01Z", value: 43 },
    ];
    expect(toChartPoints(points)).toEqual([
      { t: 1796652000000, value: 41.5 },
      { t: 1796652001000, value: 43 },
    ]);
  });
  test("rollup buckets keep their min-max range for the band around the average", () => {
    const points = [{ time: "2026-12-07T14:00:00Z", value: 40, min: 31, max: 77, count: 60 }];
    expect(toChartPoints(points)).toEqual([{ t: 1796652000000, value: 40, range: [31, 77] }]);
  });
  test("a stretch with no Samples breaks the line instead of drawing across it", () => {
    const raw = [
      { time: "2026-12-07T14:00:00Z", value: 41.5 },
      { time: "2026-12-07T14:00:05Z", value: 43 }, // a few late Samples: still one line
      { time: "2026-12-07T14:05:00Z", value: 40 }, // 5 min silent: a break
    ];
    expect(toChartPoints(raw, "raw")).toEqual([
      { t: 1796652000000, value: 41.5 },
      { t: 1796652005000, value: 43 },
      { t: 1796652006000, value: null },
      { t: 1796652300000, value: 40 },
    ]);
    const minutes = [
      { time: "2026-12-07T14:00:00Z", value: 40, min: 39, max: 41, count: 60 },
      { time: "2026-12-07T14:01:00Z", value: 40, min: 39, max: 41, count: 60 },
      { time: "2026-12-07T14:03:00Z", value: 42, min: 41, max: 43, count: 60 }, // 14:02 missing
    ];
    expect(toChartPoints(minutes, "1m").map((p) => p.value)).toEqual([40, 40, null, 42]);
  });
});

describe("anomalySpans", () => {
  const window = { start: Date.parse("2026-12-07T13:00:00Z"), end: Date.parse("2026-12-07T14:00:00Z") };
  const anomaly = {
    id: "a1",
    node_id: "n1",
    metric: "cpu.package.power_w",
    start: "2026-12-07T13:20:00Z",
    end: "2026-12-07T13:25:00Z",
    peak_z: 4.2,
    peak_value: 118,
    baseline_mean: 40,
    baseline_std: 2,
    detector_version: "zscore-1",
  };

  test("shades the charted Node's Anomalies on the charted metric only", () => {
    const anomalies = [
      anomaly,
      { ...anomaly, id: "a2", node_id: "n2" },
      { ...anomaly, id: "a3", metric: "cpu.temp_c" },
    ];
    expect(anomalySpans(anomalies, "n1", "cpu.package.power_w", window)).toEqual([
      { id: "a1", x1: Date.parse("2026-12-07T13:20:00Z"), x2: Date.parse("2026-12-07T13:25:00Z"), ongoing: false },
    ]);
  });
  test("clips a span to the window, and runs an ongoing Anomaly to the window's end", () => {
    const anomalies = [
      { ...anomaly, id: "early", start: "2026-12-07T12:50:00Z", end: "2026-12-07T13:05:00Z" },
      { ...anomaly, id: "ongoing", start: "2026-12-07T13:58:00Z", end: null },
    ];
    expect(anomalySpans(anomalies, "n1", "cpu.package.power_w", window)).toEqual([
      { id: "early", x1: window.start, x2: Date.parse("2026-12-07T13:05:00Z"), ongoing: false },
      { id: "ongoing", x1: Date.parse("2026-12-07T13:58:00Z"), x2: window.end, ongoing: true },
    ]);
  });
  test("drops Anomalies wholly outside the window", () => {
    const before = { ...anomaly, start: "2026-12-07T12:00:00Z", end: "2026-12-07T12:10:00Z" };
    expect(anomalySpans([before], "n1", "cpu.package.power_w", window)).toEqual([]);
  });
});
