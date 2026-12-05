"use client";
// 오른쪽 역 패널 (360px): 노선 표식 · 역 이름 · 반경 안 구역 목록(단계 늦은 순)
import Link from "next/link";

import { formatMan, KIND_LABEL, zonePpp } from "@/lib/format";
import { effectiveStage } from "@/lib/timeline";
import type { MetroStation, ZoneNear } from "@/lib/metro";

import { StageBadge } from "./parts";

interface StationPanelProps {
  station: MetroStation | null;
  /** 역이 지나는 노선의 표기와 색 */
  badges: { ref: string; colour: string }[];
  zones: ZoneNear[];
  radius: number;
}

/**
 * 선택한 역의 구역 목록 패널.
 * @param props 역 · 노선 표식 · 반경 안 구역 · 반경(m)
 */
export default function StationPanel({ station, badges, zones, radius }: StationPanelProps) {
  if (!station) {
    return <div className="p-6 text-[14px] text-[#5A6170]">역을 누르면 반경 안 구역 목록이 나온다.</div>;
  }
  return (
    <>
      <div className="flex flex-col gap-1.5 border-b border-[#E6E8EC] px-[18px] py-4">
        <span className="flex gap-1">
          {badges.map((b) => (
            <span
              key={b.ref}
              className={
                b.ref.length <= 2
                  ? "inline-flex h-[18px] w-[18px] items-center justify-center rounded-full text-[11px] font-bold text-white"
                  : "inline-flex items-center rounded-full px-[7px] text-[11px] font-bold text-white"
              }
              style={{ background: b.colour, height: b.ref.length <= 2 ? undefined : 18 }}
            >
              {b.ref}
            </span>
          ))}
        </span>
        <h1 className="m-0 text-[22px] font-extrabold">{station.name}역</h1>
        <span className="text-[13px] text-[#5A6170]">
          반경 {radius}m 안 {zones.length}구역 · 단계 늦은 순
        </span>
      </div>
      <div className="flex-1 overflow-auto px-[18px]">
        {zones.length === 0 ? (
          <p className="py-6 text-[14px] text-[#5A6170]">반경 안에 정비구역이 없다.</p>
        ) : (
          zones.map(({ zone, distM }) => {
            const ppp = zonePpp(zone);
            return (
              <Link
                key={zone.id}
                href={`/?zone=${encodeURIComponent(zone.id)}`}
                className="flex items-center justify-between gap-2 border-b border-[#EEF0F3] py-3 text-[#1B1F27] no-underline"
              >
                <span className="flex min-w-0 flex-col gap-1.5">
                  <span className="flex items-center gap-2 text-[12px] text-[#5A6170]">
                    <StageBadge stage={effectiveStage(zone)} />
                    {KIND_LABEL[zone.kind]} · {Math.round(distM)}m
                  </span>
                  <span className="truncate text-[15px] font-bold">{zone.name}</span>
                </span>
                <span className="whitespace-nowrap text-[14px] font-bold">{ppp === null ? "–" : formatMan(ppp)}</span>
              </Link>
            );
          })
        )}
      </div>
    </>
  );
}
