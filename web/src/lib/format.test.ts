import { describe, expect, it } from "vitest";

import { drawnNote, liveNote, formatAmount, formatMan, newZoneBasisTag, GROUP_COLOR, GROUP_LABEL, KIND_LABEL, SMALL_TYPE_LABEL, shortSmallName, STAGE_LABEL, stageGroup, VERDICT_STYLE, zonePpp } from "./format";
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
  it("단계 이름 13개(추진 중 포함) · 종류 이름 5개", () => {
    expect(Object.keys(STAGE_LABEL)).toHaveLength(13);
    expect(STAGE_LABEL.planned).toBe("기획 완료"); // 경계 자료 PP0103 「신속통합기획/기획완료」
    expect(STAGE_LABEL.construction).toBe("착공");
    expect(KIND_LABEL).toEqual({ redev: "재개발", rebuild: "재건축", sintong: "신통기획", moatown: "모아타운", small: "소규모 정비" });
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

describe("소규모 정비 (F32) — 추진 중 단계 · 이름", () => {
  it("prep 은 묶음 0 이고 이름은 「추진 중」", () => {
    expect(stageGroup("prep")).toBe(0);
    expect(STAGE_LABEL.prep).toBe("추진 중");
  });

  it("종류 이름과 세부 유형 이름", () => {
    expect(KIND_LABEL.small).toBe("소규모 정비");
    expect(SMALL_TYPE_LABEL).toEqual({ garo: "가로주택", jayul: "자율주택", small_rebuild: "소규모재건축", small_redev: "소규모재개발" });
  });
});

describe("shortSmallName", () => {
  it("drops (가칭) · 번지 · 일대 · 사업 꼬리를 떼어 짧게", () => {
    expect(shortSmallName("(가칭) 합정동 433-45번지일대 가로주택정비사업")).toBe("합정동 433-45");
    expect(shortSmallName("망원동 459번지 일대 가로주택정비사업")).toBe("망원동 459");
    expect(shortSmallName("인경서진빌라 가로주택정비사업")).toBe("인경서진빌라");
    expect(shortSmallName("성도.서광 가로주택정비사업")).toBe("성도.서광");
  });
});

describe("newZoneBasisTag", () => {
  const nz = (basis: "release" | "list") => ({ notice: "n", sourceUrl: "", checkedOn: "2026-12-05", basis });
  it("신통 후보지만 근거 표식을 단다", () => {
    expect(newZoneBasisTag({ kind: "sintong", newZone: nz("list") } as unknown as Zone)?.short).toBe("확인 필요");
    expect(newZoneBasisTag({ kind: "sintong", newZone: nz("release") } as unknown as Zone)?.short).toBe("보도자료");
    expect(newZoneBasisTag({ kind: "redev", newZone: nz("release") } as unknown as Zone)).toBeNull();
    expect(newZoneBasisTag({ kind: "sintong", newZone: null } as unknown as Zone)).toBeNull();
  });
});

describe("drawnNote — 그린 근사 경계 안내", () => {
  it("그린 면적과 공식 면적을 천 단위 쉼표로 적는다", () => {
    const zone = { drawn: { sourceUrl: "https://x.go.kr", sourceNote: "위치도", method: "m", drawnOn: "2026-12-05", areaM2: 41455, areaOfficialM2: 40735.5 } } as unknown as Zone;
    expect(drawnNote(zone)).toBe("경계: 서울시 위치도를 보고 그린 근사 경계 (그린 면적 41,455㎡ · 공식 40,736㎡)");
  });
  it("공식 면적이 없으면 그린 면적만", () => {
    const zone = { drawn: { sourceUrl: "https://x.go.kr", sourceNote: "위치도", method: "m", drawnOn: "2026-12-05", areaM2: 1234567, areaOfficialM2: null } } as unknown as Zone;
    expect(drawnNote(zone)).toBe("경계: 서울시 위치도를 보고 그린 근사 경계 (그린 면적 1,234,567㎡)");
  });
  it("그린 경계가 없으면 null", () => {
    expect(drawnNote({ drawn: null } as unknown as Zone)).toBeNull();
  });
  it("OSM 단지 윤곽이면 그렇게 적는다", () => {
    const zone = { drawn: { sourceUrl: "https://www.openstreetmap.org/way/1", sourceNote: "OSM", method: "m", drawnOn: "2026-12-05", areaM2: 13250, areaOfficialM2: null } } as unknown as Zone;
    expect(drawnNote(zone)).toBe("경계: OpenStreetMap 단지 윤곽을 쓴 근사 경계 (그린 면적 13,250㎡)");
  });
  it("고시 결정도(토지이음 · 서울시 고시 게시물)를 보고 그렸으면 그렇게 적는다", () => {
    for (const sourceUrl of ["https://www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=645104", "https://news.seoul.go.kr/citybuild/archives/544477"]) {
      const zone = { drawn: { sourceUrl, sourceNote: "결정도", method: "m", drawnOn: "2026-12-06", areaM2: 5000, areaOfficialM2: 5100 } } as unknown as Zone;
      expect(drawnNote(zone)).toBe("경계: 서울시 고시 결정도를 보고 그린 근사 경계 (그린 면적 5,000㎡ · 공식 5,100㎡)");
    }
  });
});

describe("liveNote — 서울플랜+ 공식 경계 안내 (D33)", () => {
  it("조회 날짜와 공식 면적을 보인다", () => {
    const zone = { liveBoundary: { presentSn: "11230UQ120PS202609160001", nameOfficial: "신설동역세권", areaOfficialM2: 17414, fetchedOn: "2026-12-06", sourceUrl: "https://urban.seoul.go.kr/view/html/PMNU1110000001" } } as unknown as Zone;
    expect(liveNote(zone)).toBe("경계: 서울도시공간포털 서울플랜+ 공식 경계 (2026-12-06 조회 · 면적 17,414㎡) — 반기 경계 자료 다음 판 전");
  });
  it("공식 경계가 없으면 null", () => {
    expect(liveNote({ liveBoundary: null } as unknown as Zone)).toBeNull();
  });
});
