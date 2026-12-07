import { expect, test } from "vitest";
import { recentAnomalies } from "./anomalies";

const base = {
  node_id: "n1",
  metric: "cpu.package.power_w",
  end: null,
  peak_z: 4,
  peak_value: 100,
  baseline_mean: 40,
  baseline_std: 2,
  detector_version: "zscore-1",
};

test("lists the latest-starting Anomalies first, up to the limit", () => {
  const anomalies = [
    { ...base, id: "old", start: "2026-12-07T13:00:00Z" },
    { ...base, id: "newest", start: "2026-12-07T13:40:00Z" },
    { ...base, id: "middle", start: "2026-12-07T13:20:00Z" },
  ];
  expect(recentAnomalies(anomalies, 2).map((a) => a.id)).toEqual(["newest", "middle"]);
});
