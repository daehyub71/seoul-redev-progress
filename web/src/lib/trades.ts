// 실거래 탭의 계산 · 표시 문구 (F25 · F26). 화면 안에서만 계산하고 원본 파일은 바꾸지 않는다.
import { formatAmount } from "./format";
import type { PeriodKey, TradeFile, TradeRow, TradeSummary } from "./types";

/** 한 번에 보이는 거래 수 (더보기 누르면 +30) */
export const PAGE_SIZE = 30;

/** 유형 거르기 칩 */
export type UseFilter = "all" | "multi" | "apt" | "detached";
export const USE_FILTERS: { key: UseFilter; label: string }[] = [
  { key: "all", label: "전체" },
  { key: "multi", label: "연립·다세대" },
  { key: "apt", label: "아파트" },
  { key: "detached", label: "단독·다가구" },
];

/** 기간 고르기 칩 (기본 24개월). 24 는 요약의 count24m · landPpp, 나머지는 periods. */
export const PERIODS: { key: PeriodKey; label: string }[] = [
  { key: "24", label: "24개월" },
  { key: "36", label: "3년" },
  { key: "60", label: "5년" },
  { key: "120", label: "10년" },
];

/**
 * 고른 기간의 건수 · 연식 밴드. 요약이 없거나 그 기간이 없으면 null.
 * @param summary 구역의 실거래 요약
 * @param key 기간 키
 */
export function periodSummary(
  summary: TradeSummary | null,
  key: PeriodKey,
): { count: number | null; landPpp: TradeSummary["landPpp"] | null } {
  if (!summary) return { count: null, landPpp: null };
  if (key === "24") return { count: summary.count24m, landPpp: summary.landPpp };
  const p = summary.periods?.[key];
  return p ? { count: p.count, landPpp: p.landPpp } : { count: null, landPpp: null };
}

/** 연도별 평당가 한 점 */
export interface YearPoint {
  year: number;
  ppp: number | null; // 만원/3.3㎡ 연평균 (월별 ppp_multi 평균), 값이 없으면 null
  n: number; // 그 해 거래 수 합
}

/**
 * 월별 자료를 연도별 평균으로 바꾼다. 빈 해도 빠짐없이 넣는다(그래프 간격 유지).
 * @param monthly 파이프라인 monthly (ym = YYYY-MM)
 */
export function yearlyMeans(monthly: TradeFile["monthly"]): YearPoint[] {
  if (monthly.length === 0) return [];
  const years = monthly.map((m) => Number(m.ym.slice(0, 4)));
  const first = Math.min(...years);
  const last = Math.max(...years);
  const out: YearPoint[] = [];
  for (let year = first; year <= last; year++) {
    const inYear = monthly.filter((m) => Number(m.ym.slice(0, 4)) === year);
    const values = inYear.map((m) => m.ppp_multi).filter((v): v is number => v !== null && v !== undefined);
    const ppp = values.length > 0 ? Math.round(values.reduce((a, b) => a + b, 0) / values.length) : null;
    out.push({ year, ppp, n: inYear.reduce((a, m) => a + m.n, 0) });
  }
  return out;
}

/**
 * 유형으로 거른다. 단독·다가구는 use 값에 「단독」이 든 것.
 * @param rows 거래 행
 * @param filter 칩 값
 */
export function filterRows(rows: TradeRow[], filter: UseFilter): TradeRow[] {
  switch (filter) {
    case "all":
      return rows;
    case "multi":
      return rows.filter((r) => r.use === "연립다세대");
    case "apt":
      return rows.filter((r) => r.use === "아파트");
    case "detached":
      return rows.filter((r) => r.use.includes("단독"));
  }
}

/**
 * 계약일 최신순 복사본. 원본 배열은 그대로 둔다.
 * @param rows 거래 행
 */
export function sortRowsDesc(rows: TradeRow[]): TradeRow[] {
  return [...rows].sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0));
}

/**
 * 앞에서부터 shown 건만 보인다.
 * @param rows 거래 행 (이미 정렬 · 거른 것)
 * @param shown 보이는 건수
 */
export function pageRows(rows: TradeRow[], shown: number): TradeRow[] {
  return rows.slice(0, shown);
}

/**
 * 만원 단위 평당가 표시. 「6,466만」. 없으면 「—」.
 * @param v 만원/3.3㎡ 또는 null
 */
export function pppText(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return `${Math.round(v).toLocaleString("en-US")}만`;
}

/**
 * 계약일 줄임. 2026-11-16 → 26-11-16.
 * @param date YYYY-MM-DD
 */
