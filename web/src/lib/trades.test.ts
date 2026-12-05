import { describe, expect, it } from "vitest";

import {
  bandCards,
  fromLabel,
  filterRows,
  PERIODS,
  pageRows,
  periodSummary,
  pppText,
  shortDate,
  sortRowsDesc,
  trendBars,
  tradeTitle,
  yearlyMeans,
} from "./trades";
import type { TradeFile, TradeRow, TradeSummary } from "./types";

function row(over: Partial<TradeRow>): TradeRow {
  return {
    date: "2026-11-01", use: "연립다세대", built: 2010, lot: "상도동 1", floor: 1,
    amount: 9000, area: 40, land: 25, ppp: 9000, cancelled: false, ...over,
  };
}

describe("yearlyMeans — 연도별 평당가 평균", () => {
  it("월별 ppp_multi 의 연평균, 값이 없는 해는 null, 빈 해도 채운다", () => {
    const monthly = [
      { ym: "2006-01", n: 2, ppp_multi: 1000 },
      { ym: "2006-07", n: 1, ppp_multi: 1200 },
      { ym: "2007-03", n: 0, ppp_multi: null },
      { ym: "2008-05", n: 3, ppp_multi: 3000 },
    ];
    expect(yearlyMeans(monthly)).toEqual([
      { year: 2006, ppp: 1100, n: 3 },
      { year: 2007, ppp: null, n: 0 },
      { year: 2008, ppp: 3000, n: 3 },
    ]);
  });
  it("빈 목록은 빈 배열", () => {
    expect(yearlyMeans([])).toEqual([]);
  });
});

describe("filterRows — 유형 거르기", () => {
  const rows = [row({ use: "연립다세대" }), row({ use: "아파트" }), row({ use: "단독다가구" }), row({ use: "오피스텔" })];
  it("전체 · 연립·다세대 · 아파트 · 단독·다가구", () => {
    expect(filterRows(rows, "all")).toHaveLength(4);
    expect(filterRows(rows, "multi").map((r) => r.use)).toEqual(["연립다세대"]);
    expect(filterRows(rows, "apt").map((r) => r.use)).toEqual(["아파트"]);
    expect(filterRows(rows, "detached").map((r) => r.use)).toEqual(["단독다가구"]);
  });
});

describe("sortRowsDesc · pageRows — 최신순과 더보기", () => {
  it("계약일 최신순으로 정렬하고 원본은 바꾸지 않는다", () => {
    const rows = [row({ date: "2026-01-01" }), row({ date: "2026-03-01" }), row({ date: "2025-12-01" })];
    expect(sortRowsDesc(rows).map((r) => r.date)).toEqual(["2026-03-01", "2026-01-01", "2025-12-01"]);
    expect(rows[0].date).toBe("2026-01-01");
  });
  it("30건씩 보인다", () => {
    const rows = Array.from({ length: 65 }, (_, i) => row({ lot: `lot${i}` }));
    expect(pageRows(rows, 30)).toHaveLength(30);
    expect(pageRows(rows, 60)).toHaveLength(60);
    expect(pageRows(rows, 90)).toHaveLength(65);
  });
});

