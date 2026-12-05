import { describe, expect, it } from "vitest";

import { distToBoundaryM, haversine, nearRail, onbid500m, onbidInside, shapeOf, type Shape } from "./overlap";
import type { LatLng, OnbidUnit, RailStation } from "./types";

// 손으로 만든 입력 — 실데이터가 아니다.
const CENTER: LatLng = { lat: 37.5, lng: 127.0 };

/** 중심에서 동서 · 남북으로 m 만큼 떨어진 좌표 (테스트용 근사). */
function offsetM(p: LatLng, dxM: number, dyM: number): LatLng {
  return { lat: p.lat + dyM / 111320, lng: p.lng + dxM / (111320 * Math.cos((p.lat * Math.PI) / 180)) };
}

/** 한 변 half m 짜리 정사각형 (GeoJSON 순서 [lng,lat]). */
function squareRing(c: LatLng, halfM: number): [number, number][] {
  const sw = offsetM(c, -halfM, -halfM);
  const se = offsetM(c, halfM, -halfM);
  const ne = offsetM(c, halfM, halfM);
  const nw = offsetM(c, -halfM, halfM);
  return [[sw.lng, sw.lat], [se.lng, se.lat], [ne.lng, ne.lat], [nw.lng, nw.lat], [sw.lng, sw.lat]];
}

function unit(uid: string, p: LatLng): OnbidUnit {
  return { uid, nm: uid, use: "토지", lat: p.lat, lng: p.lng, min: null, rate: null, url: "u" };
}

/** 한 변 200m 정사각형 (반지름 100m). */
const square: Shape = shapeOf({ type: "Polygon", coordinates: [squareRing(CENTER, 100)] }) as Shape;

describe("distToBoundaryM — 위도 보정 거리", () => {
  it("위도 37.5° 에서 0.0045° 북쪽 점은 경계까지 약 499.5m (±1m)", () => {
    // 가로로 긴 사각형의 아랫변(위도 37.5)에서 0.0045° 위의 점
    const rect: Shape = [[[[126.9, 37.5], [127.1, 37.5], [127.1, 37.6], [126.9, 37.6], [126.9, 37.5]]]];
    const d = distToBoundaryM(127.0, 37.5045, rect);
    expect(Math.abs(d - 499.5)).toBeLessThanOrEqual(1);
  });
});

describe("haversine", () => {
  it("위도 0.01도 ≈ 1,112m", () => expect(Math.round(haversine(37.6, 127.0, 37.61, 127.0))).toBeCloseTo(1112, -1));
});

describe("nearRail — 가장 가까운 새 철도 역 (F12 ①)", () => {
  const stations: RailStation[] = [
    { name: "가(가칭)", line: "동북선", tier: 1, lat: 37.5, lng: 127.0 + 0.00113 },
    { name: "나(가칭)", line: "지하철 보라선", tier: 2, lat: 37.5, lng: 127.02 },
  ];
  it("가장 가까운 역 · 노선 · 등급 · 10m 반올림 거리", () => {
    const r = nearRail(CENTER, stations);
    expect(r).not.toBeNull();
    expect(r).toMatchObject({ name: "가(가칭)", line: "동북선", tier: 1 });
    expect(r!.distM % 10).toBe(0);
    expect(Math.abs(r!.distM - 100)).toBeLessThanOrEqual(10);
  });
  it("철도 자료가 없거나 비었으면 null", () => {
    expect(nearRail(CENTER, null)).toBeNull();
    expect(nearRail(CENTER, [])).toBeNull();
  });
});

describe("onbidInside — 경계 안 물건 (F12 ②)", () => {
  it("중심 근처 물건은 안, 밖 물건은 제외", () => {
    const units = [unit("in1", offsetM(CENTER, 10, 10)), unit("in2", offsetM(CENTER, -50, 50)), unit("out", offsetM(CENTER, 300, 0))];
    expect(onbidInside(square, units)).toBe(2);
  });
  it("경계가 없으면(null) 0", () => {
    expect(onbidInside(null, [unit("a", CENTER)])).toBe(0);
  });
  it("구멍(hole) 안 물건은 경계 안이 아니다", () => {
    const hole: [number, number][] = squareRing(CENTER, 50);
    const outer = squareRing(CENTER, 100);
    const shape = shapeOf({ type: "Polygon", coordinates: [outer, hole] }) as Shape;
    const units = [unit("in", offsetM(CENTER, 80, 0)), unit("hole", CENTER)];
    expect(onbidInside(shape, units)).toBe(1);
  });
  it("MultiPolygon 도 센다", () => {
    const far = offsetM(CENTER, 2000, 0);
    const shape = shapeOf({ type: "MultiPolygon", coordinates: [[squareRing(CENTER, 100)], [squareRing(far, 100)]] }) as Shape;
    expect(onbidInside(shape, [unit("a", far)])).toBe(1);
  });
});

describe("onbid500m — 경계 밖 500m 안 (F12 ③, D12)", () => {
  it("경계 밖 499m 는 센다", () => {
    expect(onbid500m(CENTER, square, [unit("n", offsetM(CENTER, 100 + 499, 0))])).toBe(1);
  });
  it("경계 밖 501m 는 세지 않는다", () => {
    expect(onbid500m(CENTER, square, [unit("f", offsetM(CENTER, 100 + 501, 0))])).toBe(0);
  });
  it("경계 안 물건은 500m 에 넣지 않는다 (onbidInside 로 센다)", () => {
    expect(onbid500m(CENTER, square, [unit("in", CENTER)])).toBe(0);
  });
  it("모서리 방향 대각선 거리도 세그먼트 거리로 잰다", () => {
    // 북동 모서리에서 대각선으로 495m(안쪽 기준 통과) 는 세고, 509m 는 세지 않는다
    const corner = offsetM(CENTER, 100, 100);
    expect(onbid500m(CENTER, square, [unit("d1", offsetM(corner, 350, 350))])).toBe(1);
    expect(onbid500m(CENTER, square, [unit("d2", offsetM(corner, 360, 360))])).toBe(0);
  });
  it("구멍 안 물건은 경계 밖이므로 구멍 테두리에서 500m 이내면 센다", () => {
    const outer = squareRing(CENTER, 100);
    const hole = squareRing(CENTER, 50);
    const shape = shapeOf({ type: "Polygon", coordinates: [outer, hole] }) as Shape;
    expect(onbid500m(CENTER, shape, [unit("hole", CENTER)])).toBe(1);
  });
  it("경계가 없으면 중심점에서 500m 으로 잰다 (문서화된 규칙)", () => {
    expect(onbid500m(CENTER, null, [unit("c1", offsetM(CENTER, 480, 0)), unit("c2", offsetM(CENTER, 520, 0))])).toBe(1);
  });
});

describe("nearRailLine", () => {
  it("선형 구간까지 수직 거리를 잰다", async () => {
    const { nearRailLine } = await import("./overlap");
    // 동서로 뻗은 선(위도 37.5), 중심은 약 0.001° 북쪽 → 약 110m
    const r = nearRailLine({ lat: 37.501, lng: 127.0 }, [
      { sectionId: "a", line: "서부선", tier: 2, coords: [[[37.5, 126.99], [37.5, 127.01]]] },
    ]);
    expect(r?.line).toBe("서부선");
    expect(r?.distM).toBe(110);
  });
  it("자료가 없으면 null", async () => {
    const { nearRailLine } = await import("./overlap");
    expect(nearRailLine({ lat: 37.5, lng: 127 }, null)).toBeNull();
  });
});
