// 화면 표시용 상수와 숫자 · 단계 변환 함수.
import type { Kind, SmallType, Stage, StageGroup, Verdict, Zone } from "./types";

/** 단계 → 5묶음 (DESIGN §3): 0 후보 · 1 지정 · 2 사업 · 3 관리처분 · 4 착공 */
export function stageGroup(stage: Stage): StageGroup {
  switch (stage) {
    case "prep":
      return 0;
    case "planned":
    case "planning":
    case "proposed":
    case "selected":
    case "notified":
      return 0;
    case "designated":
    case "committee":
      return 1;
    case "association":
    case "design_review":
    case "project":
      return 2;
    case "disposal":
      return 3;
    case "construction":
      return 4;
  }
}

/** 묶음 색 (DESIGN §3) */
export const GROUP_COLOR = ["#7B8494", "#2F66C8", "#1E3F9A", "#B54F08", "#23272F"] as const;

/** 묶음 이름 (DESIGN §3) */
export const GROUP_LABEL = ["후보·선정·고시", "구역지정·추진위", "조합·심의·사업시행", "관리처분", "착공"] as const;

/** 단계 이름 */
export const STAGE_LABEL: Record<Stage, string> = {
  prep: "추진 중",
  planned: "기획 완료", // 신통 기획 완료(경계 자료 PP0103)
  planning: "계획 수립",
  proposed: "제안",
  selected: "후보지 선정",
  notified: "관리계획 고시",
  designated: "구역 지정",
  committee: "추진위 승인",
  association: "조합 설립",
  design_review: "건축 심의",
  project: "사업시행인가",
  disposal: "관리처분인가",
  construction: "착공",
};

/** 정비사업 종류 이름 */
export const KIND_LABEL: Record<Kind, string> = {
  redev: "재개발",
  rebuild: "재건축",
  sintong: "신통기획",
  moatown: "모아타운",
  small: "소규모 정비",
};

/** 소규모 정비 세부 유형 이름 (F32) */
export const SMALL_TYPE_LABEL: Record<SmallType, string> = {
  garo: "가로주택",
  jayul: "자율주택",
  small_rebuild: "소규모재건축",
  small_redev: "소규모재개발",
};

/** 검증 판정 표시 (제목에 「불일치」가 있으면 conflict) */
export const VERDICT_STYLE: Record<Verdict, { label: string; fg: string; bg: string }> = {
  confirmed: { label: "확인됨", fg: "#1F5BD6", bg: "#EAF1FF" },
  pending: { label: "확인 중", fg: "#8A5A00", bg: "#FFF3D6" },
  conflict: { label: "공식 자료와 다름", fg: "#B3261E", bg: "#FDE7E5" },
};

/**
 * 만원 단위 금액을 읽기 좋게 바꾼다. 1만원 이상이면 「1.59억」(소수 둘째 자리), 아니면 「7,088만」.
 * @param v 만원 단위 금액
 */
export function formatMan(v: number): string {
  if (v >= 10000) return `${(v / 10000).toFixed(2)}억`;
  return `${Math.round(v).toLocaleString("en-US")}만`;
}

/**
 * 실거래 금액 표시. 규칙은 formatMan 과 같다.
 * @param v 만원 단위 금액
 */
export function formatAmount(v: number): string {
  return formatMan(v);
}

/**
 * 구역의 대표 평당가(만원/3.3㎡ 중앙값): 구 31년 이상 → 11~30년 → 10년 이하 순으로 첫 밴드.
 * 단독·다가구 참고값(detached)은 쓰지 않는다. 밴드가 없으면 null.
 * @param zone 구역
 */
export function zonePpp(zone: Zone): number | null {
  const ppp = zone.trades?.landPpp;
  if (!ppp) return null;
  return ppp.old31?.median ?? ppp.mid11_30?.median ?? ppp.new10?.median ?? null;
}

/**
 * 소규모 정비 이름을 라벨용으로 줄인다 — (가칭) · 번지 · 일대 · 「…정비사업」 꼬리를 뗀다.
 * @param name 경계 자료 이름
 */
export function shortSmallName(name: string): string {
  return name
    .replace(/\(가칭\)\s*/g, "")
    .replace(/\s*(가로주택|자율주택|소규모재건축|소규모재개발)?정비사업$/, "")
    .replace(/\s*(가로주택|자율주택|소규모재건축|소규모재개발)사업$/, "")
    .replace(/\s*일[대원재]$/, "")
    .replace(/번지\s*$/, "")
    .replace(/번지/, "")
    .trim();
}

/**
 * 새 구역의 근거 표식 (SPEC v0.6 D30) — 신통 후보지만: 서울시 보도자료 기준 / 정보몽땅 목록 · 확인 필요.
 * 결정고시로 들어온 새 구역 · 공식 자료 구역은 null.
 * @param zone 구역
 */
export function newZoneBasisTag(zone: Zone): { short: string; long: string; caution: boolean } | null {
  if (!zone.newZone || zone.kind !== "sintong") return null;
  if (zone.newZone.basis === "list") {
    return { short: "확인 필요", long: "확인 필요 — 정비사업 정보몽땅 목록에만 있고 서울시 보도자료 · 선정일 미확인", caution: true };
  }
  return { short: "보도자료", long: "서울시 보도자료 기준 — 경계 자료 반영 전", caution: false };
}

/** 넓이 같은 정수를 세 자리 쉼표로 (반올림). */
const grouped = (n: number): string => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");

/**
 * 서울플랜+ 공식 경계의 안내 문장 (live_boundary, D33). 없으면 null.
 */
export function liveNote(zone: Zone): string | null {
  if (!zone.liveBoundary) return null;
  const b = zone.liveBoundary;
  return `경계: 서울도시공간포털 서울플랜+ 공식 경계 (${b.fetchedOn} 조회 · 면적 ${grouped(b.areaOfficialM2)}㎡) — 반기 경계 자료 다음 판 전`;
}

/**
 * 그린 근사 경계의 안내 문장 (drawn). 그린 경계가 없는 구역은 null.
 * @param zone 구역
 */
export function drawnNote(zone: Zone): string | null {
  if (!zone.drawn) return null;
  const official = zone.drawn.areaOfficialM2 === null ? "" : ` · 공식 ${grouped(zone.drawn.areaOfficialM2)}㎡`;
  // 출처가 OSM 단지 윤곽이면 그렇게 적는다 (아파트 재건축, D32)
  // 고시 결정도(토지이음 고시 · 서울시 고시 게시물)를 보고 그렸으면 그렇게 적는다 (T9-3)
  const url = zone.drawn.sourceUrl;
  const how = url.includes("openstreetmap.org")
    ? "OpenStreetMap 단지 윤곽을 쓴 근사 경계"
    : url.includes("eum.go.kr") || url.includes("news.seoul.go.kr/citybuild")
      ? "서울시 고시 결정도를 보고 그린 근사 경계"
      : "서울시 위치도를 보고 그린 근사 경계";
  return `경계: ${how} (그린 면적 ${grouped(zone.drawn.areaM2)}㎡${official})`;
}
