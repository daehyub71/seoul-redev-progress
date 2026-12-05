"use client";
// 모바일 노선도 (900px 미만): 노선 원형 버튼 · 세로 노선 띠 · 역마다 구역 카드 최대 3개
import Link from "next/link";
import { useMemo, useState } from "react";

import { GROUP_COLOR, stageGroup } from "@/lib/format";
import { effectiveStage } from "@/lib/timeline";
import { lineRefs, stationsOfLine, type MetroData, type ZoneNear } from "@/lib/metro";

import { ZoneLink } from "./parts";

/** 역마다 처음 보여 줄 구역 카드 수 */
const CARDS_PER_STATION = 3;

interface MobileMetroProps {
  metro: MetroData;
  near: Map<string, ZoneNear[]>;
  radius: number;
  line: string;
  onLine: (ref: string) => void;
}

/**
 * 모바일 노선도. 선택한 노선의 역을 순서대로 세로로 나열한다.
 * @param props 자료 · 역별 구역 · 반경 · 선택 노선 · 노선 바꾸기
 */
export default function MobileMetro({ metro, near, radius, line, onLine }: MobileMetroProps) {
  const [open, setOpen] = useState<Set<string>>(new Set());
  const stations = useMemo(() => stationsOfLine(metro, line), [metro, line]);
  const refs = lineRefs(metro);
  const colour = metro.lines.find((l) => l.ref === line)?.colour ?? "#1B1F27";

  const toggle = (id: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className="flex min-h-screen flex-col bg-[#FAFAF8]">
      <header className="sticky top-0 z-10 flex flex-col gap-2 border-b border-[#E1E4E9] bg-white px-4 py-3">
        <div className="flex items-center justify-between">
          <span className="text-[17px] font-extrabold">노선도</span>
          <Link href="/" className="text-[13px] text-[#1F5BD6]">지도로</Link>
        </div>
        <div className="flex gap-2 overflow-x-auto">
          {refs.map((ref) => {
            const c = metro.lines.find((l) => l.ref === ref)?.colour ?? "#1B1F27";
            const selected = ref === line;
            return (
              <button
                key={ref}
                type="button"
                aria-pressed={selected}
                onClick={() => onLine(ref)}
                className="flex h-9 min-w-9 flex-none items-center justify-center rounded-full px-2 text-[13px] font-bold text-white"
                style={{ background: c, boxShadow: selected ? "0 0 0 2px #fff, 0 0 0 4px #1B1F27" : undefined }}
              >
                {ref}
              </button>
            );
          })}
        </div>
        <p className="m-0 text-[12px] text-[#5A6170]">
          {line}호선 · 역에서 {radius}m 안 구역 · 대지 평당 24개월 중앙값
        </p>
      </header>
      <ol className="m-0 list-none px-4 py-3">
        {stations.map((s, i) => {
          const list = near.get(s.id) ?? [];
          const all = open.has(s.id);
          const shown = all ? list : list.slice(0, CARDS_PER_STATION);
          return (
            <li key={s.id} className="flex gap-3">
              <span className="flex w-4 flex-none flex-col items-center">
                <span className="mt-1 h-3.5 w-3.5 flex-none rounded-full border-[3px] border-[#1B1F27] bg-white" />
                {i < stations.length - 1 ? <span className="w-[5px] flex-1" style={{ background: colour }} /> : null}
              </span>
              <div className="min-w-0 flex-1 pb-5">
                <b className="text-[15px]">
                  {s.name} <span className="text-[12px] font-normal text-[#5A6170]">{list.length}구역</span>
                </b>
                {list.length === 0 ? (
                  <p className="m-0 text-[12px] text-[#5A6170]">{radius}m 안 구역 없음</p>
                ) : (
                  <div className="mt-1.5 flex flex-col gap-1.5">
                    {shown.map(({ zone, distM }) => (
                      <div
                        key={zone.id}
                        className="rounded-lg border border-[#E1E4E9] bg-white px-3"
                        style={{ borderLeft: `4px solid ${GROUP_COLOR[stageGroup(effectiveStage(zone))]}` }}
                      >
                        <ZoneLink zone={zone} distM={distM} />
                      </div>
                    ))}
                    {list.length > CARDS_PER_STATION && !all ? (
                      <button type="button" onClick={() => toggle(s.id)} className="cursor-pointer self-start text-[12px] text-[#1F5BD6]">
                        +{list.length - CARDS_PER_STATION}구역 더 보기
                      </button>
                    ) : null}
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>
      <p className="px-4 pb-6 text-[11px] text-[#5A6170]">노선 © OpenStreetMap 기여자 (ODbL)</p>
    </div>
  );
}
