import { describe, expect, it } from "vitest";
import { areaProblem, availableDays, bboxSizeKm, countByStatus, positionsAt, shiftDay } from "./geo";
import type { DetectionProps, Scene } from "./types";

describe("area checks", () => {
  it("measures boxes in km at their latitude", () => {
    const { widthKm, heightKm } = bboxSizeKm([7.95, 55.3, 8.45, 55.6]);
    expect(widthKm).toBeCloseTo(31.5, 0);
    expect(heightKm).toBeCloseTo(33.2, 0);
  });
  it("rejects invalid and oversized areas", () => {
    expect(areaProblem([8, 55, 7, 56])).toMatch(/valid/);
    expect(areaProblem([100, 10, 101, 11])).toMatch(/at most 60 km/);
    expect(areaProblem([110.2, 18.2, 110.7, 18.6])).toBeNull();
  });
});

describe("AIS at the overpass", () => {
  it("keeps each vessel's report nearest the overpass, within 30 minutes", () => {
    const t = 1_000_000;
    const out = positionsAt(
      [
        { mmsi: 1, t: t - 600, lon: 0, lat: 0 },
        { mmsi: 1, t: t + 30, lon: 1, lat: 1 },
        { mmsi: 2, t: t - 4000, lon: 2, lat: 2 },
      ],
      t,
    );
    expect(out).toEqual([{ mmsi: 1, t: t + 30, lon: 1, lat: 1 }]);
  });
});

describe("counts and days", () => {
  const d = (status: DetectionProps["status"], queue: DetectionProps["queue"]) =>
    ({ status, queue }) as DetectionProps;
  it("counts the budget queue as a subset of the high-recall queue", () => {
    const list = [d("matched", "budget"), d("unmatched", "high_recall"), d("insufficient", "budget")];
    expect(countByStatus(list, "budget")).toEqual({ matched: 1, unmatched: 0, fixed_structure: 0, insufficient: 1 });
    expect(countByStatus(list, "high_recall").unmatched).toBe(1);
  });
  it("lists days with detectable imagery and shifts dates in UTC", () => {
    const s = (start: string, detectable: boolean) => ({ start_utc: start, detectable }) as Scene;
    expect(availableDays([s("2019-03-18T10:48:13Z", true), s("2019-03-20T10:00:00Z", false)])).toEqual(["2019-03-18"]);
    expect(shiftDay("2020-02-28", 2)).toBe("2020-03-01");
    expect(shiftDay("2019-01-01", -1)).toBe("2018-12-31");
  });
});
