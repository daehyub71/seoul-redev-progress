import { describe, expect, it } from "vitest";

import type { Zone } from "./types";
import {
  edgePlacements,
  haversineM,
  lineRefs,
  octilinearPath,
  parallelOffset,
  stationLabelRule,
  stationsOfLine,
  truncateName,
  zonesNearStation,
  zoomAt,
  type MetroData,
  type MetroStation,
} from "./metro";

/** 테스트용 구역 최소 필드 */
function zone(id: string, lat: number, lng: number, stage: Zone["stage"]): Zone {
  return { id, name: `구역${id}`, sgg: "마포구", kind: "redev", stage, center: { lat, lng } } as unknown as Zone;
}

const station: MetroStation = { id: "s0", name: "노량진", lat: 37.5, lng: 126.94, x: 0, y: 0, lines: ["1"] };

describe("octilinearPath", () => {
  it("draws a horizontal edge as one straight segment", () => {
    expect(octilinearPath({ x: 0, y: 0 }, { x: 100, y: 0 })).toBe("M0 0 L100 0");
  });

  it("goes diagonally first then straight for the rest", () => {
    expect(octilinearPath({ x: 0, y: 0 }, { x: 50, y: 100 })).toBe("M0 0 L50 50 L50 100");
  });

  it("shifts the whole path along the normal by the offset", () => {
    expect(octilinearPath({ x: 0, y: 0 }, { x: 100, y: 0 }, 6)).toBe("M0 6 L100 6");
  });
});

describe("parallelOffset", () => {
  it("centres parallel lines around the edge", () => {
    expect(parallelOffset(0, 1)).toBe(0);
    expect(parallelOffset(0, 2)).toBe(-3);
    expect(parallelOffset(1, 2)).toBe(3);
    expect(parallelOffset(0, 3)).toBe(-6);
    expect(parallelOffset(1, 3)).toBe(0);
  });
});

describe("haversineM", () => {
  it("is zero for the same point", () => {
    expect(haversineM({ lat: 37.5, lng: 127 }, { lat: 37.5, lng: 127 })).toBe(0);
  });

  it("gives about 111 km per degree of latitude", () => {
    const d = haversineM({ lat: 37, lng: 127 }, { lat: 38, lng: 127 });
    expect(d).toBeGreaterThan(111000);
    expect(d).toBeLessThan(111400);
  });
});

describe("zonesNearStation", () => {
  it("keeps zones inside the radius, higher stage group first, then nearer", () => {
    const near = zone("near", 37.5, 126.94, "planned"); // 0m, group 0
    const farLate = zone("far-late", 37.5045, 126.94, "construction"); // ~500m, group 4
    const nearLate = zone("near-late", 37.5005, 126.94, "disposal"); // ~55m, group 3
    const outside = zone("outside", 37.52, 126.94, "construction"); // ~2.2km
    const result = zonesNearStation(station, [near, farLate, nearLate, outside], 900);
    expect(result.map((r) => r.zone.id)).toEqual(["far-late", "near-late", "near"]);
    expect(result[1].distM).toBeLessThan(100);
  });

  it("정렬 단계 묶음은 확인된 변경(effectiveStage)을 따른다", () => {
    // 확인된 변경으로 designated(묶음 1)가 된 selected(묶음 0) 구역은 같은 거리의 planned 보다 앞에 온다
    const planned = zone("planned", 37.5, 126.94, "planned"); // 0m, 묶음 0
    const updated = {
      ...zone("updated", 37.5005, 126.94, "selected"), // ~55m
      update: { stage: "designated", date: "2026-11-19", sourceUrl: "https://example.test/a", checkedOn: "2026-12-04" },
    } as unknown as Zone;
    const result = zonesNearStation(station, [planned, updated], 900);
    expect(result.map((r) => r.zone.id)).toEqual(["updated", "planned"]);
  });

  it("returns nothing when no zone is in the radius", () => {
    const outside = zone("x", 37.6, 126.94, "planned");
    expect(zonesNearStation(station, [outside], 500)).toEqual([]);
  });
});

describe("truncateName", () => {
  it("cuts long names to the limit with an ellipsis", () => {
    expect(truncateName("반포주공1단지(신반포)", 8)).toBe("반포주공1단지(…");
    expect(truncateName("봉천14", 8)).toBe("봉천14");
  });
});

