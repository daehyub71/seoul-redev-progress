// 화면 표시용 상수와 숫자 · 단계 변환 함수.
import type { Kind, Stage, StageGroup, Verdict, Zone } from "./types";

/** 단계 → 5묶음 (DESIGN §3): 0 후보 · 1 지정 · 2 사업 · 3 관리처분 · 4 착공 */
export function stageGroup(stage: Stage): StageGroup {
  switch (stage) {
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
  planned: "후보지",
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
