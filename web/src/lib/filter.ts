// 지도판 걸러 보기 · 정렬 — 순수 함수만 둔다. 주소창 쿼리와 맞춘다 (?k=&g=&p=&q=&zone=&layers=&s=).
import { stageGroup, zonePpp } from "./format";
import { effectiveStage } from "./timeline";
import type { Kind, StageGroup, Zone } from "./types";

/** 지도에 켤 수 있는 레이어 */
export const LAYER_KEYS = ["subway", "rail", "school", "onbid", "small"] as const;
export type LayerKey = (typeof LAYER_KEYS)[number];

/** 정렬 기준 */
export type SortKey = "trades" | "stage" | "ppp";

/** 유형 순서 (쿼리 k 와 칩 순서) */
export const KIND_KEYS: Kind[] = ["redev", "rebuild", "sintong", "moatown"];
const GROUP_KEYS: StageGroup[] = [0, 1, 2, 3, 4];
const SORT_KEYS: SortKey[] = ["trades", "stage", "ppp"];

/** 대지 평당가 구간 (만원/평). 인덱스 0 = 전체. 하한 포함, 상한 미포함. */
export const PPP_BANDS: { label: string; lo: number; hi: number }[] = [
  { label: "전체", lo: -Infinity, hi: Infinity },
  { label: "~5천만", lo: -Infinity, hi: 5000 },
  { label: "5천만~1억", lo: 5000, hi: 10000 },
  { label: "1억~1.5억", lo: 10000, hi: 15000 },
  { label: "1.5억~", lo: 15000, hi: Infinity },
];

/** 지도 화면의 걸러 보기 상태 */
export interface MapFilter {
  kinds: Kind[];
  groups: StageGroup[];
  pppBand: number;
  q: string;
  zone: string | null;
  layers: LayerKey[];
  sort: SortKey;
}

/** 기본 상태 — 쿼리가 비어 있을 때와 같다 (지하철만 켠다) */
export const DEFAULT_MAP_FILTER: MapFilter = {
  kinds: [...KIND_KEYS],
  groups: [...GROUP_KEYS],
  pppBand: 0,
  q: "",
  zone: null,
  layers: ["subway"],
  sort: "trades",
};

/**
 * 주소창 쿼리를 상태로 바꾼다. 모르는 값은 버린다. layers 키가 없으면 기본(지하철)을 쓴다.
 * @param search location.search 문자열 (앞의 ? 는 있어도 없어도 된다)
 * @returns 걸러 보기 상태
 */
export function parseMapQuery(search: string): MapFilter {
  const sp = new URLSearchParams(search);
  const pick = <T extends string>(raw: string | null, keys: readonly T[]): T[] =>
    raw === null ? [] : raw.split(",").filter((v): v is T => (keys as readonly string[]).includes(v));

  const kRaw = sp.get("k");
  const gRaw = sp.get("g");
  const groups = (gRaw === null ? [...GROUP_KEYS] : pick(gRaw, GROUP_KEYS.map(String)).map(Number)) as StageGroup[];
  const pRaw = Number(sp.get("p") ?? "0");
  const pppBand = Number.isInteger(pRaw) && pRaw >= 0 && pRaw < PPP_BANDS.length ? pRaw : 0;
  const sortRaw = sp.get("s") as SortKey | null;
  const layersRaw = sp.get("layers");

  return {
    kinds: kRaw === null ? [...KIND_KEYS] : KIND_KEYS.filter((k) => kRaw.split(",").includes(k)),
    groups: [...new Set(groups)],
    pppBand,
    q: sp.get("q") ?? "",
    zone: sp.get("zone") || null,
    layers: layersRaw === null ? [...DEFAULT_MAP_FILTER.layers] : pick(layersRaw, LAYER_KEYS),
    sort: sortRaw !== null && SORT_KEYS.includes(sortRaw) ? sortRaw : "trades",
  };
}

/**
 * 상태를 주소창 쿼리 문자열로 바꾼다. 기본값과 같은 항목은 넣지 않는다.
 * @param f 걸러 보기 상태
 * @returns ? 없는 쿼리 문자열 (기본 상태면 빈 문자열)
 */
export function toMapQuery(f: MapFilter): string {
  const sp = new URLSearchParams();
  const kinds = KIND_KEYS.filter((k) => f.kinds.includes(k));
  if (kinds.length !== KIND_KEYS.length) sp.set("k", kinds.join(","));
  const groups = GROUP_KEYS.filter((g) => f.groups.includes(g));
  if (groups.length !== GROUP_KEYS.length) sp.set("g", groups.join(","));
  if (f.pppBand !== 0) sp.set("p", String(f.pppBand));
  if (f.q.trim() !== "") sp.set("q", f.q);
  if (f.zone) sp.set("zone", f.zone);
  const layers = LAYER_KEYS.filter((l) => f.layers.includes(l));
  if (layers.join(",") !== DEFAULT_MAP_FILTER.layers.join(",")) sp.set("layers", layers.join(","));
  if (f.sort !== "trades") sp.set("s", f.sort);
  return sp.toString();
}

