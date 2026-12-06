// 화면용 자료 계약 — SPEC v0.6 F32(소규모 정비) · v0.4 F11 · F12 · F15~F17 · F25~F30, DESIGN v1.0.
// 이 파일은 주 세션이 고정한다. 바꿀 때는 주 세션과 맞추고 테스트와 함께 바꾼다.

export type Kind = "redev" | "rebuild" | "sintong" | "moatown" | "small";
/** 소규모 정비 세부 유형 (F32, kind === "small" 일 때만) — 가로주택 · 자율주택 · 소규모재건축 · 소규모재개발 */
export type SmallType = "garo" | "jayul" | "small_rebuild" | "small_redev";
export type Stage =
  | "prep" // 소규모 「추진 중」(조합설립 추진 · 연번부여 · 주민합의체 구성) — 묶음 0
  | "planned" | "planning" | "proposed" | "selected" | "notified"
  | "designated" | "committee"
  | "association" | "design_review" | "project"
  | "disposal" | "construction";
/** 단계 색 5묶음 (DESIGN §3): 0 후보 · 1 지정 · 2 사업 · 3 관리처분 · 4 착공 */
export type StageGroup = 0 | 1 | 2 | 3 | 4;
export type Verdict = "confirmed" | "pending" | "conflict";

export interface LatLng { lat: number; lng: number }

/** 연식 구간 요약 — 기간(기본 최근 24개월) 대지 평당가 중앙값(만원/3.3㎡). 5건 미만이면 null. */
export interface Band { median: number; n: number }
export interface DetachedBand extends Band { dongs: string[] } // 같은 동 참고값(D26)

/** 기간 키(개월 수 문자열). 24 는 count24m · landPpp 에서 온다. */
export type PeriodKey = "24" | "36" | "60" | "120";

export interface TradeSummary {
  count24m: number;
  landPpp: { new10: Band | null; mid11_30: Band | null; old31: Band | null; detached: DetachedBand | null };
  latest: { amount: number; date: string } | null; // amount 만원
  /** 장기 기간 요약(36 · 60 · 120개월). 없으면 빈 객체. */
  periods: Partial<Record<PeriodKey, { count: number; landPpp: TradeSummary["landPpp"] }>>;
}

/** 공식 자료 뒤 1차 출처로 확인된 단계 변경 (zones.json update) */
export interface StageUpdate { stage: Stage; date: string; sourceUrl: string; checkedOn: string }
/** 공식 자료 뒤 결정고시로 새로 생긴 구역 (zones.json new_zone) */
/** basis: release = 고시 · 서울시 보도자료(날짜 있음), list = 정비사업 정보몽땅 목록에만 있음(선정일 미확인 · 확인 필요) — SPEC v0.6 D30 */
export interface NewZone { notice: string; sourceUrl: string; checkedOn: string; basis: "release" | "list" }

/** 점 구역에 위치도를 보고 손으로 그린 근사 경계 (data/drawn_boundaries.json → zones.json drawn) */
/** 반기 경계 자료 뒤에 생긴 점 구역에 붙인 서울플랜+ 공식 경계 (data/live_boundaries.json → zones.json live_boundary, D33) */
export interface LiveBoundary { presentSn: string; nameOfficial: string; areaOfficialM2: number; fetchedOn: string; sourceUrl: string }
export interface Drawn { sourceUrl: string; sourceNote: string; method: string; drawnOn: string; areaM2: number; areaOfficialM2: number | null }

export interface Near { name: string; line: string; distM: number }
export interface NearRail extends Near { tier: Tier }

