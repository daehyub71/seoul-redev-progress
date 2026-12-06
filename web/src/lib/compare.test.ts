import { beforeEach, describe, expect, it } from "vitest";

import {
  addId,
  COMPARE_KEY,
  compareHref,
  compareRows,
  findZoneByQuery,
  MAX_COMPARE,
  parseIds,
  readStoredIds,
  removeId,
  writeStoredIds,
  zoneLabel,
} from "./compare";
import type { Kind, Stage, Zone } from "./types";

function zone(id: string, name: string, over: Partial<Zone> = {}): Zone {
  return {
    id, name, sgg: "동작구", kind: "redev" as Kind, smallType: null, stage: "designated" as Stage, center: { lat: 37.5, lng: 126.9 },
    geo: "boundary", hasBoundary: true, bizType: "주택정비형", lot: null, road: null,
    households: 3204, householdsSale: null, householdsRental: null, existingHouseholds: 2572,
    dates: { zone_first: "2025-04-03", association: "2025-06-05" }, update: null, newZone: null, drawn: null, liveBoundary: null,
    trades: {
      count24m: 295,
      periods: {},
      landPpp: {
        new10: { median: 6466, n: 88 }, mid11_30: null, old31: null,
        detached: { median: 2838, n: 83, dongs: ["상도동"] },
      },
      latest: { amount: 90000, date: "2026-11-16" },
    },
    nearSubway: { name: "신대방삼거리", line: "7", distM: 770 },
    nearRail: null,
    nearRailLine: { name: "GTX-E", line: "GTX-E", tier: 3, distM: 690 },
    stationsNear: [], onbidInside: 0, onbid500m: 0, ...over,
  };
}

describe("parseIds — 주소창의 ids", () => {
  it("쉼표로 나누고 빈 값 · 중복 · 다섯 번째 이상은 뺀다", () => {
    expect(parseIds("?ids=a,b,,a,c,d,e")).toEqual(["a", "b", "c", "d"]);
  });
  it("ids 가 없으면 빈 배열", () => {
    expect(parseIds("")).toEqual([]);
    expect(parseIds("?zone=x")).toEqual([]);
  });
});

describe("addId · removeId — 최대 4곳", () => {
  it("추가는 뒤에 붙이고 같은 것은 무시, 4곳이 차면 무시", () => {
    expect(addId(["a"], "b")).toEqual(["a", "b"]);
    expect(addId(["a"], "a")).toEqual(["a"]);
    expect(addId(["a", "b", "c", "d"], "e")).toEqual(["a", "b", "c", "d"]);
    expect(MAX_COMPARE).toBe(4);
  });
  it("빼기", () => {
    expect(removeId(["a", "b"], "a")).toEqual(["b"]);
    expect(removeId(["a"], "z")).toEqual(["a"]);
  });
});

describe("compareHref — 주소창에 남기기", () => {
  it("비었으면 /compare/ 만, 있으면 ?ids=", () => {
    expect(compareHref([])).toBe("/compare/");
    expect(compareHref(["a", "b"])).toBe("/compare/?ids=a,b");
  });
  it("id 의 & 와 , 는 인코딩하고, 읽을 때 되돌린다", () => {
    const href = compareHref(["a&b", "c,d"]);
    expect(href).toBe("/compare/?ids=a%26b,c%2Cd");
    expect(parseIds(href.slice(href.indexOf("?")))).toEqual(["a&b", "c,d"]);
  });
});

describe("저장소 (localStorage)", () => {
  beforeEach(() => window.localStorage.clear());
  it("키는 redev-compare, 쓰고 읽기", () => {
    expect(COMPARE_KEY).toBe("redev-compare");
    writeStoredIds(["a", "b"]);
    expect(readStoredIds()).toEqual(["a", "b"]);
  });
  it("깨진 값은 빈 배열, 다섯 개 이상은 4개로", () => {
    window.localStorage.setItem(COMPARE_KEY, "{not json");
    expect(readStoredIds()).toEqual([]);
    window.localStorage.setItem(COMPARE_KEY, JSON.stringify(["a", "b", "c", "d", "e"]));
    expect(readStoredIds()).toEqual(["a", "b", "c", "d"]);
  });
});

describe("findZoneByQuery — 목록에서 고르기", () => {
  const zones = [zone("1", "상도15"), zone("2", "상도14"), zone("3", "상도14", { sgg: "관악구" })];
  it("「이름 · 구」 라벨로 찾고, 이름만 있으면 유일할 때만", () => {
    expect(zoneLabel(zones[0])).toBe("상도15 · 동작구");
    expect(findZoneByQuery(zones, "상도15 · 동작구")?.id).toBe("1");
    expect(findZoneByQuery(zones, "상도14")).toBeNull();
    expect(findZoneByQuery(zones, "상도14 · 관악구")?.id).toBe("3");
    expect(findZoneByQuery(zones, "없는곳")).toBeNull();
  });
});

describe("compareRows — 비교 표", () => {
  it("행 순서와 값", () => {
    const rows = compareRows([zone("1", "상도15"), zone("2", "노량진1", { trades: null, households: null, nearSubway: null, nearRailLine: null })]);
    expect(rows.map((r) => r.key)).toEqual([
      "stage", "planned", "existing", "designated", "association", "project", "disposal",
      "new10", "mid11_30", "old31", "detached", "count24m", "latest", "subway", "rail",
    ]);
    const get = (key: string) => rows.find((r) => r.key === key)!;
    expect(get("planned").cells.map((c) => c.text)).toEqual(["3,204", "—"]);
    expect(get("stage").cells[0]).toMatchObject({ text: "재개발", badge: "구역 지정", group: 1 });
    expect(get("designated").cells[0].text).toBe("2025-04-03");
    expect(get("project").cells[0].text).toBe("—");
    expect(get("new10").cells.map((c) => c.text)).toEqual(["6,466만", "—"]);
    expect(get("detached").cells[0].text).toBe("2,838만");
    expect(get("count24m").cells.map((c) => c.text)).toEqual(["295건", "—"]);
    expect(get("latest").cells[0].text).toBe("2026-11-16 · 9.00억");
    expect(get("subway").cells[0].text).toBe("신대방삼거리 770m");
    expect(get("rail").cells[0].text).toBe("GTX-E 690m");
  });
  it("구역 지정 날짜는 zone_first 를 designated 보다 먼저 쓴다 (타임라인과 같다)", () => {
    const rows = compareRows([zone("1", "상도15", { dates: { designated: "2026-01-01", zone_first: "2025-04-03" } })]);
    expect(rows.find((r) => r.key === "designated")?.cells[0].text).toBe("2025-04-03");
  });
});
