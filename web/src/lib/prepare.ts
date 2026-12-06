// 빌드 전처리의 순수 로직 — 파이프라인 원본(data/)과 철도 · 공매 원격 자료를 화면용 SiteData 로 바꾼다.
// 입출력(파일 · 네트워크)은 scripts/prepare.ts 가 맡는다.
import { distToBoundaryM, haversine, nearRail, nearRailLine, onbid500m, onbidInside, shapeOf } from "./overlap";
import type {
  Band,
  DetachedBand,
  Item,
  Kind,
  LatLng,
  Near,
  OnbidUnit,
  RailLine,
  RailStation,
  SiteData,
  SmallType,
  SourceState,
  Stage,
  Tier,
  TradeSummary,
  Verdict,
  Zone,
} from "./types";


/* ───────────── 원본 자료 모양 (파이프라인 · 철도 · 공매 파일의 필요한 열만) ───────────── */

/** data/zones.json 의 구역 한 개 (snake_case 그대로) */
export interface RawZone {
  id: string;
  name: string;
  sgg: string;
  kind: Kind;
  stage: Stage;
  center: LatLng | null;
  geo: string;
  /** 소규모 정비 세부 유형 (kind === "small" 일 때만, data/small_zones.json) */
  small_type?: SmallType | null;
  biz_type?: string | null;
  lot_text?: string | null;
  road_text?: string | null;
  households?: number | null;
  households_sale?: number | null;
  households_rental?: number | null;
  existing_households?: number | null;
  dates?: Record<string, string>;
  update: { stage: Stage; date: string; source_url: string; checked_on: string } | null;
  new_zone?: { notice: string; source_url: string; checked_on: string; basis?: "release" | "list" } | null;
  live_boundary?: {
    present_sn: string;
    name_official: string;
    area_official_m2: number;
    fetched_on: string;
    source_url: string;
  } | null;
  drawn?: {
    source_url: string;
    source_note: string;
    method: string;
    drawn_on: string;
    area_m2: number;
    area_official_m2: number | null;
  } | null;
}

interface RawBand {
  median: number;
  n: number;
}

/** 연식 밴드 원본 칸 묶음 (trades_index 의 land_ppp 모양) */
interface RawLandPpp {
  new10: RawBand | null;
  mid11_30: RawBand | null;
  old31: RawBand | null;
  detached: (RawBand & { dongs?: string[] }) | null;
}

/** data/trades_index.json */
export interface RawTradesIndex {
  as_of: string;
  zones: Record<
    string,
    {
      count_24m: number;
      land_ppp: RawLandPpp | null;
      latest: { amount: number; date: string } | null;
      /** 장기 기간(키 "36" · "60" · "120"). 파일이 없으면 빈 객체로 본다. */
      periods?: Record<string, { count: number; land_ppp: RawLandPpp | null }>;
    }
  >;
}

/** data/items.json 의 소식 한 줄 */
export interface RawItem {
  id: string;
  zone_id: string;
  type: "news" | "video";
  title: string;
  publisher: string;
  published: string | null;
  url: string;
  verdict: Verdict;
  claim: string;
  primary_url: string | null;
  checked_on: string | null;
}

/** GeoJSON feature 의 필요한 부분 */
export interface GeoFeature {
  type: "Feature";
  properties: Record<string, unknown> | null;
  geometry: { type: string; coordinates: unknown } | null;
}

/** 철도 원본 — lines.json · sections.geojson · stations.json (sudogwon-onbid-web 과 같은 꼴) */
export interface LinesJson {
  lines: { id: string; name: string; sections: { id: string; stage: number }[] }[];
}
export interface SectionsGeojson {
  features: { properties: { section_id: string }; geometry: { type: string; coordinates: unknown } }[];
}
export interface RawStation {
  lat: number;
  lon: number;
  name: string;
}

/** 공매 피드 items.json 한 줄 (회차). schema 1 · 2 공통 필드 */
export interface FeedItem {
  id: string;
  nm: string;
  sd: string;
  sgg: string;
  emd?: string;
  lat: number;
  lng: number;
  geo: "building" | "approx" | "none";
  use: string;
  prpt: string;
  apr?: number;
  min?: number;
  mint?: string;
  rate?: number;
  fail: number;
  stat: string;
  bs?: string;
  be?: string;
  pv: boolean;
  bat?: boolean;
  url: string;
  seen: string;
}

