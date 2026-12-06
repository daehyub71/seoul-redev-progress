import { describe, expect, it } from "vitest";

import {
  DEFAULT_MAP_FILTER,
  type LayerKey,
  applyMapFilter,
  applySmallFilter,
  matchesPpp,
  searchText,
  parseMapQuery,
  sortZones,
  toMapQuery,
} from "./filter";
import type { Stage, Zone } from "./types";

/** 테스트용 구역 만들기 — 필요한 필드만 바꾼다. */
function zone(over: Partial<Zone> & { id: string }): Zone {
  return {
    name: "테스트구역",
    sgg: "동작구",
    kind: "redev",
    smallType: null,
    stage: "planned" as Stage,
    center: { lat: 37.5, lng: 126.99 },
    geo: "boundary",
    hasBoundary: true,
    bizType: null,
    lot: null,
    road: null,
    households: null,
    householdsSale: null,
    householdsRental: null,
    existingHouseholds: null,
    dates: {},
    update: null,
    newZone: null, drawn: null, liveBoundary: null,
    trades: null,
    nearSubway: null,
    stationsNear: [],
    nearRail: null,
    nearRailLine: null,
    onbidInside: 0,
    onbid500m: 0,
    ...over,
  };
}

/** 평당가(만원) 중앙값을 가진 거래 요약 */
function ppp(median: number): NonNullable<Zone["trades"]> {
  return {
    count24m: 10,
    landPpp: { new10: null, mid11_30: null, old31: { median, n: 5 }, detached: null },
    latest: null,
    periods: {},
  };
}

describe("parseMapQuery · toMapQuery — 주소창 쿼리", () => {
  it("빈 쿼리는 기본 상태다", () => {
    expect(parseMapQuery("")).toEqual(DEFAULT_MAP_FILTER);
    expect(toMapQuery(DEFAULT_MAP_FILTER)).toBe("");
  });

  it("값을 읽고 다시 쓰면 같은 뜻이 된다", () => {
    const f = parseMapQuery("?k=redev,rebuild&g=0,2&p=3&q=상도&zone=abc&layers=subway,rail&s=ppp");
    expect(f.kinds).toEqual(["redev", "rebuild"]);
    expect(f.groups).toEqual([0, 2]);
    expect(f.pppBand).toBe(3);
    expect(f.q).toBe("상도");
    expect(f.zone).toBe("abc");
    expect(f.layers).toEqual(["subway", "rail"]);
    expect(f.sort).toBe("ppp");
    expect(parseMapQuery(toMapQuery(f))).toEqual(f);
  });

  it("기본값과 같은 항목은 쿼리에 쓰지 않는다", () => {
    expect(toMapQuery({ ...DEFAULT_MAP_FILTER, kinds: ["redev"] })).toBe("k=redev");
    expect(toMapQuery({ ...DEFAULT_MAP_FILTER, layers: [] })).toBe("layers=");
  });

  it("모르는 값은 버리고, layers 가 없으면 지하철만 켠다", () => {
    const f = parseMapQuery("?k=foo,redev&g=9,1&p=7&layers=zzz");
    expect(f.kinds).toEqual(["redev"]);
    expect(f.groups).toEqual([1]);
    expect(f.pppBand).toBe(0);
    expect(f.layers).toEqual([]);
    expect(parseMapQuery("?q=x").layers).toEqual(["subway"]);
  });
});

describe("matchesPpp — 대지 평당가 구간 (만원)", () => {
  const z5000 = zone({ id: "a", trades: ppp(5000) });
  it("전체는 평당가가 없어도 통과", () => {
    expect(matchesPpp(zone({ id: "n" }), 0)).toBe(true);
  });
  it("평당가가 없으면 구간 필터에서 빠진다", () => {
    expect(matchesPpp(zone({ id: "n" }), 1)).toBe(false);
  });
  it("경계값은 아래 구간 · 위 구간 어느 쪽에 드는지 정한다 (하한 포함)", () => {
    expect(matchesPpp(z5000, 1)).toBe(false); // ~5천만: 5000 미만
    expect(matchesPpp(z5000, 2)).toBe(true); // 5천만~1억
    expect(matchesPpp(zone({ id: "b", trades: ppp(15000) }), 4)).toBe(true); // 1.5억~
    expect(matchesPpp(zone({ id: "c", trades: ppp(14999) }), 3)).toBe(true); // 1억~1.5억
  });
});

describe("applyMapFilter — 유형 · 단계 · 평당가 · 글자", () => {
  const zones = [
    zone({ id: "1", name: "상도15", kind: "redev", stage: "design_review", trades: ppp(7088) }),
    zone({ id: "2", name: "노량진1", kind: "redev", stage: "disposal", trades: ppp(15900) }),
    zone({ id: "3", name: "반포주공", sgg: "서초구", kind: "rebuild", stage: "construction", nearSubway: { name: "구반포", line: "9호선", distM: 100 } }),
  ];

  it("기본 상태는 전부 통과", () => {
    expect(applyMapFilter(zones, DEFAULT_MAP_FILTER).map((z) => z.id)).toEqual(["1", "2", "3"]);
  });
  it("유형 · 단계 묶음으로 거른다", () => {
    expect(applyMapFilter(zones, { ...DEFAULT_MAP_FILTER, kinds: ["rebuild"] }).map((z) => z.id)).toEqual(["3"]);
    expect(applyMapFilter(zones, { ...DEFAULT_MAP_FILTER, groups: [3, 4] }).map((z) => z.id)).toEqual(["2", "3"]);
  });
  it("글자 검색은 이름 · 구 · 지번 · 가까운 역 이름을 대소문자 무시로 본다", () => {
    const q = (s: string) => applyMapFilter(zones, { ...DEFAULT_MAP_FILTER, q: s }).map((z) => z.id);
    expect(q("노량")).toEqual(["2"]);
    expect(q("서초")).toEqual(["3"]);
    expect(q("구반포")).toEqual(["3"]);
    expect(q("  ")).toEqual(["1", "2", "3"]);
  });
});

