"use client";
// 화면 안 구역 목록 — 머리(개수 · 정렬) + 카드. 150개씩 「더 보기」로 나눠 그린다.
import { useState } from "react";

import { GROUP_COLOR, KIND_LABEL, STAGE_LABEL, formatMan, stageGroup, zonePpp } from "@/lib/format";
import { effectiveStage } from "@/lib/timeline";
import type { SortKey } from "@/lib/filter";
import type { Zone } from "@/lib/types";

/** 한 번에 그리는 카드 수 */
const PAGE = 150;

const SORT_LABEL: Record<SortKey, string> = {
  trades: "거래 많은 순",
  stage: "단계 늦은 순",
  ppp: "평당가 높은 순",
};

interface ZoneListProps {
  /** 화면 안 · 걸러진 구역 (정렬 전) */
  zones: Zone[];
  sort: SortKey;
  selectedId: string | null;
  onSort: (s: SortKey) => void;
  onPick: (z: Zone) => void;
}

/** 목록 머리와 카드 목록 */
export default function ZoneList({ zones, sort, selectedId, onSort, onPick }: ZoneListProps) {
  const [limit, setLimit] = useState(PAGE);
  const shown = zones.slice(0, limit);
  return (
    <>
      <div className="flex items-center justify-between border-b border-[#E6E8EC] px-4 py-3 text-[14px]">
        <span>
          <b>화면 안 {zones.length.toLocaleString("en-US")}구역</b>
        </span>
        <select
          aria-label="정렬"
          value={sort}
          onChange={(e) => onSort(e.target.value as SortKey)}
          className="bg-transparent text-[13px] text-[#3A3F4A]"
        >
          {(Object.keys(SORT_LABEL) as SortKey[]).map((k) => (
            <option key={k} value={k}>
              {SORT_LABEL[k]}
            </option>
          ))}
        </select>
      </div>
      <ul className="flex-1 overflow-auto">
        {shown.map((z) => (
          <li key={z.id}>
            <ZoneCard zone={z} selected={z.id === selectedId} onPick={onPick} />
          </li>
        ))}
        {zones.length > limit ? (
          <li className="p-4">
            <button
              type="button"
              onClick={() => setLimit((n) => n + PAGE)}
              className="h-10 w-full rounded-lg border border-[#D5D8DE] bg-white text-[13px] text-[#3A3F4A]"
            >
              더 보기 ({(zones.length - limit).toLocaleString("en-US")}구역 남음)
            </button>
          </li>
        ) : null}
      </ul>
    </>
  );
}

/** 구역 카드 — 시안 Main.dc.html 의 줄 모양 */
function ZoneCard({ zone: z, selected, onPick }: { zone: Zone; selected: boolean; onPick: (z: Zone) => void }) {
  const ppp = zonePpp(z);
  const count = z.trades?.count24m ?? 0;
  return (
    <button
      type="button"
      onClick={() => onPick(z)}
      aria-current={selected ? "true" : undefined}
      className={`flex w-full flex-col gap-1.5 border-b border-[#E6E8EC] bg-white px-4 py-3.5 text-left ${
        selected ? "outline outline-2 -outline-offset-2 outline-[#1F5BD6]" : ""
      }`}
    >
      <span className="flex items-center gap-1.5">
        <span
          className="rounded px-1.5 py-0.5 text-[11px] font-medium text-white"
          style={{ background: GROUP_COLOR[stageGroup(effectiveStage(z))] }}
        >
          {STAGE_LABEL[effectiveStage(z)]}
        </span>
        <span className="text-[12px] text-[#5A6170]">
          {KIND_LABEL[z.kind]} · {z.sgg}
        </span>
      </span>
      <span className="text-[16px] font-bold">{z.name}</span>
      <span className="flex flex-wrap gap-3 text-[13px] text-[#3A3F4A]">
        <span>{z.households !== null ? `${z.households.toLocaleString("en-US")}세대 계획` : "세대수 미정"}</span>
        <span>
          대지 평당 <b>{ppp === null ? "—" : formatMan(ppp)}</b>
        </span>
        <span>24개월 {count.toLocaleString("en-US")}건</span>
      </span>
    </button>
  );
}