/* ───────────── 내부 타입 (화면 타입에 없는 중간 값) ───────────── */

/** 입찰 회차 — 피드 한 줄 (sudogwon-onbid-web 과 같은 꼴) */
interface Round {
  id: string;
  min?: number;
  mint?: string;
  rate?: number;
  fail: number;
  stat: string;
  bs?: string;
  be?: string;
  pv: boolean;
  url: string;
}

/** 물건 — 같은 물건관리번호의 회차를 묶는다 (SPEC D18) */
export interface Unit {
  uid: string;
  nm: string;
  sd: string;
  sgg: string;
  emd?: string;
  lat: number;
  lng: number;
  geo: "building" | "approx" | "none";
  use: string;
  prpt: string;
  apr?: number;
  seen: string;
  rounds: Round[];
  bat?: boolean;
  g: number;
}

/** 새 역 (stations.json 의 new 를 노선에 붙인 것) */
export interface StationRow {
  i: number;
  name: string;
  line: string;
  tier: Tier;
  lat: number;
  lng: number;
}

/** 지하철 (data/subway.geojson 에서 뽑은 것) */
export interface SubwayData {
  stations: { name: string; lat: number; lng: number }[];
  lines: { ref: string; parts: [number, number][][] }[];
}

/* ───────────── 지하철 ───────────── */

/**
 * subway.geojson 을 역 점과 노선 선형으로 나눈다. 역은 kind=station 인 Point, 노선은 ref 가 있는 선.
 * @param geojson 파이프라인의 지하철 FeatureCollection
 */
export function buildSubwayData(geojson: { features: GeoFeature[] }): SubwayData {
  const stations: SubwayData["stations"] = [];
  const lines: SubwayData["lines"] = [];
  for (const f of geojson.features) {
    const g = f.geometry;
    if (!g) continue;
    const props = f.properties ?? {};
    if (g.type === "Point" && props.kind === "station") {
      const [lng, lat] = g.coordinates as [number, number];
      stations.push({ name: String(props.name ?? ""), lat, lng });
    } else if ((g.type === "LineString" || g.type === "MultiLineString") && typeof props.ref === "string") {
      const parts = g.type === "LineString" ? [g.coordinates as [number, number][]] : (g.coordinates as [number, number][][]);
      lines.push({ ref: props.ref, parts });
    }
  }
  return { stations, lines };
}

/** 300m 안의 노선 기준 — 역에서 이 거리 안에 있는 가장 가까운 노선의 ref 를 역의 노선으로 쓴다. */
const SUBWAY_LINE_NEAR_M = 300;

/**
 * 구역 중심에서 가장 가까운 지하철역. 역의 노선은 역에서 300m 안의 가장 가까운 노선 ref (없으면 "").
 * @param center 구역 중심
 * @param data 지하철 역 · 노선
 * @returns 가장 가까운 역 · 없으면 null
 */
export function nearestSubway(center: LatLng, data: SubwayData): Near | null {
  let best: { name: string; lat: number; lng: number; d: number } | null = null;
  for (const st of data.stations) {
    const d = haversine(center.lat, center.lng, st.lat, st.lng);
    if (best === null || d < best.d) best = { ...st, d };
  }
  if (best === null) return null;

  let line = "";
  let lineD = Infinity;
  for (const ln of data.lines) {
    // 선 도형은 Shape 의 링 하나처럼 다뤄 점에서 선분까지 거리를 잰다
    const d = distToBoundaryM(best.lng, best.lat, [ln.parts]);
    if (d <= SUBWAY_LINE_NEAR_M && d < lineD) {
      lineD = d;
      line = ln.ref;
    }
  }
  return { name: best.name, line, distM: Math.round(best.d) };
}

/** 지하철역 글자 검색에 쓰는 반경 (m) — 구역 중심에서 이 거리 안의 역 이름을 모두 싣는다 (F33) */
export const STATION_SEARCH_RADIUS_M = 1000;

