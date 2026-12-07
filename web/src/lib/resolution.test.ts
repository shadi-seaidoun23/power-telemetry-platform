import { describe, expect, test } from "vitest";
import { coarserThan, pickResolution } from "./resolution";

const MIN = 60_000;
const HOUR = 60 * MIN;

describe("pickResolution", () => {
  test("a 15-minute range is served raw", () => {
    expect(pickResolution(15 * MIN)).toBe("raw");
  });
  test("a 1-hour range uses 1-minute rollups", () => {
    expect(pickResolution(HOUR)).toBe("1m");
  });
  test("a 24-hour range still uses 1-minute rollups", () => {
    expect(pickResolution(24 * HOUR)).toBe("1m");
  });
  test("a 7-day range uses 1-hour rollups", () => {
    expect(pickResolution(7 * 24 * HOUR)).toBe("1h");
  });
});

describe("coarserThan", () => {
  test("after raw comes 1m, after 1m comes 1h", () => {
    expect([coarserThan("raw"), coarserThan("1m")]).toEqual(["1m", "1h"]);
  });
  test("nothing is coarser than 1h", () => {
    expect(coarserThan("1h")).toBeNull();
  });
});