describe("표시 문구", () => {
  it("shortDate: 2026-11-16 → 26-11-16", () => {
    expect(shortDate("2026-11-16")).toBe("26-11-16");
  });
  it("pppText: 만 단위, 없으면 —", () => {
    expect(pppText(6466.4)).toBe("6,466만");
    expect(pppText(15911)).toBe("15,911만");
    expect(pppText(null)).toBe("—");
  });
  it("fromLabel: 잘린 자료는 기준 날짜부터, 아니면 첫 해 ~", () => {
    const base: TradeFile = { zone_id: "z", monthly: [], rows: [], lots: [], rows_truncated: false, rows_from: undefined };
    expect(fromLabel({ ...base, rows: [row({ date: "2017-05-02" }), row({ date: "2019-01-01" })] })).toBe("2017~");
    expect(fromLabel({ ...base, rows_truncated: true, rows_from: "2020-01-01" })).toBe("2020-01-01부터");
  });
  it("tradeTitle: 구역 안 건수 · 24개월 건수", () => {
    const file: TradeFile = {
      zone_id: "z", monthly: [], lots: [], rows_truncated: false,
      rows: [row({ date: "2017-05-02" }), row({ date: "2019-01-01" })],
    };
    expect(tradeTitle(file, 295, "24개월")).toBe("구역 안 2건(2017~) · 24개월 295건");
    expect(tradeTitle(file, null, "24개월")).toBe("구역 안 2건(2017~) · 24개월 —");
    expect(tradeTitle(file, 295, "3년")).toBe("구역 안 2건(2017~) · 3년 295건");
  });

  it("PERIODS: 24개월 · 3년 · 5년 · 10년 순서", () => {
    expect(PERIODS.map((p) => [p.key, p.label])).toEqual([
      ["24", "24개월"], ["36", "3년"], ["60", "5년"], ["120", "10년"],
    ]);
  });

  it("periodSummary: 24는 기본 필드, 장기는 periods, 없으면 null", () => {
    const band = { new10: { median: 6000, n: 9 }, mid11_30: null, old31: null, detached: null };
    const s: TradeSummary = {
      count24m: 10,
      landPpp: band,
      latest: null,
      periods: { "36": { count: 30, landPpp: band } },
    };
    expect(periodSummary(s, "24")).toEqual({ count: 10, landPpp: band });
    expect(periodSummary(s, "36")).toEqual({ count: 30, landPpp: band });
    expect(periodSummary(s, "120")).toEqual({ count: null, landPpp: null });
    expect(periodSummary(null, "24")).toEqual({ count: null, landPpp: null });
  });
});

describe("bandCards — 평당가 네 칸", () => {
  const ppp: TradeSummary["landPpp"] = {
    new10: { median: 6466, n: 88 },
    mid11_30: { median: 7584, n: 119 },
    old31: null,
    detached: { median: 2838, n: 83, dongs: ["상도동"] },
  };
  it("값 · 건수 · 참고값 문구", () => {
    const cards = bandCards(ppp);
    expect(cards.map((c) => c.label)).toEqual(["신축 10년 이내", "11~30년", "31년 이상", "단독·다가구"]);
    expect(cards[0]).toEqual({ key: "new10", label: "신축 10년 이내", value: "6,466만", sub: "연립·다세대 · 88건" });
    expect(cards[2].value).toBe("거래 부족");
    expect(cards[2].sub).toBe("거래 5건 미만");
    expect(cards[3].sub).toBe("상도동 참고값 · 83건");
  });
  it("요약이 없으면 전부 거래 부족", () => {
    expect(bandCards(null).every((c) => c.value === "거래 부족")).toBe(true);
  });
});

describe("trendBars — 연평균 막대", () => {
  it("2024년~ 은 진한 색, 2023년까지는 연한 색, 5년 간격 + 마지막 해에 라벨", () => {
    const points = [
      { year: 2006, ppp: 1100, n: 1 },
      { year: 2007, ppp: null, n: 0 },
      { year: 2011, ppp: 2000, n: 1 },
      { year: 2023, ppp: 3000, n: 1 },
      { year: 2024, ppp: 4000, n: 1 },
    ];
    const bars = trendBars(points, 100);
    expect(bars.map((b) => b.year)).toEqual([2006, 2007, 2011, 2023, 2024]);
    expect(bars[0].color).toBe("#9DB6E8");
    expect(bars[4].color).toBe("#1F5BD6");
    expect(bars[0].valueLabel).toBe("1.1천");
    expect(bars[0].yearLabel).toBe("06");
    expect(bars[1].height).toBe(0);
    expect(bars[4].height).toBe(100);
    expect(bars[2].yearLabel).toBe("11");
    expect(bars[3].yearLabel).toBeNull();
    expect(bars[4].yearLabel).toBe("24");
  });
});