export interface Zone {
  id: string;
  name: string;
  sgg: string;
  kind: Kind;
  smallType: SmallType | null; // kind === "small" 일 때만 값
  stage: Stage;
  center: LatLng;
  geo: string; // boundary · building · ... (zones.json geo)
  hasBoundary: boolean; // zones.geojson 에 도형이 있는가
  bizType: string | null;
  lot: string | null;
  road: string | null;
  households: number | null;
  householdsSale: number | null;
  householdsRental: number | null;
  existingHouseholds: number | null;
  dates: Record<string, string>; // zones.json dates 그대로 (zone_first · association · project_first · disposal_first …)
  update: StageUpdate | null;
  newZone: NewZone | null;
  drawn: Drawn | null; // 그린 근사 경계 (geo === "drawn" 일 때만)
  liveBoundary: LiveBoundary | null; // 서울플랜+ 공식 경계 (geo === "boundary" 중 반기 자료 밖)
  trades: TradeSummary | null;
  nearSubway: Near | null; // 가장 가까운 운영 중 지하철역 (구역 중심 기준)
  stationsNear: string[]; // 중심 1,000m 안 운영 중 지하철역 이름 (가까운 순 · 중복 없음) — 글자 검색용 (F33)
  nearRail: NearRail | null; // 가장 가까운 새 철도 역 (F12 ①), 철도 자료가 없으면 null
  nearRailLine: NearRail | null; // 가장 가까운 새 노선 선형까지 거리 — 역 좌표가 없는 계획 노선 보완 (name = 노선 이름)
  onbidInside: number; // 구역 경계 안 공매 물건 수 (F12 ②, 경계가 없으면 0)
  onbid500m: number; // 경계 밖 500m 안 (F12 ③, D12 — 구역 안은 따로)
}

/** 소식 · 영상 (data/items.json) */
export interface Item {
  id: string;
  zoneId: string;
  type: "news" | "video";
  title: string;
  publisher: string;
  published: string | null;
  url: string;
  verdict: Verdict; // 제목에 「불일치」가 있으면 conflict
  claim: string;
  primaryUrl: string | null;
  checkedOn: string | null;
}

/** 철도 — sudogwon-onbid-web 과 같은 꼴 */
export type Tier = 1 | 2 | 3;
export interface RailStation { name: string; line: string; tier: Tier; lat: number; lng: number }
export interface RailLine { sectionId: string; line: string; tier: Tier; coords: [number, number][][] } // [lat, lng]

/** 공매 물건 — 서울만, 물건 단위 (화면 최소 필드) */
export interface OnbidUnit { uid: string; nm: string; use: string; lat: number; lng: number; min: number | null; rate: number | null; url: string }

export interface SourceState { ok: boolean; note?: string }

/** public/data/site.json */
export interface SiteData {
  builtAt: string;
  officialAsOf: string; // zones.json official_as_of
  tradesAsOf: string; // trades_index.json as_of
  sources: { rail: SourceState; onbid: SourceState };
  zones: Zone[]; // 큰 구역 (재개발 · 재건축 · 신통 · 모아타운) — 소규모는 넣지 않는다
  small: Zone[]; // 소규모 정비 (F32, data/small_zones.json — 없으면 []). 소식 · 노선도 · 비교 · 구역 수에는 쓰지 않는다
  items: Item[];
  railLines: RailLine[] | null;
  railStations: RailStation[] | null;
  onbid: OnbidUnit[] | null;
}

/** public/data/trades/{zoneId}.json — 파이프라인 파일 그대로 (data/trades/) */
export interface TradeRow {
  date: string; use: string; built: number | null; lot: string; floor: number | null;
  amount: number; area: number | null; land: number | null; ppp: number | null; cancelled: boolean;
}
export interface TradeFile {
  zone_id: string;
  detached_scope?: string;
  rows_truncated?: boolean;
  rows_from?: string;
  monthly: { ym: string; n: number; ppp_multi?: number | null; ppp_detached?: number | null }[];
  rows: TradeRow[];
  lots: { lot: string; lat: number; lng: number; last_amount: number; last_date: string }[];
}

/** 기존 지하철 (public/data/subway.geojson) · 학교 (public/data/schools.json) 는 파이프라인 파일을 그대로 복사한다. */
export interface School { id: string; name: string; level: "elem" | "middle" | "high"; lat: number; lng: number }