/**
 * 구역 중심에서 반경 안의 지하철역 이름. 가까운 순, 같은 이름은 가장 가까운 한 번만 넣는다.
 * @param center 구역 중심
 * @param data 지하철 역 · 노선
 * @param radiusM 반경 (m, 이하 포함)
 * @returns 역 이름 목록 (없으면 빈 목록)
 */
export function stationsWithin(center: LatLng, data: SubwayData, radiusM: number): string[] {
  const found = data.stations
    .map((st) => ({ name: st.name, d: haversine(center.lat, center.lng, st.lat, st.lng) }))
    .filter((s) => s.d <= radiusM)
    .sort((a, b) => a.d - b.d);
  return [...new Set(found.map((s) => s.name))];
}

/* ───────────── 철도 (sudogwon-onbid-web 의 buildLines · buildStations 를 옮김) ───────────── */

const tierOfStage = (stage: number): Tier | null => {
  if (stage === 5 || stage === 6) return 1;
  if (stage === 3 || stage === 4) return 2;
  if (stage === 1 || stage === 2) return 3;
  return null;
};

/**
 * lines.json 과 sections.geojson 을 구간 id 로 이어 노선 선형 목록을 만든다.
 * 개통(7) 구간과 점 도형은 뺀다. 좌표는 [lng,lat] → [lat,lng] 로 바꾼다.
 * @param linesJson 노선 원본
 * @param sectionsGeojson 구간 선형 원본
 */
export function buildLines(linesJson: LinesJson, sectionsGeojson: SectionsGeojson): RailLine[] {
  const meta = new Map<string, { line: string; tier: Tier }>();
  for (const line of linesJson.lines) {
    for (const sec of line.sections) {
      const tier = tierOfStage(sec.stage);
      if (tier !== null) meta.set(sec.id, { line: line.name, tier });
    }
  }
  const out: RailLine[] = [];
  for (const feat of sectionsGeojson.features) {
    const m = meta.get(feat.properties.section_id);
    if (m === undefined) continue;
    const g = feat.geometry;
    let parts: number[][][];
    if (g.type === "LineString") parts = [g.coordinates as number[][]];
    else if (g.type === "MultiLineString") parts = g.coordinates as number[][][];
    else continue;
    const coords = parts.map((part) => part.map(([lng, lat]) => [lat, lng] as [number, number]));
    out.push({ sectionId: feat.properties.section_id, line: m.line, tier: m.tier, coords });
  }
  return out;
}

/** 원본 역 이름 → 표시 이름. 숫자 · 코드만 있으면 「<노선> 새 역」, 아니면 「(가칭)」. */
export function stationName(raw: string, line: string): string {
  if (/^[A-Za-z]*\d+[A-Za-z]*$/.test(raw)) return `${line} 새 역`;
  return `${raw}(가칭)`;
}

/**
 * 새 역마다 모든 구간 꼭짓점까지 가장 가까운 구간의 노선 · 등급을 붙인다.
 * @throws 구간이 하나도 없으면 오류
 */
export function buildStations(rawNew: RawStation[], lines: RailLine[]): StationRow[] {
  if (lines.length === 0) throw new Error("노선 구간이 없어 역에 노선을 붙일 수 없다");
  return rawNew.map((raw, i) => {
    let best = { d: Infinity, line: "", tier: 1 as Tier };
    for (const lf of lines) {
      for (const part of lf.coords) {
        for (const [la, lo] of part) {
          const d = haversine(raw.lat, raw.lon, la, lo);
          if (d < best.d) best = { d, line: lf.line, tier: lf.tier };
        }
      }
    }
    return { i, name: stationName(raw.name, best.line), line: best.line, tier: best.tier, lat: raw.lat, lng: raw.lon };
  });
}

/* ───────────── 공매 (sudogwon-onbid-web 의 buildUnits 를 옮김) ───────────── */

/** 피드 id 의 물건관리번호 — ':' 앞. */
function uidOf(id: string): string {
  const i = id.indexOf(":");
  return i < 0 ? id : id.slice(0, i);
}

