import { describe, expect, it } from "vitest";

import {
  buildLines,
  buildStations,
  buildSite,
  buildSubwayData,
  buildUnits,
  nearestSubway,
  stationsWithin,
  toItem,
  toOnbidUnits,
  toTradeSummary,
  type FeedItem,
  type RawItem,
  type RawZone,
  type RawTradesIndex,
  type SiteInputs,
} from "./prepare";

// 손으로 만든 작은 입력 — 실데이터가 아니다.
const linesJson = {
  lines: [
    { id: "dongbuk", name: "동북선", sections: [{ id: "dongbuk-1", stage: 5 }] },
    { id: "plan", name: "가상선", sections: [{ id: "plan-1", stage: 3 }, { id: "plan-2", stage: 7 }] },
  ],
};
const sectionsGeojson = {
  features: [
    { properties: { section_id: "dongbuk-1" }, geometry: { type: "MultiLineString", coordinates: [[[127.0, 37.6], [127.03, 37.61]]] } },
    { properties: { section_id: "plan-1" }, geometry: { type: "LineString", coordinates: [[126.7, 37.4], [126.71, 37.41]] } },
    { properties: { section_id: "plan-2" }, geometry: { type: "LineString", coordinates: [[126.8, 37.4], [126.81, 37.41]] } },
  ],
};

describe("buildLines — 개통 · 점 도형 제외, [lat,lng] 로 바꾼다", () => {
  it("구간 두 개만 남고 등급이 붙는다", () => {
    const lines = buildLines(linesJson, sectionsGeojson);
    expect(lines.map((l) => l.sectionId)).toEqual(["dongbuk-1", "plan-1"]);
    expect(lines[0]).toEqual({ sectionId: "dongbuk-1", line: "동북선", tier: 1, coords: [[[37.6, 127.0], [37.61, 127.03]]] });
    expect(lines[1].tier).toBe(2);
  });
});

describe("buildStations", () => {
  it("가장 가까운 구간 꼭짓점의 노선 · 등급", () => {
    const lines = buildLines(linesJson, sectionsGeojson);
    const st = buildStations([{ lat: 37.61, lon: 127.029, name: "미아사거리" }], lines);
    expect(st[0]).toEqual({ i: 0, name: "미아사거리(가칭)", line: "동북선", tier: 1, lat: 37.61, lng: 127.029 });
  });
});

describe("지하철 — 역 점 · 300m 안 노선 ref", () => {
  // 역 A 바로 옆(약 5m)에 노선 「2」, 역 B 는 노선에서 멀다 — 근처 역은 중심에서 가장 가까운 역
  const geo = {
    features: [
      { type: "Feature" as const, properties: { kind: "station", name: "A역" }, geometry: { type: "Point", coordinates: [127.0, 37.5] } },
      { type: "Feature" as const, properties: { kind: "station", name: "B역" }, geometry: { type: "Point", coordinates: [127.02, 37.5] } },
      { type: "Feature" as const, properties: { ref: "2", name: "2호선", colour: "#00A84D" }, geometry: { type: "MultiLineString", coordinates: [[[126.999, 37.50045], [127.001, 37.50045]]] } },
    ],
  };
  const data = buildSubwayData(geo);

  it("구역 중심에서 가장 가까운 역 · 역 근처 300m 안 노선", () => {
    // 중심은 A역 바로 북쪽 약 100m
    const near = nearestSubway({ lat: 37.5009, lng: 127.0 }, data);
    expect(near).toMatchObject({ name: "A역", line: "2" });
    expect(near!.distM).toBeGreaterThan(90);
    expect(near!.distM).toBeLessThan(120);
  });
  it("노선이 300m 밖이면 노선은 빈 문자열", () => {
    const near = nearestSubway({ lat: 37.5, lng: 127.02 }, data);
    expect(near).toMatchObject({ name: "B역", line: "" });
  });
  it("역이 없으면 null", () => expect(nearestSubway({ lat: 37.5, lng: 127.0 }, buildSubwayData({ features: [] }))).toBeNull());
});