/**
 * 구역이 평당가 구간에 드는지. 평당가가 없으면 전체 구간만 통과한다.
 * @param zone 구역
 * @param band PPP_BANDS 인덱스
 */
export function matchesPpp(zone: Zone, band: number): boolean {
  if (band === 0) return true;
  const ppp = zonePpp(zone);
  if (ppp === null) return false;
  const b = PPP_BANDS[band];
  return ppp >= b.lo && ppp < b.hi;
}

/**
 * 글자 검색 대상 문자열. 이름 · 구 · 지번 · 가까운 역 · 1,000m 안 역을 넣고, 역은 「역」 없는 이름과 「역」 붙은 이름을 둘 다 넣는다.
 * @param z 구역
 * @returns 줄바꿈으로 이은 소문자 문자열
 */
export function searchText(z: Zone): string {
  const stations = [z.nearSubway?.name ?? "", ...z.stationsNear].filter((n) => n !== "");
  const stationNames = stations.flatMap((n) => [n, `${n}역`]);
  return [z.name, z.sgg, z.lot ?? "", ...stationNames].join("\n").toLowerCase();
}

/**
 * 유형 · 단계 묶음 · 평당가 구간 · 글자 검색으로 거른다. 글자는 searchText 안에서 찾는다.
 * @param zones 구역 목록
 * @param f 걸러 보기 상태
 */
export function applyMapFilter(zones: Zone[], f: MapFilter): Zone[] {
  const needle = f.q.trim().toLowerCase();
  return zones.filter((z) => {
    if (!f.kinds.includes(z.kind)) return false;
    if (!f.groups.includes(stageGroup(effectiveStage(z)))) return false;
    if (!matchesPpp(z, f.pppBand)) return false;
    if (needle === "") return true;
    return searchText(z).includes(needle);
  });
}

/**
 * 소규모 정비 구역 중 지도에 그릴 것. 레이어가 꺼져 있으면 빈 목록 — 검색도 레이어가 켜졌을 때만 적용한다 (F32).
 * 유형 칩은 소규모에 없으므로 단계 묶음 · 평당가 구간 · 글자 검색만 본다.
 * @param small 소규모 정비 구역 (site.small)
 * @param f 걸러 보기 상태
 */
export function applySmallFilter(small: Zone[], f: MapFilter): Zone[] {
  if (!f.layers.includes("small")) return [];
  const needle = f.q.trim().toLowerCase();
  return small.filter((z) => {
    if (!f.groups.includes(stageGroup(effectiveStage(z)))) return false;
    if (!matchesPpp(z, f.pppBand)) return false;
    if (needle === "") return true;
    return searchText(z).includes(needle);
  });
}

/**
 * 정렬. 거래 많은 순 · 단계 늦은 순(묶음 큰 쪽) · 평당가 높은 순(없으면 뒤). 원본 배열은 바꾸지 않는다.
 * @param zones 구역 목록
 * @param sort 정렬 기준
 */
export function sortZones(zones: Zone[], sort: SortKey): Zone[] {
  const trades = (z: Zone): number => z.trades?.count24m ?? 0;
  const copy = [...zones];
  if (sort === "trades") return copy.sort((a, b) => trades(b) - trades(a));
  if (sort === "stage") return copy.sort((a, b) => stageGroup(effectiveStage(b)) - stageGroup(effectiveStage(a)) || trades(b) - trades(a));
  return copy.sort((a, b) => (zonePpp(b) ?? -1) - (zonePpp(a) ?? -1));
}

/**
 * 구역 중심들을 감싸는 범위 [[남, 서], [북, 동]]. 구역이 없으면 null.
 * 검색하면 지도를 결과에 맞추는 데 쓴다 — 목록은 화면 안 구역만 보이기 때문이다.
 * @param zones 구역 목록
 */
export function centersBounds(zones: Zone[]): [[number, number], [number, number]] | null {
  if (zones.length === 0) return null;
  let s = Infinity, w = Infinity, n = -Infinity, e = -Infinity;
  for (const z of zones) {
    s = Math.min(s, z.center.lat);
    n = Math.max(n, z.center.lat);
    w = Math.min(w, z.center.lng);
    e = Math.max(e, z.center.lng);
  }
  return [[s, w], [n, e]];
}