/** 회차 정렬: be 오름차순(문자열), be 없는 것 뒤, 같으면 id 오름차순. */
function compareRounds(a: FeedItem, b: FeedItem): number {
  if (a.be === undefined && b.be !== undefined) return 1;
  if (a.be !== undefined && b.be === undefined) return -1;
  if (a.be !== undefined && b.be !== undefined && a.be !== b.be) return a.be < b.be ? -1 : 1;
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
}

function roundOf(it: FeedItem): Round {
  const r: Round = { id: it.id, fail: it.fail, stat: it.stat, pv: it.pv, url: it.url };
  if (it.min !== undefined) r.min = it.min;
  if (it.mint !== undefined) r.mint = it.mint;
  if (it.rate !== undefined) r.rate = it.rate;
  if (it.bs !== undefined) r.bs = it.bs;
  if (it.be !== undefined) r.be = it.be;
  return r;
}

/**
 * 피드 회차들을 물건관리번호로 묶어 물건 목록을 만든다 (SPEC D18). 역 붙이기는 하지 않는다.
 * @param feed 피드 회차 목록
 * @returns uid 오름차순 물건 목록
 */
export function buildUnits(feed: FeedItem[]): Unit[] {
  const groups = new Map<string, FeedItem[]>();
  for (const it of feed) {
    const uid = uidOf(it.id);
    const rows = groups.get(uid);
    if (rows === undefined) groups.set(uid, [it]);
    else rows.push(it);
  }
  const ordered = [...groups].map(([uid, rows]) => ({ uid, rows: rows.slice().sort(compareRounds) }));

  const buildingCount = new Map<string, number>();
  for (const { rows } of ordered) {
    const head = rows[0];
    if (head.geo !== "building") continue;
    const key = `${head.lat},${head.lng}`;
    buildingCount.set(key, (buildingCount.get(key) ?? 0) + 1);
  }

  const units: Unit[] = ordered.map(({ uid, rows }) => {
    const head = rows[0];
    const seen = rows.reduce((m, r) => (r.seen < m ? r.seen : m), head.seen);
    const unit: Unit = {
      uid,
      nm: head.nm,
      sd: head.sd,
      sgg: head.sgg,
      lat: head.lat,
      lng: head.lng,
      geo: head.geo,
      use: head.use,
      prpt: head.prpt,
      seen,
      rounds: rows.map(roundOf),
      g: head.geo === "building" ? (buildingCount.get(`${head.lat},${head.lng}`) ?? 1) : 1,
    };
    if (head.emd !== undefined) unit.emd = head.emd;
    if (rows.some((r) => r.bat === true)) unit.bat = true;
    if (head.apr !== undefined) unit.apr = head.apr;
    return unit;
  });
  return units.sort((a, b) => (a.uid < b.uid ? -1 : a.uid > b.uid ? 1 : 0));
}

/**
 * 서울 물건 중 좌표가 건물(building) 또는 근사(approx)인 것만 화면용 OnbidUnit 으로 바꾼다.
 * 마지막 회차(마감이 가장 늦은 것)의 최저가 · 낙찰가율 · 링크를 쓴다.
 * @param feed 피드 회차 목록 (전국 가능)
 */
export function toOnbidUnits(feed: FeedItem[]): OnbidUnit[] {
  const seoul = feed.filter((it) => it.sd.includes("서울"));
  const out: OnbidUnit[] = [];
  for (const u of buildUnits(seoul)) {
    if (u.geo !== "building" && u.geo !== "approx") continue;
    const last = u.rounds[u.rounds.length - 1];
    out.push({
      uid: u.uid,
      nm: u.nm,
      use: u.use,
      lat: u.lat,
      lng: u.lng,
      min: last.min ?? null,
      rate: last.rate ?? null,
      url: last.url,
    });
  }
  return out;
}

/* ───────────── 구역 · 실거래 · 소식 ───────────── */

/** 실거래 요약 맞추기 (trades_index → TradeSummary). */
export function toTradeSummary(raw: RawTradesIndex["zones"][string]): TradeSummary {
  const periods: TradeSummary["periods"] = {};
  for (const key of ["36", "60", "120"] as const) {
    const p = raw.periods?.[key];
    if (p) periods[key] = { count: p.count, landPpp: toLandPpp(p.land_ppp) };
  }
  return {
    count24m: raw.count_24m,
    landPpp: toLandPpp(raw.land_ppp),
    latest: raw.latest ? { amount: raw.latest.amount, date: raw.latest.date } : null,
    periods,
  };
}