describe("toTradeSummary — trades_index 한 구역", () => {
  it("snake_case → camelCase, 단독은 동 목록 포함", () => {
    const s = toTradeSummary({
      count_24m: 56,
      land_ppp: {
        detached: { median: 2347, n: 183, dongs: ["미아동"] },
        mid11_30: { median: 2940, n: 12 },
        new10: { median: 3482, n: 40 },
        old31: null,
      },
      latest: { amount: 35500, date: "2026-11-13" },
    });
    expect(s).toEqual({
      count24m: 56,
      landPpp: {
        new10: { median: 3482, n: 40 },
        mid11_30: { median: 2940, n: 12 },
        old31: null,
        detached: { median: 2347, n: 183, dongs: ["미아동"] },
      },
      latest: { amount: 35500, date: "2026-11-13" },
      periods: {},
    });
  });
  it("land_ppp 가 null 이면 밴드는 모두 null", () => {
    const s = toTradeSummary({ count_24m: 0, land_ppp: null, latest: null });
    expect(s.landPpp).toEqual({ new10: null, mid11_30: null, old31: null, detached: null });
  });
  it("periods(36 · 60 · 120) 는 count · landPpp 로 옮긴다", () => {
    const s = toTradeSummary({
      count_24m: 2,
      land_ppp: null,
      latest: null,
      periods: {
        "36": {
          count: 30,
          land_ppp: { new10: { median: 3000, n: 6 }, mid11_30: null, old31: null, detached: null },
        },
      },
    });
    expect(s.periods).toEqual({
      "36": {
        count: 30,
        landPpp: { new10: { median: 3000, n: 6 }, mid11_30: null, old31: null, detached: null },
      },
    });
  });
});

describe("toItem — 제목의 「불일치」는 conflict", () => {
  const raw: RawItem = {
    id: "x1", zone_id: "z1", type: "news", title: "A — 정비구역 지정 고시", publisher: "p", published: null,
    url: "u", verdict: "pending", claim: "c", primary_url: null, checked_on: "2026-12-04",
  };
  it("평범한 제목은 원래 판정", () => expect(toItem(raw)).toMatchObject({ zoneId: "z1", verdict: "pending", primaryUrl: null, checkedOn: "2026-12-04" }));
  it("「불일치」 제목은 conflict", () => expect(toItem({ ...raw, title: "B — 단계 불일치", verdict: "confirmed" }).verdict).toBe("conflict"));
});

const feedRow = (over: Partial<FeedItem>): FeedItem => ({
  id: "1:1", nm: "n", sd: "서울특별시", sgg: "성북구", lat: 37.6, lng: 127.0, geo: "building", use: "토지", prpt: "p",
  fail: 0, stat: "s", pv: false, url: "u", seen: "2026-12-03", ...over,
});

describe("toOnbidUnits — 서울 · building/approx · 마지막 회차", () => {
  const feed: FeedItem[] = [
    feedRow({ id: "1:1", min: 900, rate: 0.9, be: "2026-12-10T10:00:00+09:00", url: "u-late" }),
    feedRow({ id: "1:0", min: 1000, rate: 1, be: "2026-12-03T10:00:00+09:00", url: "u-early" }),
    feedRow({ id: "2:1", sd: "경기도", lat: 37.2 }),
    feedRow({ id: "3:1", geo: "none" }),
    feedRow({ id: "4:1", geo: "approx", lat: 37.5 }),
  ];
  it("서울이고 좌표가 있는 물건만, 마지막 회차 값", () => {
    const out = toOnbidUnits(feed);
    expect(out.map((u) => u.uid)).toEqual(["1", "4"]);
    expect(out[0]).toEqual({ uid: "1", nm: "n", use: "토지", lat: 37.6, lng: 127.0, min: 900, rate: 0.9, url: "u-late" });
  });
  it("마지막 회차에 최저가가 없으면 null", () => {
    const out = toOnbidUnits([feedRow({ id: "9:1", min: undefined })]);
    expect(out[0].min).toBeNull();
    expect(out[0].rate).toBeNull();
  });
});

describe("buildUnits — 물건 묶기 (역 없음)", () => {
  it("회차를 물건관리번호로 묶는다", () => {
    const out = buildUnits([feedRow({ id: "5:1" }), feedRow({ id: "5:2" }), feedRow({ id: "6:1" })]);
    expect(out.map((u) => [u.uid, u.rounds.length])).toEqual([["5", 2], ["6", 1]]);
  });
});