describe("searchText — 역 이름은 「역」 없이도 · 있어도 찾는다", () => {
  const z = zone({
    id: "st",
    name: "망원구역",
    nearSubway: { name: "망원", line: "6호선", distM: 120 },
    stationsNear: ["망원", "홍대입구"],
  });

  it("가까운 역 이름은 「역」 없이와 있을 때 둘 다 들어간다", () => {
    const hay = searchText(z);
    expect(hay).toContain("망원");
    expect(hay).toContain("망원역");
    expect(hay).toContain("홍대입구역");
  });
});

describe("applyMapFilter — 지하철역 검색 (F33)", () => {
  const zones = [
    zone({ id: "w", name: "망원A", nearSubway: { name: "망원", line: "6호선", distM: 120 }, stationsNear: ["망원"] }),
    zone({ id: "h", name: "연남B", nearSubway: { name: "홍대입구", line: "2호선", distM: 80 }, stationsNear: ["망원", "홍대입구"] }),
    zone({ id: "x", name: "상도C", nearSubway: { name: "상도", line: "7호선", distM: 300 }, stationsNear: ["상도"] }),
  ];
  const q = (s: string) => applyMapFilter(zones, { ...DEFAULT_MAP_FILTER, q: s }).map((z) => z.id);

  it("「망원역」 은 nearSubway 가 망원인 구역을 찾는다", () => {
    expect(q("망원역")).toEqual(["w", "h"]);
  });
  it("「홍대입구」 와 「홍대입구역」 은 stationsNear 에 든 구역을 찾는다", () => {
    expect(q("홍대입구")).toEqual(["h"]);
    expect(q("홍대입구역")).toEqual(["h"]);
  });
  it("stationsNear 에 없는 역 이름은 안 찾는다", () => {
    expect(q("합정역")).toEqual([]);
  });
});

describe("sortZones — 정렬", () => {
  const a = zone({ id: "a", stage: "construction", trades: { ...ppp(9000), count24m: 5 } });
  const b = zone({ id: "b", stage: "planned", trades: { ...ppp(4000), count24m: 50 } });
  const c = zone({ id: "c", stage: "disposal", trades: null });

  it("거래 많은 순", () => {
    expect(sortZones([a, b, c], "trades").map((z) => z.id)).toEqual(["b", "a", "c"]);
  });
  it("단계 늦은 순 (묶음 큰 쪽 먼저)", () => {
    expect(sortZones([a, b, c], "stage").map((z) => z.id)).toEqual(["a", "c", "b"]);
  });
  it("평당가 높은 순 (없으면 뒤)", () => {
    expect(sortZones([a, b, c], "ppp").map((z) => z.id)).toEqual(["a", "b", "c"]);
  });
});

describe("소규모 정비 레이어 (F32)", () => {
  const small = [
    zone({ id: "s1", name: "가로주택A", kind: "small", smallType: "garo", stage: "prep" }),
    zone({ id: "s2", name: "자율주택B", kind: "small", smallType: "jayul", stage: "association" }),
  ];

  it("레이어가 꺼져 있으면 검색과 상관없이 빈 목록 (기본 상태)", () => {
    expect(applySmallFilter(small, DEFAULT_MAP_FILTER)).toEqual([]);
    expect(applySmallFilter(small, { ...DEFAULT_MAP_FILTER, q: "가로" })).toEqual([]);
  });

  it("레이어를 켜면 글자 검색이 소규모 구역에도 적용된다", () => {
    const on = { ...DEFAULT_MAP_FILTER, layers: ["subway", "small"] as LayerKey[] };
    expect(applySmallFilter(small, on).map((z) => z.id)).toEqual(["s1", "s2"]);
    expect(applySmallFilter(small, { ...on, q: "자율" }).map((z) => z.id)).toEqual(["s2"]);
  });

  it("단계 묶음 필터는 추진 중(0묶음)을 거른다", () => {
    const on = { ...DEFAULT_MAP_FILTER, layers: ["small"] as LayerKey[], groups: [2 as const] };
    expect(applySmallFilter(small, on).map((z) => z.id)).toEqual(["s2"]);
  });

  it("쿼리 layers=small 을 읽고 쓴다", () => {
    expect(parseMapQuery("layers=subway,small").layers).toEqual(["subway", "small"]);
    expect(toMapQuery({ ...DEFAULT_MAP_FILTER, layers: ["subway", "small"] })).toBe("layers=subway%2Csmall");
  });
});

describe("centersBounds — 검색 결과에 지도 맞추기", () => {
  it("구역 중심들을 감싸는 범위, 없으면 null", async () => {
    const { centersBounds } = await import("./filter");
    const zs = [
      { center: { lat: 37.55, lng: 126.9 } },
      { center: { lat: 37.56, lng: 126.92 } },
    ] as unknown as Parameters<typeof centersBounds>[0];
    expect(centersBounds(zs)).toEqual([[37.55, 126.9], [37.56, 126.92]]);
    expect(centersBounds([])).toBeNull();
  });
});
