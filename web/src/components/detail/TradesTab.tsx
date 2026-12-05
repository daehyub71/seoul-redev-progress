"use client";
// 구역 상세 · 실거래 탭 (F25 · F26) — 연식별 평당가 네 칸 · 연도별 추이 · 거래 목록(거르기 · 더보기).
import { useEffect, useMemo, useState } from "react";

import { formatAmount } from "@/lib/format";
import { loadTrades } from "@/lib/useSite";
import {
  bandCards,
  filterRows,
  PAGE_SIZE,
  PERIODS,
  pageRows,
  periodSummary,
  rowCells,
  sortRowsDesc,
  trendBars,
  tradeTitle,
  USE_FILTERS,
  type UseFilter,
  yearlyMeans,
} from "@/lib/trades";
import type { PeriodKey, TradeFile, Zone } from "@/lib/types";

const CHART_HEIGHT_PX = 120;

interface TradesTabProps {
  zone: Zone;
  tradesAsOf: string;
}

/**
 * 실거래 탭. 구역별 파일은 탭을 열 때 한 번 받는다.
 * @param props 구역 · 실거래 기준일
 */
export default function TradesTab({ zone, tradesAsOf }: TradesTabProps) {
  // 받은 결과는 구역 id 와 함께 둔다 — 구역이 바뀌면 이전 결과는 무시한다.
  const [loaded, setLoaded] = useState<{ zoneId: string; file: TradeFile | null } | null>(null);
  const [filter, setFilter] = useState<UseFilter>("all");
  const [period, setPeriod] = useState<PeriodKey>("24");
  const [shown, setShown] = useState(PAGE_SIZE);

  useEffect(() => {
    if (!zone.hasBoundary) return;
    let alive = true;
    loadTrades(zone.id).then(
      (f) => alive && setLoaded({ zoneId: zone.id, file: f }),
      () => alive && setLoaded({ zoneId: zone.id, file: null }),
    );
    return () => {
      alive = false;
    };
  }, [zone.id, zone.hasBoundary]);

  // undefined = 받는 중, null = 자료 없음, 있으면 파일
  const file: TradeFile | null | undefined = loaded?.zoneId === zone.id ? loaded.file : undefined;

  const picked = periodSummary(zone.trades ?? null, period);
  const periodLabel = PERIODS.find((p) => p.key === period)?.label ?? "24개월";
  const cards = bandCards(picked.landPpp);
  const yearly = useMemo(() => (file ? yearlyMeans(file.monthly) : []), [file]);
  const bars = useMemo(() => trendBars(yearly, CHART_HEIGHT_PX), [yearly]);
  const listRows = useMemo(() => (file ? sortRowsDesc(filterRows(file.rows, filter)) : []), [file, filter]);
  const visible = pageRows(listRows, shown);

  if (!zone.hasBoundary) {
    return <p className="m-0 text-sm text-[#5A6170]">경계 없음 — 실거래 미표시</p>;
  }

  const pickFilter = (key: UseFilter) => {
    setFilter(key);
    setShown(PAGE_SIZE);
  };

  return (
    <div className="flex flex-col gap-[18px]">
      <div>
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
          <h2 className="m-0 text-base font-bold text-[#1B1F27]">대지 평당가 · 최근 {periodLabel} 중앙값</h2>
          {file ? (
            <span className="text-xs text-[#5A6170]">{tradeTitle(file, picked.count, periodLabel)}</span>
          ) : null}
        </div>
        <div className="mt-2 flex flex-wrap gap-1.5" role="group" aria-label="기간">
          {PERIODS.map((p) => (
            <button
              key={p.key}
              type="button"
              aria-pressed={period === p.key}
              onClick={() => setPeriod(p.key)}
              className={
                period === p.key
                  ? "h-[30px] rounded-full border border-[#1F5BD6] bg-[#EAF1FF] px-2.5 text-xs font-bold text-[#1F5BD6]"
                  : "h-[30px] rounded-full border border-[#D5D8DE] bg-white px-2.5 text-xs text-[#3A3F4A]"
              }
            >
              {p.label}
            </button>
          ))}
        </div>
        <div className="mt-2.5 grid grid-cols-2 gap-2">
          {cards.map((c) => (
            <div key={c.key} className="rounded-lg border border-[#E1E4E9] bg-white p-3">
              <div className="text-xs text-[#5A6170]">{c.label}</div>
              <div className={c.value === "거래 부족" ? "mt-1 text-base font-bold text-[#8A919E]" : "mt-1 text-lg font-extrabold"}>
                {c.value}
              </div>
              <div className="mt-0.5 text-[11px] text-[#5A6170]">{c.sub}</div>
            </div>
          ))}
        </div>
        <p className="m-0 mt-2 text-xs leading-relaxed text-[#5A6170]">
          연식 = 계약 연도 − 건축 연도. 단독·다가구는 지번이 가려져 같은 동 전체로 계산한 참고값.
        </p>
        <p className="m-0 mt-1 text-xs leading-relaxed text-[#5A6170]">
          출처: 서울시 실거래가(2024년~) · 국토교통부 실거래가(2006~2023년). 받은 날 {tradesAsOf}. 신고 뒤 30일 안 거래는 아직 덜 들어왔을 수 있다.
          실거래 신고 자료 — 투자 판단의 근거로 쓰지 말 것.
        </p>
      </div>

      {file === undefined ? <p className="m-0 text-[13px] text-[#5A6170]">실거래 자료를 불러오는 중</p> : null}
      {file === null ? (
        <p className="m-0 rounded-lg border border-dashed border-[#C3C8D1] p-4 text-[13px] text-[#5A6170]">실거래 자료 없음</p>
      ) : null}

      {file ? (
        <>
          <div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3">
              <h2 className="m-0 text-base font-bold text-[#1B1F27]">연립·다세대 대지 평당가 추이</h2>
              <span className="text-xs text-[#5A6170]">연평균 · 만원/3.3㎡ · {yearly[0]?.year ?? ""}~{yearly[yearly.length - 1]?.year ?? ""}</span>
            </div>
            <div
              role="img"
              aria-label="연도별 연립다세대 대지 평당가 막대 그래프"
              className="mt-2.5 flex items-end gap-[3px] border-b border-[#D5D8DE] pb-0.5"
              style={{ height: CHART_HEIGHT_PX + 40 }}
            >
              {bars.map((b) => (
                <div key={b.year} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1">
                  <span className="h-3.5 text-[10px] text-[#3A3F4A]">{b.valueLabel ?? ""}</span>
                  <span className="w-full rounded-t-sm" style={{ height: b.height, background: b.color }} />
                  <span className="h-3.5 text-[10px] text-[#5A6170]">{b.yearLabel ?? ""}</span>
                </div>
              ))}
            </div>
            <div className="mt-1.5 flex gap-3 text-[11px] text-[#5A6170]">
              <span>■ 2006~2023 국토부</span>
              <span className="text-[#1F5BD6]">■ 2024~ 서울시</span>
            </div>
          </div>

          <div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="m-0 text-base font-bold text-[#1B1F27]">거래 목록</h2>
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="유형 거르기">
                {USE_FILTERS.map((f) => (
                  <button
                    key={f.key}
                    type="button"
                    aria-pressed={filter === f.key}
                    onClick={() => pickFilter(f.key)}
                    className={
                      filter === f.key
                        ? "h-[30px] rounded-full border border-[#1F5BD6] bg-[#EAF1FF] px-2.5 text-xs font-bold text-[#1F5BD6]"
                        : "h-[30px] rounded-full border border-[#D5D8DE] bg-white px-2.5 text-xs text-[#3A3F4A]"
                    }
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            </div>

            {visible.length === 0 ? (
              <p className="m-0 mt-3 text-[13px] text-[#5A6170]">이 유형의 거래가 없다.</p>
            ) : (
              <div className="mt-2 overflow-x-auto">
                <table className="w-full border-collapse whitespace-nowrap text-xs">
                  <thead>
                    <tr className="border-b border-[#D5D8DE] text-[#5A6170]">
                      <th scope="col" className="p-1.5 text-left font-medium">계약</th>
                      <th scope="col" className="p-1.5 text-left font-medium">지번</th>
                      <th scope="col" className="p-1.5 text-left font-medium">건축</th>
                      <th scope="col" className="p-1.5 text-right font-medium">전용 / 대지</th>
                      <th scope="col" className="p-1.5 text-right font-medium">층</th>
                      <th scope="col" className="p-1.5 text-right font-medium">금액</th>
                      <th scope="col" className="p-1.5 text-right font-medium">대지 평당</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visible.map((r, i) => {
                      const c = rowCells(r);
                      return (
                        <tr
                          key={`${r.date}-${r.lot}-${i}`}
                          className={r.cancelled ? "border-b border-[#EEF0F3] text-[#8A919E] line-through" : "border-b border-[#EEF0F3]"}
                        >
                          <td className="p-2 pl-1.5">{c.date}</td>
                          <td className="p-2">{c.lot}</td>
                          <td className="p-2">{c.built}</td>
                          <td className="p-2 text-right">{c.area}</td>
                          <td className="p-2 text-right">{c.floor}</td>
                          <td className="p-2 text-right font-bold">{formatAmount(r.amount)}</td>
                          <td className="p-2 pr-1.5 text-right">{c.ppp}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}

            {listRows.length > visible.length ? (
              <button
                type="button"
                onClick={() => setShown((s) => s + PAGE_SIZE)}
                className="mt-2 h-10 w-full rounded-lg border border-[#D5D8DE] bg-white text-[13px] font-bold text-[#1F5BD6]"
              >
                더 보기 ({visible.length} / {listRows.length}건)
              </button>
            ) : null}
            <p className="m-0 mt-2 text-xs text-[#5A6170]">줄 그은 거래는 해제 신고. 건물명 · 동 · 호는 싣지 않는다.</p>
          </div>
        </>
      ) : null}
    </div>
  );
}