export function shortDate(date: string): string {
  return `${date.slice(2, 4)}-${date.slice(5, 7)}-${date.slice(8, 10)}`;
}

/**
 * 거래 자료의 시작 표시. 행을 줄였으면 「2020-01-01부터」, 아니면 첫 거래 연도 「2017~」.
 * @param file 구역별 실거래 파일
 */
export function fromLabel(file: TradeFile): string {
  if (file.rows_truncated && file.rows_from) return `${file.rows_from}부터`;
  const dates = file.rows.map((r) => r.date).sort();
  const base = file.rows_from ?? dates[0];
  return base ? `${base.slice(0, 4)}~` : "";
}

/**
 * 실거래 탭 제목 줄. 「구역 안 1,198건(2017~) · 24개월 295건」.
 * @param file 구역별 실거래 파일
 * @param count 고른 기간의 거래 수 (없으면 null)
 * @param periodLabel 기간 이름(「24개월」 · 「3년」 …)
 */
export function tradeTitle(file: TradeFile, count: number | null, periodLabel: string): string {
  const total = file.rows.length.toLocaleString("en-US");
  const months = count === null ? "—" : `${count.toLocaleString("en-US")}건`;
  return `구역 안 ${total}건(${fromLabel(file)}) · ${periodLabel} ${months}`;
}

/** 연식별 평당가 칸 한 개 */
export interface BandCard {
  key: "new10" | "mid11_30" | "old31" | "detached";
  label: string;
  value: string;
  sub: string;
}

/**
 * 네 칸(신축 10년 이내 · 11~30년 · 31년 이상 · 단독·다가구 참고값).
 * @param landPpp 구역 요약의 landPpp (없으면 null)
 */
export function bandCards(landPpp: TradeSummary["landPpp"] | null): BandCard[] {
  const multi = (key: "new10" | "mid11_30" | "old31", label: string): BandCard => {
    const band = landPpp?.[key] ?? null;
    return band
      ? { key, label, value: pppText(band.median), sub: `연립·다세대 · ${band.n}건` }
      : { key, label, value: "거래 부족", sub: "거래 5건 미만" };
  };
  const detached = landPpp?.detached ?? null;
  return [
    multi("new10", "신축 10년 이내"),
    multi("mid11_30", "11~30년"),
    multi("old31", "31년 이상"),
    detached
      ? {
          key: "detached",
          label: "단독·다가구",
          value: pppText(detached.median),
          sub: `${detached.dongs.join(", ")} 참고값 · ${detached.n}건`,
        }
      : { key: "detached", label: "단독·다가구", value: "거래 부족", sub: "동 참고값 없음" },
  ];
}

/** 추이 막대 한 개 */
export interface TrendBar {
  year: number;
  height: number; // px, 값이 없으면 0
  color: string;
  valueLabel: string | null; // 라벨 해에만 「1.1천」
  yearLabel: string | null; // 5년 간격 + 마지막 해 「06」
}

/**
 * 연도별 막대 배치. 2006~2023 은 국토부(연한 파랑), 2024~ 는 서울시(진한 파랑).
 * @param points yearlyMeans 결과
 * @param maxHeight 가장 높은 막대 높이(px)
 */
export function trendBars(points: YearPoint[], maxHeight: number): TrendBar[] {
  const max = Math.max(0, ...points.map((p) => p.ppp ?? 0));
  const lastIndex = points.length - 1;
  return points.map((p, i) => {
    const labeled = p.year % 5 === 1 || i === lastIndex;
    return {
      year: p.year,
      height: p.ppp === null || max === 0 ? 0 : Math.max(2, Math.round((p.ppp / max) * maxHeight)),
      color: p.year >= 2024 ? "#1F5BD6" : "#9DB6E8",
      valueLabel: labeled && p.ppp !== null ? `${(p.ppp / 1000).toFixed(1)}천` : null,
      yearLabel: labeled ? String(p.year % 100).padStart(2, "0") : null,
    };
  });
}

/**
 * 거래 한 줄의 금액 · 면적 · 층 표시.
 * @param row 거래 행
 */
export function rowCells(row: TradeRow): {
  date: string; lot: string; built: string; area: string; floor: string; amount: string; ppp: string;
} {
  return {
    date: shortDate(row.date),
    lot: row.lot,
    built: row.built === null ? "—" : String(row.built),
    area: `${row.area === null ? "—" : row.area.toFixed(2)}㎡ / ${row.land === null ? "—" : row.land.toFixed(1)}㎡`,
    floor: row.floor === null ? "—" : `${row.floor}층`,
    amount: formatAmount(row.amount),
    ppp: pppText(row.ppp),
  };
}
