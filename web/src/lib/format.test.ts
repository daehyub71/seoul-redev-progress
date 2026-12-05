import { describe, expect, it } from "vitest";

import { formatAmount, formatMan, GROUP_COLOR, GROUP_LABEL, KIND_LABEL, STAGE_LABEL, stageGroup, VERDICT_STYLE, zonePpp } from "./format";
import type { Stage, Zone } from "./types";

describe("stageGroup — 단계 5묶음 (DESIGN §3)", () => {
  it("후보 · 지정 · 사업 · 관리처분 · 착공", () => {
    const cases: [Stage, number][] = [
      ["planned", 0], ["planning", 0], ["proposed", 0], ["selected", 0], ["notified", 0],
      ["designated", 1], ["committee", 1],
      ["association", 2], ["design_review", 2], ["project", 2],
      ["disposal", 3],
      ["construction", 4],
    ];
    for (const [stage, group] of cases) expect(stageGroup(stage)).toBe(group);
  });
});

describe("표시 상수", () => {
  it("묶음 색 · 이름은 5개", () => {
    expect(GROUP_COLOR).toEqual(["#7B8494", "#2F66C8", "#1E3F9A", "#B54F08", "#23272F"]);
    expect(GROUP_LABEL).toEqual(["후보·선정·고시", "구역지정·추진위", "조합·심의·사업시행", "관리처분", "착공"]);
  });
  it("단계 이름 12개 · 종류 이름 4개", () => {
    expect(Object.keys(STAGE_LABEL)).toHaveLength(12);
    expect(STAGE_LABEL.planned).toBe("후보지");
    expect(STAGE_LABEL.construction).toBe("착공");
    expect(KIND_LABEL).toEqual({ redev: "재개발", rebuild: "재건축", sintong: "신통기획", moatown: "모아타운" });
  });
  it("검증 판정 스타일", () => {
    expect(VERDICT_STYLE.confirmed).toEqual({ label: "확인됨", fg: "#1F5BD6", bg: "#EAF1FF" });
    expect(VERDICT_STYLE.pending.label).toBe("확인 중");
    expect(VERDICT_STYLE.conflict.label).toBe("공식 자료와 다름");
  });
});

describe("formatMan · formatAmount (만원 단위)", () => {
  it("1만원 이상이면 억, 두 자리", () => {
    expect(formatMan(15900)).toBe("1.59억");
    expect(formatMan(10000)).toBe("1.00억");
    expect(formatAmount(35500)).toBe("3.55억");
  });
  it("1억 미만이면 만 단위, 천 단위 콤마", () => {
    expect(formatMan(7088)).toBe("7,088만");
    expect(formatMan(950)).toBe("950만");
  });
});

describe("zonePpp — 연식 구간 중앙값 우선순위", () => {
  const base = { trades: null } as unknown as Zone;
  const withTrades = (landPpp: unknown): Zone => ({ ...base, trades: { count24m: 9, landPpp, latest: null } } as unknown as Zone);

  it("old31 → mid11_30 → new10 순서로 중앙값", () => {
    const z = withTrades({
      new10: { median: 3482, n: 40 },
      mid11_30: { median: 2940, n: 12 },
      old31: { median: 1800, n: 6 },
      detached: null,
    });
    expect(zonePpp(z)).toBe(1800);
    expect(zonePpp(withTrades({ new10: { median: 3482, n: 40 }, mid11_30: { median: 2940, n: 12 }, old31: null, detached: null }))).toBe(2940);
    expect(zonePpp(withTrades({ new10: { median: 3482, n: 40 }, mid11_30: null, old31: null, detached: null }))).toBe(3482);
  });
  it("실거래가 없거나 밴드가 없으면 null (단독 참고값은 쓰지 않는다)", () => {
    expect(zonePpp(base)).toBeNull();
    expect(zonePpp(withTrades({ new10: null, mid11_30: null, old31: null, detached: { median: 2347, n: 183, dongs: ["미아동"] } }))).toBeNull();
  });
});