/** 작은 노선도: A-B-C 직선, B-D 가지, 2호선은 고리 A-B-C-E-A */
const sample: MetroData = {
  grid: 30,
  width: 300,
  height: 300,
  stations: [
    { id: "A", name: "가", lat: 0, lng: 0, x: 0, y: 0, lines: ["2"] },
    { id: "B", name: "나", lat: 0, lng: 0, x: 60, y: 0, lines: ["2", "1"] },
    { id: "C", name: "다", lat: 0, lng: 0, x: 120, y: 0, lines: ["2"] },
    { id: "D", name: "라", lat: 0, lng: 0, x: 60, y: 60, lines: ["1"] },
    { id: "E", name: "마", lat: 0, lng: 0, x: 120, y: 60, lines: ["2"] },
  ],
  lines: [
    { ref: "2", name: "2호선", colour: "#00A23F", edges: [["A", "B"], ["B", "C"], ["C", "E"], ["E", "A"]] },
    { ref: "1", name: "1호선", colour: "#004A85", edges: [["B", "D"]] },
  ],
};

describe("stationsOfLine", () => {
  it("walks from an end station in edge order", () => {
    expect(stationsOfLine(sample, "2").map((s) => s.id)).toEqual(["A", "B", "C", "E"]);
  });

  it("lists branch stations after the main walk for line 1", () => {
    expect(stationsOfLine(sample, "1").map((s) => s.id)).toEqual(["B", "D"]);
  });
});

describe("lineRefs", () => {
  it("returns only refs that appear on stations, in line order", () => {
    expect(lineRefs(sample)).toEqual(["2", "1"]);
  });
});

describe("edgePlacements", () => {
  it("offsets lines that share one edge", () => {
    const shared: MetroData = {
      ...sample,
      lines: [
        { ref: "2", name: "2", colour: "#0f0", edges: [["A", "B"]] },
        { ref: "1", name: "1", colour: "#00f", edges: [["B", "A"]] },
      ],
    };
    const placed = edgePlacements(shared);
    expect(placed.map((p) => [p.ref, p.offset])).toEqual([
      ["2", -3],
      ["1", 3],
    ]);
    expect(placed[0].from).toEqual({ x: 0, y: 0 });
    expect(placed[0].to).toEqual({ x: 60, y: 0 });
  });
});

describe("zoomAt", () => {
  it("keeps the world point under the cursor fixed", () => {
    const view = zoomAt({ scale: 1, x: 0, y: 0 }, 2, 100, 50);
    expect(view.scale).toBe(2);
    // 커서 아래 세계 좌표 (100,50) 가 그대로 커서 자리에 남아야 한다
    expect(100 * view.scale + view.x).toBe(100);
    expect(50 * view.scale + view.y).toBe(50);
  });

  it("clamps the scale", () => {
    expect(zoomAt({ scale: 2.5, x: 0, y: 0 }, 2, 0, 0).scale).toBe(2.5);
    expect(zoomAt({ scale: 0.3, x: 0, y: 0 }, 0.5, 0, 0).scale).toBe(0.3);
  });
});

describe("stationLabelRule", () => {
  it("always shows the selected station with up to 3 tags", () => {
    expect(stationLabelRule({ isSelected: true, isInterchange: false, scale: 0.5, zoneCount: 5 })).toEqual({
      showName: true,
      tagCount: 3,
      showCount: true,
    });
  });

  it("shows other stations' tags only from scale 2", () => {
    expect(stationLabelRule({ isSelected: false, isInterchange: false, scale: 1.9, zoneCount: 5 }).tagCount).toBe(0);
    expect(stationLabelRule({ isSelected: false, isInterchange: false, scale: 2, zoneCount: 2 }).tagCount).toBe(2);
  });

  it("hides plain station names below scale 1 but keeps interchanges", () => {
    expect(stationLabelRule({ isSelected: false, isInterchange: false, scale: 0.8, zoneCount: 1 }).showName).toBe(false);
    expect(stationLabelRule({ isSelected: false, isInterchange: true, scale: 0.8, zoneCount: 1 }).showName).toBe(true);
  });

  it("shows the zone count next to the name when there are zones", () => {
    expect(stationLabelRule({ isSelected: false, isInterchange: false, scale: 1.2, zoneCount: 0 }).showCount).toBe(false);
    expect(stationLabelRule({ isSelected: false, isInterchange: false, scale: 1.2, zoneCount: 4 }).showCount).toBe(true);
  });
});