/** 연식 밴드 칸 묶음 맞추기(snake_case 칸 → camelCase, 없으면 null). */
function toLandPpp(raw: RawLandPpp | null | undefined): TradeSummary["landPpp"] {
  const band = (b: RawBand | null | undefined): Band | null => (b ? { median: b.median, n: b.n } : null);
  const det = raw?.detached;
  const detached: DetachedBand | null = det ? { median: det.median, n: det.n, dongs: det.dongs ?? [] } : null;
  return {
    new10: band(raw?.new10),
    mid11_30: band(raw?.mid11_30),
    old31: band(raw?.old31),
    detached,
  };
}

/** 소식 한 줄 맞추기. 제목에 「불일치」가 있으면 판정은 conflict. */
export function toItem(raw: RawItem): Item {
  return {
    id: raw.id,
    zoneId: raw.zone_id,
    type: raw.type,
    title: raw.title,
    publisher: raw.publisher,
    published: raw.published ?? null,
    url: raw.url,
    verdict: raw.title.includes("불일치") ? "conflict" : raw.verdict,
    claim: raw.claim,
    primaryUrl: raw.primary_url ?? null,
    checkedOn: raw.checked_on ?? null,
  };
}

/** 구역 자료를 화면용 Zone 으로 바꾸는 데 필요한 외부 자료 묶음. */
export interface ZoneSources {
  /** zones.geojson 의 id → 도형 geometry */
  boundaries: Map<string, { type: string; coordinates: unknown }>;
  trades: RawTradesIndex | null;
  subway: SubwayData;
  rail: RailStation[] | null;
  railLines: RailLine[] | null;
  onbid: OnbidUnit[] | null;
}

/**
 * zones.json 한 줄 → Zone. 경계 · 실거래 · 지하철 · 철도 · 공매 값을 붙인다.
 * 공매가 없으면(null) 두 값 모두 0 이다 — 상태는 sources.onbid 로 알린다.
 * @param raw zones.json 구역
 * @param src 외부 자료
 */
export function toZone(raw: RawZone & { center: LatLng }, src: ZoneSources): Zone {
  const geom = src.boundaries.get(raw.id) ?? null;
  const shape = shapeOf(geom);
  const tradeRaw = src.trades?.zones[raw.id];
  const onbidUnits = src.onbid ?? [];
  return {
    id: raw.id,
    name: raw.name,
    sgg: raw.sgg,
    kind: raw.kind,
    smallType: raw.kind === "small" ? (raw.small_type ?? null) : null,
    stage: raw.stage,
    center: raw.center,
    geo: raw.geo,
    hasBoundary: geom !== null,
    bizType: raw.biz_type ?? null,
    lot: raw.lot_text ?? null,
    road: raw.road_text ?? null,
    households: raw.households ?? null,
    householdsSale: raw.households_sale ?? null,
    householdsRental: raw.households_rental ?? null,
    existingHouseholds: raw.existing_households ?? null,
    dates: raw.dates ?? {},
    update: raw.update
      ? { stage: raw.update.stage, date: raw.update.date, sourceUrl: raw.update.source_url, checkedOn: raw.update.checked_on }
      : null,
    newZone: raw.new_zone
      ? {
          notice: raw.new_zone.notice,
          sourceUrl: raw.new_zone.source_url,
          checkedOn: raw.new_zone.checked_on,
          basis: raw.new_zone.basis ?? "release",
        }
      : null,
    drawn: raw.drawn
      ? {
          sourceUrl: raw.drawn.source_url,
          sourceNote: raw.drawn.source_note,
          method: raw.drawn.method,
          drawnOn: raw.drawn.drawn_on,
          areaM2: raw.drawn.area_m2,
          areaOfficialM2: raw.drawn.area_official_m2 ?? null,
        }
      : null,
    liveBoundary: raw.live_boundary
      ? {
          presentSn: raw.live_boundary.present_sn,
          nameOfficial: raw.live_boundary.name_official,
          areaOfficialM2: raw.live_boundary.area_official_m2,
          fetchedOn: raw.live_boundary.fetched_on,
          sourceUrl: raw.live_boundary.source_url,
        }
      : null,
    trades: tradeRaw ? toTradeSummary(tradeRaw) : null,
    nearSubway: nearestSubway(raw.center, src.subway),
    stationsNear: stationsWithin(raw.center, src.subway, STATION_SEARCH_RADIUS_M),
    nearRail: nearRail(raw.center, src.rail),
    nearRailLine: nearRailLine(raw.center, src.railLines),
    onbidInside: src.onbid ? onbidInside(shape, onbidUnits) : 0,
    onbid500m: src.onbid ? onbid500m(raw.center, shape, onbidUnits) : 0,
  };
}

