// 구역 × 철도 · 공매 겹침 계산 (SPEC F12, D12). 모두 순수 함수이며 빌드 전처리에서 쓴다.
import type { LatLng, NearRail, OnbidUnit, RailLine, RailStation } from "./types";

/** 경계 한 덩어리: 링 목록(첫 링은 바깥, 나머지는 구멍). 좌표는 GeoJSON 순서 [lng, lat]. */
export type Polygon = [number, number][][];
/** 구역 도형: Polygon 목록 (Polygon 이면 한 개, MultiPolygon 이면 여러 개). */
export type Shape = Polygon[];

const EARTH_RADIUS_M = 6371000;
/**
 * 위도 lat 에서 1도당 미터 (남북 · 동서). 타원체 근사식, 점의 위도에서 잰다.
 * @param lat 위도(도)
 * @returns 남북 1도 · 동서 1도의 길이(m)
 */
function metersPerDeg(lat: number): { lat: number; lng: number } {
  const p = (lat * Math.PI) / 180;
  return {
    lat: 111132.92 - 559.82 * Math.cos(2 * p) + 1.175 * Math.cos(4 * p),
    lng: 111412.84 * Math.cos(p) - 93.5 * Math.cos(3 * p),
  };
}
/** 500m 판정을 위한 bbox 여유(도). 위도 0.005° ≈ 556m, 경도는 cos(위도)로 나눠 쓴다. */
const BOX_MARGIN_LAT = 0.005;
const NEAR_M = 500;

/**
 * 두 좌표 사이의 대원 거리(하버사인).
 * @returns 거리(m)
 */
export function haversine(lat1: number, lng1: number, lat2: number, lng2: number): number {
  const rad = Math.PI / 180;
  const dLat = (lat2 - lat1) * rad;
  const dLng = (lng2 - lng1) * rad;
  const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLng / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(a)));
}

/**
 * GeoJSON 도형을 Shape 로 바꾼다. Polygon · MultiPolygon 만 받고, 그 밖이나 없으면 null.
 * @param geom GeoJSON geometry (type, coordinates)
 */
export function shapeOf(geom: { type: string; coordinates: unknown } | null | undefined): Shape | null {
  if (!geom) return null;
  if (geom.type === "Polygon") return [geom.coordinates as Polygon];
  if (geom.type === "MultiPolygon") return geom.coordinates as Polygon[];
  return null;
}

/**
 * 가장 가까운 새 철도 역. 거리는 10m 단위로 반올림한다.
 * @param center 구역 중심
 * @param stations 철도 역 목록 (null 이면 철도 자료 없음)
 * @returns 가장 가까운 역 · 없으면 null
 */
export function nearRail(center: LatLng, stations: RailStation[] | null): NearRail | null {
  if (!stations || stations.length === 0) return null;
  let best: RailStation | null = null;
  let bestD = Infinity;
  for (const st of stations) {
    const d = haversine(center.lat, center.lng, st.lat, st.lng);
    if (d < bestD) {
      bestD = d;
      best = st;
    }
  }
  if (best === null) return null;
  return { name: best.name, line: best.line, tier: best.tier, distM: Math.round(bestD / 10) * 10 };
}

/**
 * 가장 가까운 새 노선 선형(구간)까지 거리. 역 좌표가 없는 계획 노선도 잡힌다. 10m 단위 반올림.
 * @param center 구역 중심
 * @param lines 노선 구간 (coords 는 [lat, lng]) · null 이면 철도 자료 없음
 */
export function nearRailLine(center: LatLng, lines: RailLine[] | null): NearRail | null {
  if (!lines || lines.length === 0) return null;
  // 중심 주변 평면 근사 (m), 중심 위도 기준
  const m = metersPerDeg(center.lat);
  const kx = m.lng;
  const ky = m.lat;
  let best: RailLine | null = null;
  let bestD = Infinity;
  for (const line of lines) {
    for (const part of line.coords) {
      for (let i = 0; i + 1 < part.length; i++) {
        const ax = (part[i][1] - center.lng) * kx;
        const ay = (part[i][0] - center.lat) * ky;
        const bx = (part[i + 1][1] - center.lng) * kx;
        const by = (part[i + 1][0] - center.lat) * ky;
        const dx = bx - ax;
        const dy = by - ay;
        const len2 = dx * dx + dy * dy;
        const t = len2 === 0 ? 0 : Math.max(0, Math.min(1, -(ax * dx + ay * dy) / len2));
        const d = Math.hypot(ax + t * dx, ay + t * dy);
        if (d < bestD) {
          bestD = d;
          best = line;
        }
      }
    }
  }
  if (best === null) return null;
  return { name: best.line, line: best.line, tier: best.tier, distM: Math.round(bestD / 10) * 10 };
}

/**
 * 점이 도형 안인가 (even-odd 규칙이라 구멍도 자연스럽게 빠진다).
 * @param lng 경도
 * @param lat 위도
 * @param shape 구역 도형
 */
