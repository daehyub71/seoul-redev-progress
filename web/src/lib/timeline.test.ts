import { describe, expect, it } from "vitest";

import { designationDate, effectiveStage, timelineSteps } from "./timeline";
import type { Kind, Stage, Zone } from "./types";

function zone(kind: Kind, stage: Stage, over: Partial<Zone> = {}): Zone {
  return {
    id: "z1", name: "테스트", sgg: "동작구", kind, stage, center: { lat: 37.5, lng: 126.9 },
    geo: "boundary", hasBoundary: true, bizType: null, lot: null, road: null,
    households: null, householdsSale: null, householdsRental: null, existingHouseholds: null,
    dates: {}, update: null, newZone: null, drawn: null, liveBoundary: null, trades: null, nearSubway: null, nearRail: null,
    nearRailLine: null, onbidInside: 0, onbid500m: 0, smallType: null, stationsNear: [], ...over,
  };
}

describe("timelineSteps — 종류별 단계 순서", () => {
  it("재개발 · 재건축은 구역 지정부터 준공까지 8칸", () => {
    const steps = timelineSteps(zone("redev", "committee"));
    expect(steps.map((s) => s.label)).toEqual([
      "구역 지정", "추진위 승인", "조합 설립", "건축 심의", "사업시행인가", "관리처분인가", "착공", "준공",
    ]);
  });
  it("신통기획은 후보지 선정 · 기획 완료를 앞에 붙인다 (SPEC §1.2 ⓐ → ⓑ)", () => {
    const labels = timelineSteps(zone("sintong", "planned")).map((s) => s.label);
    expect(labels.slice(0, 3)).toEqual(["후보지 선정", "기획 완료", "구역 지정"]);
    expect(labels).toHaveLength(10);
  });
  it("모아타운은 대상지 선정 · 관리계획 고시 · 조합 · 사업시행 · 착공", () => {
    expect(timelineSteps(zone("moatown", "notified")).map((s) => s.label)).toEqual([
      "대상지 선정", "관리계획 고시", "조합 설립", "사업시행인가", "착공",
    ]);
  });
});

describe("timelineSteps — 완료 · 현재 · 날짜", () => {
  it("현재 단계 이전은 완료, 현재 단계는 current, 이후는 날짜가 있을 때만 완료", () => {
    const z = zone("redev", "design_review", { dates: { zone_first: "2025-04-03", association: "2025-06-05", design_review: "2026-05-21" } });
    const steps = timelineSteps(z);
    const byLabel = Object.fromEntries(steps.map((s) => [s.label, s]));
    expect(byLabel["구역 지정"]).toMatchObject({ done: true, current: false, date: "2025-04-03" });
    expect(byLabel["조합 설립"]).toMatchObject({ done: true, current: false });
    expect(byLabel["건축 심의"]).toMatchObject({ done: true, current: true, date: "2026-05-21" });
    expect(byLabel["사업시행인가"]).toMatchObject({ done: false, current: false, date: null });
    expect(byLabel["준공"]).toMatchObject({ done: false, current: false });
  });
  it("날짜만 있고 단계가 앞이면 완료로 본다", () => {
    const z = zone("redev", "committee", { dates: { disposal_first: "2026-04-21" } });
    const byLabel = Object.fromEntries(timelineSteps(z).map((s) => [s.label, s]));
    expect(byLabel["관리처분인가"]).toMatchObject({ done: true, date: "2026-04-21" });
  });
  it("신통 구역 지정은 designated 또는 zone_first 날짜를 쓴다", () => {
    const z = zone("sintong", "designated", { dates: { designated: "2026-01-02" } });
    const step = timelineSteps(z).find((s) => s.label === "구역 지정");
    expect(step?.date).toBe("2026-01-02");
  });
});

describe("effectiveStage · 확인된 변경", () => {
  it("신통 기획 완료(planned)는 후보지 선정(selected) 뒤 단계", () => {
    const z = zone("sintong", "selected", {
      update: { stage: "planned", date: "2026-10-02", sourceUrl: "https://example.test/m", checkedOn: "2026-12-05" },
    });
    expect(effectiveStage(z)).toBe("planned");
    const labels = timelineSteps(z).map((s) => s.label);
    expect(labels.slice(0, 2)).toEqual(["후보지 선정", "기획 완료"]);
    expect(timelineSteps(z).find((s) => s.current)?.label).toBe("기획 완료");
  });
  it("확인된 단계 변경이 있으면 그 단계가 현재", () => {
    const z = zone("sintong", "selected", {
      update: { stage: "designated", date: "2026-11-19", sourceUrl: "https://example.test/a", checkedOn: "2026-12-04" },
    });
    expect(effectiveStage(z)).toBe("designated");
    expect(effectiveStage(zone("redev", "project"))).toBe("project");
  });
  it("변경이 든 단계에 confirmed 표식과 날짜 · 출처가 붙는다", () => {
    const z = zone("sintong", "selected", {
      update: { stage: "designated", date: "2026-11-19", sourceUrl: "https://example.test/a", checkedOn: "2026-12-04" },
    });
    const step = timelineSteps(z).find((s) => s.confirmed);
    expect(step?.label).toBe("구역 지정");
    expect(step?.done).toBe(true);
    expect(step?.current).toBe(true);
    expect(step?.confirmedDate).toBe("2026-11-19");
    expect(step?.sourceUrl).toBe("https://example.test/a");
  });
  it("확인된 변경이 이 종류의 단계에 없으면 어느 칸에도 붙지 않는다", () => {
    const z = zone("redev", "committee", {
      update: { stage: "notified", date: "2026-11-19", sourceUrl: "https://example.test/a", checkedOn: "2026-12-04" },
    });
    expect(timelineSteps(z).some((s) => s.confirmed)).toBe(false);
  });
});

describe("designationDate — 구역 지정 날짜 (zone_first 우선)", () => {
  it("zone_first 가 있으면 designated 보다 먼저 쓴다", () => {
    const z = zone("redev", "designated", { dates: { designated: "2026-01-02", zone_first: "2025-04-03" } });
    expect(designationDate(z)).toBe("2025-04-03");
  });
  it("zone_first 가 없으면 designated, 둘 다 없으면 null", () => {
    expect(designationDate(zone("redev", "designated", { dates: { designated: "2026-01-02" } }))).toBe("2026-01-02");
    expect(designationDate(zone("redev", "designated", { dates: {} }))).toBeNull();
  });
  it("타임라인의 구역 지정 칸도 같은 날짜를 쓴다", () => {
    const z = zone("redev", "designated", { dates: { designated: "2026-01-02", zone_first: "2025-04-03" } });
    expect(timelineSteps(z).find((s) => s.stage === "designated")?.date).toBe("2025-04-03");
  });
});

describe("timelineSteps — 소규모 정비 (F32)", () => {
  it("추진 중 → 조합 설립 → 건축 심의 → 사업시행인가 → 착공, 날짜 없음", () => {
    const steps = timelineSteps(zone("small", "design_review"));
    expect(steps.map((s) => s.label)).toEqual(["추진 중", "조합 설립", "건축 심의", "사업시행인가", "착공"]);
    expect(steps.every((s) => s.date === null)).toBe(true);
    expect(steps.find((s) => s.current)?.label).toBe("건축 심의");
  });

  it("추진 중 단계는 맨 앞 칸이 현재 단계", () => {
    const steps = timelineSteps(zone("small", "prep"));
    expect(steps[0]).toMatchObject({ label: "추진 중", current: true, done: true });
    expect(steps[1].done).toBe(false);
  });
});