/* ───────────── 전체 조립 ───────────── */

/** 빌드 입력 한 묶음. 철도·공매가 없으면 null. */
export interface SiteInputs {
  builtAt: string;
  zones: { official_as_of: string; zones: RawZone[] };
  geojson: { features: { properties: { id: string } | null; geometry: { type: string; coordinates: unknown } | null }[] };
  /** 소규모 정비 (data/small_zones.json 의 zones) — 없으면 빈 목록 (F32) */
  smallZones?: RawZone[];
  /** 소규모 정비 경계 (data/small_zones.geojson) — 없으면 경계 없이 중심만 */
  smallGeojson?: SiteInputs["geojson"] | null;
  tradesIndex: RawTradesIndex | null;
  items: { items: RawItem[] };
  subway: { features: GeoFeature[] };
  rail: { lines: LinesJson; stations: { new: RawStation[] }; sections: SectionsGeojson } | null;
  onbidFeed: FeedItem[] | null;
  sources: { rail: SourceState; onbid: SourceState };
}

/** GeoJSON 의 properties.id → geometry 맵 */
function geometryMap(geojson: SiteInputs["geojson"]): Map<string, { type: string; coordinates: unknown }> {
  const out = new Map<string, { type: string; coordinates: unknown }>();
  for (const f of geojson.features) {
    if (f.properties && f.geometry) out.set(f.properties.id, f.geometry);
  }
  return out;
}

/**
 * 원본 입력을 화면용 SiteData 한 개로 조립한다. 순수 함수이며 입출력은 하지 않는다.
 * @param input 빌드 입력
 */
export function buildSite(input: SiteInputs): SiteData {
  const boundaries = geometryMap(input.geojson);

  let railLines: RailLine[] | null = null;
  let railStations: RailStation[] | null = null;
  if (input.rail) {
    const lines = buildLines(input.rail.lines, input.rail.sections);
    const stations = buildStations(input.rail.stations.new, lines);
    railLines = lines.map((l) => ({ sectionId: l.sectionId, line: l.line, tier: l.tier, coords: l.coords }));
    railStations = stations.map((s) => ({ name: s.name, line: s.line, tier: s.tier, lat: s.lat, lng: s.lng }));
  }

  const onbid = input.onbidFeed ? toOnbidUnits(input.onbidFeed) : null;
  const subway = buildSubwayData({ features: input.subway.features });
  const src: ZoneSources = { boundaries, trades: input.tradesIndex, subway, rail: railStations, railLines, onbid };
  // 소규모 정비는 경계 자료만 따로 쓴다 (같은 toZone 경로)
  const smallSrc: ZoneSources = { ...src, boundaries: geometryMap(input.smallGeojson ?? { features: [] }) };
  const small = (input.smallZones ?? []).flatMap((z) => (z.center ? [toZone({ ...z, center: z.center }, smallSrc)] : []));

  return {
    builtAt: input.builtAt,
    officialAsOf: input.zones.official_as_of,
    tradesAsOf: input.tradesIndex?.as_of ?? "",
    sources: input.sources,
    // 중심 좌표가 없는 구역(geo none)은 지도에 놓을 수 없어 빼고, 빼는 수는 scripts/prepare.ts 가 경고한다
    zones: input.zones.zones.flatMap((z) => (z.center ? [toZone({ ...z, center: z.center }, src)] : [])),
    small,
    items: input.items.items.map(toItem),
    railLines,
    railStations,
    onbid,
  };
}
