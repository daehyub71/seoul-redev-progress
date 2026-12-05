// 소식 화면 순수 함수 — 고시 소식 · 최근 진행 · 평당가 구간 · 새 구역 자료 가공.
import { zonePpp } from "./format";
import type { Item, Kind, Zone } from "./types";

/** 평당가 구간 한 칸 (만원/3.3㎡, min 이상 max 미만) */
export interface PriceBucketDef {
  label: string;
  min: number;
  max: number;
}

/** 평당가 구간 정의 (DESIGN 소식 · 5천만 · 1억 · 1.5억 경계) */
export const PRICE_BUCKETS: PriceBucketDef[] = [
  { label: "5천만 미만", min: 0, max: 5000 },
  { label: "5천만~1억", min: 5000, max: 10000 },
  { label: "1억~1.5억", min: 10000, max: 15000 },
  { label: "1.5억 이상", min: 15000, max: Number.POSITIVE_INFINITY },
];

/** 구간 안 구역 요약: 개수 · 가격 높은 순 상위 3 */
export interface PriceBucket {
  label: string;
  count: number;
  top: { zoneId: string; name: string; sgg: string; ppp: number }[];
}

/** 게시일이 있는 소식을 최신순으로 자른다. */
export function recentNotices(items: Item[], limit: number): Item[] {
  return items
    .filter((i): i is Item & { published: string } => i.published !== null)
    .sort((a, b) => (a.published < b.published ? 1 : a.published > b.published ? -1 : 0))
    .slice(0, limit);
}

/** 단계 변경이 확인된 구역을 변경일 최신순으로 자른다. */
export function recentUpdates(zones: Zone[], limit: number): Zone[] {
  return zones
    .filter((z) => Boolean(z.update))
    .sort((a, b) => {
      const da = a.update?.date ?? "";
      const db = b.update?.date ?? "";
      return da < db ? 1 : da > db ? -1 : 0;
    })
    .slice(0, limit);
}

/**
 * 새 구역의 날짜 — 단계 날짜 중 첫 값(예: 지정 고시일). 없으면 확인일.
 * @param zone 새 구역
 */
export function newZoneDate(zone: Zone): string {
  const first = Object.values(zone.dates)[0];
  return first ?? zone.newZone?.checkedOn ?? "";
}

/** 새로 생긴 구역(newZone 있음)을 날짜 최신순으로 정렬한다. 신통 후보지(결정고시 아님, SPEC v0.6 D30)는 뺀다. */
export function newZoneRows(zones: Zone[]): Zone[] {
  return zones
    .filter((z) => Boolean(z.newZone) && z.kind !== "sintong")
    .sort((a, b) => {
      const da = newZoneDate(a);
      const db = newZoneDate(b);
      return da < db ? 1 : da > db ? -1 : 0;
    });
}

/** 평당가 구간별 구역. 평당가가 없는 구역은 빼고, 각 구간은 가격 높은 순 상위 3곳을 싣는다. */
export function priceBuckets(zones: Zone[]): PriceBucket[] {
  return PRICE_BUCKETS.map((def) => {
    const members = zones
      .map((z) => ({ z, ppp: zonePpp(z) }))
      .filter((m): m is { z: Zone; ppp: number } => m.ppp !== null && m.ppp >= def.min && m.ppp < def.max)
      .sort((a, b) => b.ppp - a.ppp);
    return {
      label: def.label,
      count: members.length,
      top: members.slice(0, 3).map((m) => ({ zoneId: m.z.id, name: m.z.name, sgg: m.z.sgg, ppp: m.ppp })),
    };
  });
}

/** 큰 구역 종류 (소규모 정비는 소식 화면의 구역 수에 넣지 않는다) */
export type BigKind = Exclude<Kind, "small">;

/** 정비사업 종류별 구역 수. 소규모 정비(small)는 세지 않는다. */
export function kindCounts(zones: Zone[]): Record<BigKind, number> {
  const out: Record<BigKind, number> = { redev: 0, rebuild: 0, sintong: 0, moatown: 0 };
  for (const z of zones) {
    if (z.kind === "small") continue;
    out[z.kind] += 1;
  }
  return out;
}

/**
 * 검색 상자의 제출 주소. 첫 화면의 q 매개변수로 넘긴다.
 * @param q 입력한 검색어
 */
export function searchHref(q: string): string {
  return `/?q=${encodeURIComponent(q.trim())}`;
}
