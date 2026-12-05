// 노선도 · 소식 화면이 함께 쓰는 작은 조각 — 단계 배지 · 구역 줄.
import Link from "next/link";

import { formatMan, GROUP_COLOR, STAGE_LABEL, stageGroup, zonePpp } from "@/lib/format";
import { effectiveStage } from "@/lib/timeline";
import type { Stage, Zone } from "@/lib/types";

/** 단계 배지: 색은 단계 묶음(DESIGN §3), 글자는 단계 이름 */
export function StageBadge({ stage }: { stage: Stage }) {
  return (
    <span
      className="rounded px-[5px] py-px text-[11px] font-bold text-white"
      style={{ background: GROUP_COLOR[stageGroup(stage)] }}
    >
      {STAGE_LABEL[stage]}
    </span>
  );
}

/** 구역 한 줄: 이름 · 단계 · 거리 · 대지 평당가. 누르면 구역 상세(/?zone=)로 간다. */
export function ZoneLink({ zone, distM }: { zone: Zone; distM?: number }) {
  const ppp = zonePpp(zone);
  const stage = effectiveStage(zone);
  const sub = distM === undefined ? STAGE_LABEL[stage] : `${STAGE_LABEL[stage]} · ${Math.round(distM)}m`;
  return (
    <Link
      href={`/?zone=${encodeURIComponent(zone.id)}`}
      className="flex justify-between gap-2 border-b border-[#EEF0F3] py-3 text-[#1B1F27] no-underline"
    >
      <span className="flex min-w-0 flex-col gap-[3px]">
        <span className="truncate text-[15px] font-bold">{zone.name}</span>
        <span className="text-[12px] text-[#5A6170]">{sub}</span>
      </span>
      <span className="self-center whitespace-nowrap text-[14px] font-bold">
        {ppp === null ? "–" : formatMan(ppp)}
      </span>
    </Link>
  );
}