describe("stationsWithin — 반경 안 역 이름 · 가까운 순 · 중복 제거", () => {
  // 중심(37.5, 127.0) 기준 대략 0m · 약 111m · 약 333m · 약 2.2km 거리의 역들
  const geo = {
    features: [
      { type: "Feature" as const, properties: { kind: "station", name: "가역" }, geometry: { type: "Point", coordinates: [127.0, 37.5] } },
      { type: "Feature" as const, properties: { kind: "station", name: "나역" }, geometry: { type: "Point", coordinates: [127.0012, 37.5] } },
      { type: "Feature" as const, properties: { kind: "station", name: "다역" }, geometry: { type: "Point", coordinates: [127.003, 37.5] } },
      { type: "Feature" as const, properties: { kind: "station", name: "먼역" }, geometry: { type: "Point", coordinates: [127.02, 37.5] } },
      // 같은 이름의 다른 승강장(환승역 등) — 한 번만 나와야 한다
      { type: "Feature" as const, properties: { kind: "station", name: "가역" }, geometry: { type: "Point", coordinates: [127.0005, 37.5] } },
    ],
  };
  const data = buildSubwayData(geo);
  const center = { lat: 37.5, lng: 127.0 };

  it("반경 안 역만 가까운 순으로 돌려준다 (반경 밖 제외)", () => {
    expect(stationsWithin(center, data, 500)).toEqual(["가역", "나역", "다역"]);
  });
  it("같은 이름은 가장 가까운 한 번만 넣는다", () => {
    expect(stationsWithin(center, data, 500).filter((n) => n === "가역")).toHaveLength(1);
  });
  it("반경 안 역이 없으면 빈 목록", () => {
    expect(stationsWithin({ lat: 36.0, lng: 120.0 }, data, 1000)).toEqual([]);
  });
});

describe("buildSite — 원격 자료가 없을 때도 조립된다", () => {
  const zone: RawZone = {
    id: "z1", name: "테스트구역", sgg: "성북구", kind: "redev", stage: "selected", center: { lat: 37.6, lng: 127.0 }, geo: "boundary",
    update: null,
  };
  const trades: RawTradesIndex = { as_of: "2026-12-03", zones: { z1: { count_24m: 3, land_ppp: null, latest: null } } };
  const input: SiteInputs = {
    builtAt: "2026-12-05T00:00:00Z",
    zones: { official_as_of: "2026-06-30", zones: [zone] },
    geojson: { features: [{ properties: { id: "z1" }, geometry: { type: "Polygon", coordinates: [[[126.99, 37.59], [127.01, 37.59], [127.01, 37.61], [126.99, 37.61], [126.99, 37.59]]] } }] },
    tradesIndex: trades,
    items: { items: [] },
    subway: { features: [] },
    rail: null,
    onbidFeed: null,
    sources: { rail: { ok: false, note: "테스트" }, onbid: { ok: false, note: "테스트" } },
  };

  it("철도 · 공매가 없으면 null, 구역 값은 0 · null", () => {
    const site = buildSite(input);
    expect(site.railLines).toBeNull();
    expect(site.railStations).toBeNull();
    expect(site.onbid).toBeNull();
    expect(site.tradesAsOf).toBe("2026-12-03");
    const z = site.zones[0];
    expect(z).toMatchObject({ hasBoundary: true, onbidInside: 0, onbid500m: 0, nearRail: null, nearSubway: null, dates: {}, update: null });
    expect(z.trades?.count24m).toBe(3);
  });
});

