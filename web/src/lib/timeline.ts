// 구역 진행현황 타임라인 — 종류별 단계 순서 · 완료 · 현재 단계 · 확인된 변경 표식 (F15 · F16).
import type { Kind, Stage, Zone } from "./types";

/** 단계 순서 — 종류와 무관하게 진행 순서를 잡는다 (신통 · 모아타운 · 재개발 경로가 섞여도 비교 가능). */
const STAGE_ORDER: Record<Stage, number> = {
  // 신통: 후보지 선정(selected) → 기획 완료(planned) → 구역 지정. planned 는 「기획 완료」(경계 자료 PP0103)
  prep: -1, proposed: 0, selected: 1, planned: 2, planning: 3, notified: 4, designated: 5,
  committee: 6, association: 7, design_review: 8, project: 9, disposal: 10, construction: 11,
};

interface PathItem {
  stage: Stage | null; // null 이면 준공 (단계 값이 없다)
  label: string;
  dateKeys: string[]; // zones.json dates 키 후보 (앞에서부터 찾는다)
}

const REDEV_PATH: PathItem[] = [
  { stage: "designated", label: "구역 지정", dateKeys: [] }, // 날짜는 designationDate 로 찾는다
  { stage: "committee", label: "추진위 승인", dateKeys: ["committee"] },
  { stage: "association", label: "조합 설립", dateKeys: ["association"] },
  { stage: "design_review", label: "건축 심의", dateKeys: ["design_review"] },
  { stage: "project", label: "사업시행인가", dateKeys: ["project_first"] },
  { stage: "disposal", label: "관리처분인가", dateKeys: ["disposal_first"] },
  { stage: "construction", label: "착공", dateKeys: ["construction"] },
  { stage: null, label: "준공", dateKeys: [] },
];

/** 소규모 정비 경로 (F32) — 날짜는 경계 자료에 없어 붙이지 않는다 */
const SMALL_PATH: PathItem[] = [
  { stage: "prep", label: "추진 중", dateKeys: [] },
  { stage: "association", label: "조합 설립", dateKeys: [] },
  { stage: "design_review", label: "건축 심의", dateKeys: [] },
  { stage: "project", label: "사업시행인가", dateKeys: [] },
  { stage: "construction", label: "착공", dateKeys: [] },
];

const PATHS: Record<Kind, PathItem[]> = {
  small: SMALL_PATH,
  redev: REDEV_PATH,
  rebuild: REDEV_PATH,
  sintong: [
    { stage: "selected", label: "후보지 선정", dateKeys: [] },
    { stage: "planned", label: "기획 완료", dateKeys: [] },
    ...REDEV_PATH,
  ],
  moatown: [
    { stage: "selected", label: "대상지 선정", dateKeys: [] },
    { stage: "notified", label: "관리계획 고시", dateKeys: ["notified"] },
    { stage: "association", label: "조합 설립", dateKeys: ["association"] },
    { stage: "project", label: "사업시행인가", dateKeys: ["project_first"] },
    { stage: "construction", label: "착공", dateKeys: ["construction"] },
  ],
};

export interface TimelineStep {
  key: string; // React key 용 (단계 값 또는 준공)
  label: string; // 단계 이름
  stage: Stage | null;
  date: string | null; // 공식 자료 날짜
  done: boolean; // 날짜가 있거나 현재 단계 이전
  current: boolean; // 현재 단계 (「· 현재 단계」)
  confirmed: boolean; // 확인된 변경(zones.json update)이 든 단계
  confirmedDate: string | null;
  sourceUrl: string | null;
}

/**
 * 구역 지정 날짜. zone_first 를 먼저 보고 없으면 designated 를 쓴다 (타임라인 · 비교 표 공용).
 * @param zone 구역
 * @returns 날짜 문자열 · 없으면 null
 */
export function designationDate(zone: Zone): string | null {
  return zone.dates.zone_first || zone.dates.designated || null;
}

/**
 * 확인된 변경을 반영한 현재 단계. update 가 zone.stage 보다 뒤 단계일 때만 쓴다.
 * @param zone 구역
 */
export function effectiveStage(zone: Zone): Stage {
  const update = zone.update;
  if (update && STAGE_ORDER[update.stage] > STAGE_ORDER[zone.stage]) return update.stage;
  return zone.stage;
}

/**
 * 구역의 진행현황 칸 목록을 만든다. 현재 단계와 같은 칸이 없으면(예: 종류가 다른 단계)
 * 현재 단계 이하 가운데 가장 뒤 칸을 현재로 본다.
 * @param zone 구역
 */
export function timelineSteps(zone: Zone): TimelineStep[] {
  const path = PATHS[zone.kind];
  const current = effectiveStage(zone);
  const currentOrder = STAGE_ORDER[current];

  let currentIndex = path.findIndex((item) => item.stage === current);
  if (currentIndex < 0) {
    currentIndex = -1;
    path.forEach((item, i) => {
      if (item.stage !== null && STAGE_ORDER[item.stage] <= currentOrder) currentIndex = i;
    });
  }

  return path.map((item, i) => {
    const date =
      item.stage === "designated"
        ? designationDate(zone)
        : item.dateKeys.map((k) => zone.dates[k]).find((d): d is string => Boolean(d)) ?? null;
    const reached = item.stage !== null && currentIndex >= 0 && i <= currentIndex;
    const isUpdate = zone.update !== null && item.stage === zone.update.stage;
    return {
      key: item.stage ?? "completed",
      label: item.label,
      stage: item.stage,
      date,
      done: date !== null || reached,
      current: i === currentIndex,
      confirmed: isUpdate,
      confirmedDate: isUpdate && zone.update ? zone.update.date : null,
      sourceUrl: isUpdate && zone.update ? zone.update.sourceUrl : null,
    };
  });
}
