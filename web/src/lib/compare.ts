// 구역 비교 (F30) — 고른 구역 목록(주소창 ids · localStorage), 표의 행 값.
import { formatAmount, KIND_LABEL, STAGE_LABEL, stageGroup } from "./format";
import { designationDate, effectiveStage } from "./timeline";
import type { StageGroup, Zone } from "./types";

/** 저장소 키 (구역 상세의 「비교에 담기」와 같다) */
export const COMPARE_KEY = "redev-compare";
/** 비교 최대 구역 수 */
export const MAX_COMPARE = 4;

/**
 * 주소창 검색 문자열의 ids 를 읽는다. 빈 값 · 중복은 버리고 4개까지만.
 * @param search location.search (예: ?ids=a,b)
 */
export function parseIds(search: string): string[] {
  // URLSearchParams 는 쓰지 않는다: 값을 먼저 풀면 id 안의 , 가 구분자로 바뀐다
  const part = search.replace(/^\?/, "").split("&").find((p) => p.startsWith("ids="));
  if (!part) return [];
  const ids = part.slice("ids=".length).split(",").map(safeDecode);
  return normalizeIds(ids);
}

/**
 * 퍼센트 인코딩을 푼다. 잘못된 인코딩이면 원문을 그대로 쓴다.
 * @param s 인코딩된 문자열
 */
function safeDecode(s: string): string {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

/**
 * 빈 값 · 중복 제거, 최대 개수까지.
 * @param ids 구역 id 목록
 */
function normalizeIds(ids: string[]): string[] {
  const out: string[] = [];
  for (const raw of ids) {
    const id = raw.trim();
    if (id && !out.includes(id)) out.push(id);
    if (out.length >= MAX_COMPARE) break;
  }
  return out;
}

/**
 * 구역 하나를 뒤에 붙인다. 이미 있거나 4곳이 차 있으면 그대로.
 * @param ids 현재 목록
 * @param id 추가할 구역 id
 */
export function addId(ids: string[], id: string): string[] {
  if (ids.includes(id) || ids.length >= MAX_COMPARE) return ids;
  return [...ids, id];
}

/**
 * 구역 하나를 뺀다.
 * @param ids 현재 목록
 * @param id 뺄 구역 id
 */
export function removeId(ids: string[], id: string): string[] {
  return ids.filter((x) => x !== id);
}

/**
 * 비교 화면 주소. 고른 구역이 주소창에 남는다.
 * @param ids 구역 id 목록
 */
export function compareHref(ids: string[]): string {
  return ids.length > 0 ? `/compare/?ids=${ids.map(encodeURIComponent).join(",")}` : "/compare/";
}

/**
 * localStorage 에서 목록을 읽는다. 깨졌으면 빈 배열.
 */
export function readStoredIds(): string[] {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(COMPARE_KEY) ?? "[]");
    if (!Array.isArray(parsed)) return [];
    return normalizeIds(parsed.filter((x): x is string => typeof x === "string"));
  } catch {
    return [];
  }
}

/**
 * localStorage 에 목록을 쓴다.
 * @param ids 구역 id 목록
 */
export function writeStoredIds(ids: string[]): void {
  window.localStorage.setItem(COMPARE_KEY, JSON.stringify(normalizeIds(ids)));
}

/**
 * 목록의 선택지 이름. 「상도15 · 동작구」.
 * @param zone 구역
 */
export function zoneLabel(zone: Zone): string {
  return `${zone.name} · ${zone.sgg}`;
}

/**
 * 「이름 · 구」 또는 유일한 이름으로 구역을 찾는다.
 * @param zones 전체 구역
 * @param query 입력한 글자
 */
export function findZoneByQuery(zones: Zone[], query: string): Zone | null {
  const q = query.trim();
  if (!q) return null;
  const exact = zones.find((z) => zoneLabel(z) === q);
  if (exact) return exact;
  const sameName = zones.filter((z) => z.name === q);
  return sameName.length === 1 ? sameName[0] : null;
}

/** 비교 표의 칸 */
export interface CompareCell {
  text: string;
  badge?: string; // 단계 배지 글자
  group?: StageGroup; // 배지 색 묶음
  bold?: boolean;
}

/** 비교 표의 행 */
export interface CompareRow {
  key: string;
  label: string;
  cells: CompareCell[];
}

function households(n: number | null): string {
  return n === null ? "—" : n.toLocaleString("en-US");
}

function dateOf(zone: Zone, keys: string[]): string {
  for (const k of keys) {
    const d = zone.dates[k];
    if (d) return d;
  }
  return "—";
}

function pppCell(zone: Zone, key: "new10" | "mid11_30" | "old31"): string {
  const band = zone.trades?.landPpp[key] ?? null;
  return band ? `${Math.round(band.median).toLocaleString("en-US")}만` : "—";
}

/**
 * 고른 구역들의 비교 표. 행 순서는 DESIGN Compare 와 같다.
 * @param zones 고른 구역 (주소창 순서)
 */
export function compareRows(zones: Zone[]): CompareRow[] {
  const perZone = (label: string, key: string, fn: (z: Zone) => string, bold = false): CompareRow => ({
    key,
    label,
    cells: zones.map((z) => ({ text: fn(z), bold })),
  });
  const detached = (z: Zone) => (z.trades?.landPpp.detached ? `${Math.round(z.trades.landPpp.detached.median).toLocaleString("en-US")}만` : "—");
  return [
    {
      key: "stage",
      label: "단계",
      cells: zones.map((z) => {
        const stage = effectiveStage(z);
        return { text: KIND_LABEL[z.kind], badge: STAGE_LABEL[stage], group: stageGroup(stage) };
      }),
    },
    perZone("계획 세대수", "planned", (z) => households(z.households), true),
    perZone("기존 세대수", "existing", (z) => households(z.existingHouseholds)),
    perZone("구역 지정", "designated", (z) => designationDate(z) ?? "—"),
    perZone("조합 설립", "association", (z) => dateOf(z, ["association"])),
    perZone("사업시행인가", "project", (z) => dateOf(z, ["project_first"])),
    perZone("관리처분인가", "disposal", (z) => dateOf(z, ["disposal_first"])),
    perZone("대지 평당 · 신축 10년", "new10", (z) => pppCell(z, "new10"), true),
    perZone("대지 평당 · 11~30년", "mid11_30", (z) => pppCell(z, "mid11_30"), true),
    perZone("대지 평당 · 31년 이상", "old31", (z) => pppCell(z, "old31"), true),
    perZone("단독·다가구 (동 참고)", "detached", detached, true),
    perZone("24개월 거래", "count24m", (z) => (z.trades ? `${z.trades.count24m.toLocaleString("en-US")}건` : "—")),
    perZone("최근 거래", "latest", (z) =>
      z.trades?.latest ? `${z.trades.latest.date} · ${formatAmount(z.trades.latest.amount)}` : "—",
    ),
    perZone("가까운 역", "subway", (z) =>
      z.nearSubway ? `${z.nearSubway.name} ${z.nearSubway.distM.toLocaleString("en-US")}m` : "—",
    ),
    perZone("새 노선", "rail", (z) =>
      z.nearRailLine ? `${z.nearRailLine.name} ${z.nearRailLine.distM.toLocaleString("en-US")}m` : "—",
    ),
  ];
}