describe("buildSite — 소규모 정비 (F32)", () => {
  const big: RawZone = {
    id: "z1", name: "큰구역", sgg: "성북구", kind: "redev", stage: "selected", center: { lat: 37.6, lng: 127.0 }, geo: "boundary", update: null,
  };
  const small: RawZone = {
    id: "s123", name: "가상소규모", sgg: "종로구", kind: "small", small_type: "garo", stage: "prep",
    center: { lat: 37.58, lng: 126.98 }, geo: "boundary", update: null,
  };
  const square = (lng: number, lat: number) => ({
    type: "Polygon",
    coordinates: [[[lng - 0.002, lat - 0.002], [lng + 0.002, lat - 0.002], [lng + 0.002, lat + 0.002], [lng - 0.002, lat + 0.002], [lng - 0.002, lat - 0.002]]],
  });
  const base: SiteInputs = {
    builtAt: "2026-12-05T00:00:00Z",
    zones: { official_as_of: "2026-06-30", zones: [big] },
    geojson: { features: [{ properties: { id: "z1" }, geometry: square(127.0, 37.6) }] },
    tradesIndex: { as_of: "2026-12-03", zones: { s123: { count_24m: 1, land_ppp: null, latest: null } } },
    items: { items: [] },
    subway: { features: [] },
    rail: null,
    onbidFeed: null,
    sources: { rail: { ok: false }, onbid: { ok: false } },
  };

  it("small_zones 가 있으면 site.small 에 smallType · 경계 · 실거래 요약을 붙이고, 큰 구역에는 넣지 않는다", () => {
    const site = buildSite({
      ...base,
      smallZones: [small],
      smallGeojson: { features: [{ properties: { id: "s123" }, geometry: square(126.98, 37.58) }] },
    });
    expect(site.zones.map((z) => z.id)).toEqual(["z1"]);
    expect(site.small).toHaveLength(1);
    expect(site.small[0]).toMatchObject({ id: "s123", kind: "small", smallType: "garo", stage: "prep", hasBoundary: true });
    expect(site.small[0].trades?.count24m).toBe(1);
  });

  it("small_zones 가 없으면 small 은 빈 목록이고 큰 구역은 그대로", () => {
    const site = buildSite(base);
    expect(site.small).toEqual([]);
    expect(site.zones[0].smallType).toBeNull();
  });

  it("경계 자료가 없으면 중심만 있고 hasBoundary 는 false", () => {
    const site = buildSite({ ...base, smallZones: [small], smallGeojson: null });
    expect(site.small[0]).toMatchObject({ hasBoundary: false, smallType: "garo" });
  });
});

describe("buildSite — 그린 근사 경계 (drawn)", () => {
  const drawnZone: RawZone = {
    id: "n2025-s5-03", name: "합정동 444-12 일대", sgg: "마포구", kind: "sintong", stage: "selected",
    center: { lat: 37.550713, lng: 126.906435 }, geo: "drawn", update: null,
    new_zone: { notice: "신속통합기획 후보지", source_url: "https://www.seoul.go.kr/news/news_report.do?nttNo=445987", checked_on: "2026-12-05" },
    drawn: {
      source_url: "https://www.seoul.go.kr/news/news_report.do?nttNo=445987", source_note: "위치도", method: "손으로 따라 그림",
      drawn_on: "2026-12-05", area_m2: 41455, area_official_m2: 40735.5,
    },
  };
  const plainZone: RawZone = {
    id: "z2", name: "보통구역", sgg: "마포구", kind: "redev", stage: "designated", center: { lat: 37.55, lng: 126.9 }, geo: "boundary", update: null,
  };
  const input: SiteInputs = {
    builtAt: "2026-12-05T00:00:00Z",
    zones: { official_as_of: "2026-06-30", zones: [drawnZone, plainZone] },
    geojson: { features: [{ properties: { id: "n2025-s5-03" }, geometry: { type: "Polygon", coordinates: [[[126.9, 37.55], [126.91, 37.55], [126.91, 37.56], [126.9, 37.55]]] } }] },
    tradesIndex: { as_of: "2026-12-03", zones: {} },
    items: { items: [] },
    subway: { features: [] },
    rail: null,
    onbidFeed: null,
    sources: { rail: { ok: false }, onbid: { ok: false } },
  };

  it("drawn 메타를 camelCase 로 옮기고, 없는 구역은 null", () => {
    const site = buildSite(input);
    const drawn = site.zones.find((z) => z.id === "n2025-s5-03");
    expect(drawn?.drawn).toEqual({
      sourceUrl: "https://www.seoul.go.kr/news/news_report.do?nttNo=445987", sourceNote: "위치도", method: "손으로 따라 그림",
      drawnOn: "2026-12-05", areaM2: 41455, areaOfficialM2: 40735.5,
    });
    expect(drawn?.geo).toBe("drawn");
    expect(drawn?.hasBoundary).toBe(true);
    expect(site.zones.find((z) => z.id === "z2")?.drawn).toBeNull();
  });
});