export function pointInShape(lng: number, lat: number, shape: Shape): boolean {
  let inside = false;
  for (const polygon of shape) {
    for (const ring of polygon) {
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const [xi, yi] = ring[i];
        const [xj, yj] = ring[j];
        if (yi > lat !== yj > lat && lng < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
      }
    }
  }
  return inside;
}

/**
 * 점에서 도형 경계(모든 링의 변)까지 거리(m). 점 기준 국소 평면 근사(등거리 방위 · 정방형 근사)를 쓴다.
 * @param lng 경도
 * @param lat 위도
 * @param shape 구역 도형
 */
export function distToBoundaryM(lng: number, lat: number, shape: Shape): number {
  const m = metersPerDeg(lat);
  const kx = m.lng;
  const ky = m.lat;
  let best = Infinity;
  for (const polygon of shape) {
    for (const ring of polygon) {
      for (let i = 0; i + 1 < ring.length; i++) {
        // 점을 원점으로 옮겨 평면에서 선분까지 거리를 잰다
        const ax = (ring[i][0] - lng) * kx;
        const ay = (ring[i][1] - lat) * ky;
        const bx = (ring[i + 1][0] - lng) * kx;
        const by = (ring[i + 1][1] - lat) * ky;
        const dx = bx - ax;
        const dy = by - ay;
        const len2 = dx * dx + dy * dy;
        let t = len2 === 0 ? 0 : -(ax * dx + ay * dy) / len2;
        t = Math.max(0, Math.min(1, t));
        const px = ax + t * dx;
        const py = ay + t * dy;
        best = Math.min(best, Math.hypot(px, py));
      }
    }
  }
  return best;
}

/** 도형의 bbox 와 여유 — 500m 판정 후보를 거르는 데 쓴다. */
function boxOf(shape: Shape | null, center: LatLng | null): { minLat: number; maxLat: number; minLng: number; maxLng: number } {
  const coords = shape ? shape.flatMap((p) => p.flatMap((r) => r)) : [];
  if (coords.length === 0 && center) {
    return { minLat: center.lat, maxLat: center.lat, minLng: center.lng, maxLng: center.lng };
  }
  let minLat = Infinity;
  let maxLat = -Infinity;
  let minLng = Infinity;
  let maxLng = -Infinity;
  for (const [lng, lat] of coords) {
    minLat = Math.min(minLat, lat);
    maxLat = Math.max(maxLat, lat);
    minLng = Math.min(minLng, lng);
    maxLng = Math.max(maxLng, lng);
  }
  return { minLat, maxLat, minLng, maxLng };
}

/** 점이 bbox(여유 포함) 안에 있는 물건만 고른다. */
function candidates(units: OnbidUnit[], box: { minLat: number; maxLat: number; minLng: number; maxLng: number }): OnbidUnit[] {
  const mLat = BOX_MARGIN_LAT;
  const cosLat = Math.cos((((box.minLat + box.maxLat) / 2) * Math.PI) / 180);
  const mLng = BOX_MARGIN_LAT / Math.max(cosLat, 0.01);
  return units.filter(
    (u) => u.lat >= box.minLat - mLat && u.lat <= box.maxLat + mLat && u.lng >= box.minLng - mLng && u.lng <= box.maxLng + mLng,
  );
}

/**
 * 구역 경계 안 공매 물건 수 (F12 ②).
 * @param shape 구역 도형 (없으면 0)
 * @param units 서울 공매 물건
 */
export function onbidInside(shape: Shape | null, units: OnbidUnit[]): number {
  if (!shape) return 0;
  const near = candidates(units, boxOf(shape, null));
  let n = 0;
  for (const u of near) if (pointInShape(u.lng, u.lat, shape)) n++;
  return n;
}

/**
 * 경계 밖 500m 안 공매 물건 수 (F12 ③, D12). 경계 안 물건은 onbidInside 가 센다.
 * 경계가 없는 구역은 중심점에서 500m 으로 잰다 (documented rule — 중심이 경계 대신 쓰인다).
 * @param center 구역 중심
 * @param shape 구역 도형 (없으면 null)
 * @param units 서울 공매 물건
 */
export function onbid500m(center: LatLng, shape: Shape | null, units: OnbidUnit[]): number {
  if (!shape) {
    // 중심점에서 500m — bbox 를 중심 기준 ±500m 로 잡는다
    const pad = BOX_MARGIN_LAT;
    const padded = { minLat: center.lat - pad, maxLat: center.lat + pad, minLng: center.lng - pad, maxLng: center.lng + pad };
    let n = 0;
    for (const u of candidates(units, padded)) {
      if (haversine(center.lat, center.lng, u.lat, u.lng) <= NEAR_M) n++;
    }
    return n;
  }
  let n = 0;
  for (const u of candidates(units, boxOf(shape, null))) {
    if (pointInShape(u.lng, u.lat, shape)) continue;
    if (distToBoundaryM(u.lng, u.lat, shape) <= NEAR_M) n++;
  }
  return n;
}
