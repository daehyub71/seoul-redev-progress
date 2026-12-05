// 노선도판 순수 함수 — 도식 경로 · 반경 안 구역 · 노선 역 순서 · 확대 · 축척.
import { stageGroup } from "./format";
import { effectiveStage } from "./timeline";
import type { LatLng, Zone } from "./types";

/** data/metro.json 의 역 (x · y 는 격자 px) */
export interface MetroStation {
  id: string;
  name: string;
  lat: number;
  lng: number;
  x: number;
  y: number;
  lines: string[];
}

/** data/metro.json 의 노선 (edges 는 역 id 쌍) */
export interface MetroLine {
  ref: string;
  name: string;
  colour: string;
  edges: [string, string][];
}

/** data/metro.json 전체 */
export interface MetroData {
  grid: number;
  width: number;
  height: number;
  stations: MetroStation[];
  lines: MetroLine[];
}

export interface Pt {
  x: number;
  y: number;
}

/** 반경 안 구역 한 건 */
export interface ZoneNear {
  zone: Zone;
  distM: number;
}

/** 확대 · 이동 상태: 화면 = 세계 × scale + (x, y) */
export interface View {
  scale: number;
  x: number;
  y: number;
}

/** 다른 역의 구역 꼬리표가 보이는 최소 배율 */
export const TAG_SCALE = 2;
/** 일반 역 이름이 보이는 최소 배율 (갈아타는 역은 항상 보인다) */
export const NAME_SCALE = 1;
/** 역 하나에 붙이는 꼬리표 최대 수 */
export const TAGS_PER_STATION = 3;

/** 역 라벨 규칙 결과 */
export interface StationLabelRule {
  showName: boolean;
  tagCount: number;
  showCount: boolean;
}

/**
 * 배율에 따라 역 이름 · 꼬리표 · 구역 수를 어떻게 그릴지 정한다.
 * 선택한 역은 항상 꼬리표 최대 3개. 다른 역은 TAG_SCALE 이상에서만 꼬리표, 일반 역 이름은 NAME_SCALE 미만에서 숨긴다.
 * @param p 선택 여부 · 갈아타는 역 여부 · 배율 · 반경 안 구역 수
 */
export function stationLabelRule(p: {
  isSelected: boolean;
  isInterchange: boolean;
  scale: number;
  zoneCount: number;
}): StationLabelRule {
  const showName = p.isSelected || p.isInterchange || p.scale >= NAME_SCALE;
  const tagCount = p.isSelected || p.scale >= TAG_SCALE ? Math.min(p.zoneCount, TAGS_PER_STATION) : 0;
  return { showName, tagCount, showCount: showName && p.zoneCount > 0 };
}

/** 평행 노선 사이 간격(px) */
export const PARALLEL_GAP = 6;
export const MIN_SCALE = 0.3;
export const MAX_SCALE = 2.5;

const EARTH_R_M = 6371000;

/** 소수 둘째 자리까지 줄여 SVG 문자열을 짧게 한다. */
function fmt(n: number): string {
  return String(Math.round(n * 100) / 100);
}

/**
 * 역 A → B 를 45° 단위로 잇는 경로. 대각선을 min(|dx|,|dy|) 만큼 먼저 가고 나머지는 직선으로 간다.
 * offset 이 있으면 A→B 방향의 수직 방향으로 전체를 옮긴다 (평행 노선용).
 * @param a 출발 점
 * @param b 도착 점
 * @param offset 수직 방향 이동량(px)
 * @returns SVG path 의 d 속성
 */
export function octilinearPath(a: Pt, b: Pt, offset = 0): string {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy);
  const nx = len ? -dy / len : 0;
  const ny = len ? dx / len : 0;
  const m = Math.min(Math.abs(dx), Math.abs(dy));
  const corner = { x: a.x + Math.sign(dx) * m, y: a.y + Math.sign(dy) * m };
  const pts = m === 0 ? [a, b] : [a, corner, b];
  return pts
    .map((p, i) => `${i === 0 ? "M" : "L"}${fmt(p.x + nx * offset)} ${fmt(p.y + ny * offset)}`)
    .join(" ");
}

/**
 * 같은 구간을 함께 쓰는 노선의 수직 이동량. 가운데를 기준으로 PARALLEL_GAP 간격으로 벌린다.
 * @param index 이 노선의 순서 (0 부터)
 * @param count 그 구간을 쓰는 노선 수
 */
export function parallelOffset(index: number, count: number): number {
  return (index - (count - 1) / 2) * PARALLEL_GAP;
}

/**
 * 두 좌표 사이 대원 거리(m).
 * @param a 한 점
 * @param b 다른 점
 */
export function haversineM(a: LatLng, b: LatLng): number {
  const rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad;
  const dLng = (b.lng - a.lng) * rad;
  const h =
    Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLng / 2) ** 2;
  return 2 * EARTH_R_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

/**
 * 역에서 반경 안 구역. 단계 묶음이 높은 순(착공 → 후보), 같으면 가까운 순.
 * @param station 역
 * @param zones 전체 구역
 * @param radiusM 반경(m)
 */
export function zonesNearStation(station: MetroStation, zones: Zone[], radiusM: number): ZoneNear[] {
  const here: LatLng = { lat: station.lat, lng: station.lng };
  const out: ZoneNear[] = [];
  for (const zone of zones) {
    const distM = haversineM(here, zone.center);
    if (distM <= radiusM) out.push({ zone, distM });
  }
  return out.sort(
    (p, q) => stageGroup(effectiveStage(q.zone)) - stageGroup(effectiveStage(p.zone)) || p.distM - q.distM,
  );
}

/**
 * 이름을 최대 글자 수로 자른다. 넘으면 … 을 붙인다.
 * @param name 이름
 * @param max 최대 글자 수
 */
export function truncateName(name: string, max: number): string {
  const chars = Array.from(name);
  return chars.length > max ? `${chars.slice(0, max).join("")}…` : name;
}

/**
 * 역이 하나라도 있는 노선 표기 목록 (data/metro.json lines 순서).
 * @param metro 노선도 자료
 */
export function lineRefs(metro: MetroData): string[] {
  const present = new Set(metro.stations.flatMap((s) => s.lines));
  return metro.lines.map((l) => l.ref).filter((ref) => present.has(ref));
}

/**
 * 노선의 역을 순서대로 나열한다. 끝 역(차수 1)에서 깊이 우선으로 걷고, 나머지 가지 · 고리는 뒤에 이어 붙인다.
 * @param metro 노선도 자료
 * @param ref 노선 표기
 */
export function stationsOfLine(metro: MetroData, ref: string): MetroStation[] {
  const byId = new Map(metro.stations.map((s) => [s.id, s] as const));
  const onLine = metro.stations.filter((s) => s.lines.includes(ref));
  const ids = new Set(onLine.map((s) => s.id));
  const adj = new Map<string, string[]>();
  for (const id of ids) adj.set(id, []);
  const line = metro.lines.find((l) => l.ref === ref);
  for (const [a, b] of line?.edges ?? []) {
    if (!ids.has(a) || !ids.has(b)) continue;
    adj.get(a)?.push(b);
    adj.get(b)?.push(a);
  }
  // 시작점: 차수 1인 역 (메타 순서), 그다음 나머지 역
  const starts = [
    ...onLine.filter((s) => (adj.get(s.id)?.length ?? 0) === 1).map((s) => s.id),
    ...onLine.map((s) => s.id),
  ];
  const seen = new Set<string>();
  const order: string[] = [];
  for (const start of starts) {
    if (seen.has(start)) continue;
    const stack = [start];
    while (stack.length) {
      const id = stack.pop() as string;
      if (seen.has(id)) continue;
      seen.add(id);
      order.push(id);
      const next = adj.get(id) ?? [];
      for (let i = next.length - 1; i >= 0; i--) if (!seen.has(next[i])) stack.push(next[i]);
    }
  }
  return order.map((id) => byId.get(id) as MetroStation);
}

/** 구간 하나에 그릴 노선 한 줄 */
export interface EdgePlacement {
  ref: string;
  colour: string;
  from: Pt;
  to: Pt;
  offset: number;
}

/**
 * 모든 노선의 구간을 그릴 위치로 바꾼다. 같은 구간을 여러 노선이 쓰면 노선 순서대로 벌린다.
 * @param metro 노선도 자료
 */
export function edgePlacements(metro: MetroData): EdgePlacement[] {
  const byId = new Map(metro.stations.map((s) => [s.id, s] as const));
  const groups = new Map<string, { ref: string; colour: string; a: string; b: string }[]>();
  for (const line of metro.lines) {
    for (const [a, b] of line.edges) {
      if (!byId.has(a) || !byId.has(b)) continue;
      const key = a < b ? `${a}|${b}` : `${b}|${a}`;
      const list = groups.get(key) ?? [];
      list.push({ ref: line.ref, colour: line.colour, a, b });
      groups.set(key, list);
    }
  }
  const out: EdgePlacement[] = [];
  for (const list of groups.values()) {
    list.forEach((e, i) => {
      const sa = byId.get(e.a) as MetroStation;
      const sb = byId.get(e.b) as MetroStation;
      out.push({
        ref: e.ref,
        colour: e.colour,
        from: { x: sa.x, y: sa.y },
        to: { x: sb.x, y: sb.y },
        offset: parallelOffset(i, list.length),
      });
    });
  }
  return out;
}

/**
 * 커서 자리를 고정한 채 확대 · 축소한다. 축척은 MIN_SCALE ~ MAX_SCALE 안으로 묶는다.
 * @param view 현재 상태
 * @param factor 배율 변화 (예: 1.2 확대 · 1/1.2 축소)
 * @param px 커서 x (화면 기준)
 * @param py 커서 y (화면 기준)
 */
export function zoomAt(view: View, factor: number, px: number, py: number): View {
  const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, view.scale * factor));
  const wx = (px - view.x) / view.scale;
  const wy = (py - view.y) / view.scale;
  return { scale, x: px - wx * scale, y: py - wy * scale };
}

/**
 * data/metro.json 을 받는다.
 */
export async function loadMetro(): Promise<MetroData> {
  const r = await fetch("/data/metro.json");
  if (!r.ok) throw new Error(`metro.json HTTP ${r.status}`);
  return (await r.json()) as MetroData;
}
