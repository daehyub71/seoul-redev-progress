"use client";
// 구역 상세 패널 — 지도판 왼쪽 패널 · 모바일 아래 시트 · 노선도판에서 같이 쓴다. (계약: 주 세션 고정, 본문은 detail 담당 에이전트)
import { useRouter } from "next/navigation";
import { useState } from "react";

import { drawnNote, GROUP_COLOR, liveNote, KIND_LABEL, newZoneBasisTag, SMALL_TYPE_LABEL, STAGE_LABEL, stageGroup } from "@/lib/format";
import { addId, compareHref, readStoredIds, writeStoredIds } from "@/lib/compare";
import { effectiveStage } from "@/lib/timeline";
import type { Item, Zone } from "@/lib/types";

import ProgressTab from "./ProgressTab";
import TradesTab from "./TradesTab";

export interface ZoneDetailProps {
  zone: Zone;
  items: Item[]; // 이 구역의 소식 · 영상만 걸러서 넘긴다
  officialAsOf: string;
  tradesAsOf: string;
  onClose: () => void;
  /** 처음 열 탭 */
  initialTab?: "trades" | "progress";
}

type Tab = "trades" | "progress";

/** 세대수 표시. 값이 없으면 줄에서 뺀다. */
function num(n: number): string {
  return n.toLocaleString("en-US");
}

/**
 * 구역 상세: 머리 · 탭 2개(실거래 · 진행현황). 폭은 부모를 따른다(380px 패널 · 모바일 시트).
 * @param props 구역 · 소식 · 기준일 · 닫기 · 처음 탭
 */
export default function ZoneDetail({ zone, items, officialAsOf, tradesAsOf, onClose, initialTab = "trades" }: ZoneDetailProps) {
  const [tab, setTab] = useState<Tab>(initialTab);
  const router = useRouter();
  const stage = effectiveStage(zone);
  const group = stageGroup(stage);

  const place = [zone.lot, zone.road, zone.nearSubway ? `${zone.nearSubway.name}역 ${num(zone.nearSubway.distM)}m` : null]
    .filter((x): x is string => Boolean(x))
    .join(" · ");

  const saleRental = [
    zone.householdsSale !== null ? `분양 ${num(zone.householdsSale)}` : null,
    zone.householdsRental !== null ? `임대 ${num(zone.householdsRental)}` : null,
  ].filter((x): x is string => Boolean(x));

  /** 「비교에 담기」: 저장소에 넣고 비교 화면으로 간다. */
  function addToCompare() {
    const next = addId(readStoredIds(), zone.id);
    writeStoredIds(next);
    router.push(compareHref(next));
  }

  // 소규모 정비는 세부 유형 이름으로 적고, 비교 담기 단추는 없다 (F32)
  const isSmall = zone.kind === "small";
  const kindText = zone.smallType ? SMALL_TYPE_LABEL[zone.smallType] : KIND_LABEL[zone.kind];

  const tabClass = (key: Tab) =>
    tab === key
      ? "flex-1 h-11 border-0 border-b-2 border-[#1F5BD6] bg-white text-[15px] font-bold text-[#1F5BD6] cursor-pointer"
      : "flex-1 h-11 border-0 border-b-2 border-[#E1E4E9] bg-white text-[15px] text-[#5A6170] cursor-pointer";

  return (
    <section aria-label={`${zone.name} 상세`} className="flex w-full min-w-0 shrink-0 flex-col overflow-hidden rounded-xl bg-white">
      <div className="flex flex-col gap-2 px-5 pt-5 pb-3">
        <div className="flex items-center justify-between gap-2">
          <span className="flex min-w-0 flex-wrap items-center gap-1.5">
            <span className="rounded px-2 py-[3px] text-xs font-medium text-white" style={{ background: GROUP_COLOR[group] }}>
              {STAGE_LABEL[stage]}
            </span>
            <span className="text-xs text-[#5A6170]">
              {[kindText, zone.bizType, zone.sgg].filter(Boolean).join(" · ")}
            </span>
          </span>
          <button
            type="button"
            aria-label="닫기"
            onClick={onClose}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-[#3A3F4A] hover:bg-[#F4F5F7]"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
              <path d="M3 3l10 10M13 3L3 13" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <h1 className="m-0 text-2xl font-extrabold leading-tight text-[#1B1F27]">{zone.name}</h1>
        {place ? <div className="text-[13px] text-[#3A3F4A]">{place}</div> : null}

        <div className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-[#3A3F4A]">
          {zone.households !== null ? (
            <span>
              계획 <b className="text-[#1B1F27]">{num(zone.households)}세대</b>
            </span>
          ) : null}
          {saleRental.length > 0 ? <span>{saleRental.join(" · ")}</span> : null}
          {zone.existingHouseholds !== null ? <span>기존 {num(zone.existingHouseholds)}세대</span> : null}
        </div>

        <div className="mt-1 flex flex-wrap items-center gap-2">
          {isSmall ? null : (
            <button
              type="button"
              onClick={addToCompare}
              className="h-9 rounded-lg border border-[#1F5BD6] px-3.5 text-[13px] font-bold text-[#1F5BD6] hover:bg-[#EAF1FF]"
            >
              + 비교에 담기
            </button>
          )}
          <span className="text-xs text-[#5A6170]">
            공식 자료 {officialAsOf} · 실거래 {tradesAsOf}까지
          </span>
        </div>

        {zone.newZone ? (
          <p className="m-0 rounded-lg bg-[#FFF3D6] px-3 py-2 text-[13px] leading-relaxed text-[#8A5A00]">
            {/* 신통 후보지는 지정 고시가 아니라 선정위원회 결과 — 근거(보도자료 · 정보몽땅 목록)를 따로 표시 (SPEC v0.6 D30) */}
            {newZoneBasisTag(zone) ? (
              <b className="mb-1 block">{newZoneBasisTag(zone)?.long}</b>
            ) : null}
            공식 자료 뒤 새로 {zone.kind === "sintong"
              ? zone.liveBoundary
                ? "선정 · 반기 경계 자료 반영 전(경계는 서울플랜+ 공식 경계)"
                : zone.drawn
                ? "선정 · 경계 자료 반영 전(경계는 위치도 보고 그린 근사)"
                : "선정 · 경계 자료 반영 전(위치는 대표 지번 점)"
              : "지정"} — {zone.newZone.notice}{" "}
            <a href={zone.newZone.sourceUrl} target="_blank" rel="noopener noreferrer" className="font-bold underline">
              출처
            </a>
          </p>
        ) : null}

        {zone.liveBoundary ? (
          <p className="m-0 mt-2 text-xs leading-relaxed text-[#5A6170]">
            {liveNote(zone)}{" "}
            <a href={zone.liveBoundary.sourceUrl} target="_blank" rel="noopener noreferrer" className="font-bold underline">
              경계 출처
            </a>
          </p>
        ) : null}

        {zone.drawn ? (
          <p className="m-0 mt-2 text-xs leading-relaxed text-[#5A6170]">
            {drawnNote(zone)}{" "}
            <a href={zone.drawn.sourceUrl} target="_blank" rel="noopener noreferrer" className="font-bold underline">
              경계 출처
            </a>
          </p>
        ) : null}
      </div>

      <div role="tablist" aria-label="구역 상세 탭" className="flex">
        <button
          type="button"
          role="tab"
          id="zone-tab-trades"
          aria-selected={tab === "trades"}
          aria-controls="zone-panel"
          className={tabClass("trades")}
          onClick={() => setTab("trades")}
        >
          실거래
        </button>
        <button
          type="button"
          role="tab"
          id="zone-tab-progress"
          aria-selected={tab === "progress"}
          aria-controls="zone-panel"
          className={tabClass("progress")}
          onClick={() => setTab("progress")}
        >
          진행현황
        </button>
      </div>

      <div role="tabpanel" id="zone-panel" aria-labelledby={tab === "trades" ? "zone-tab-trades" : "zone-tab-progress"} className="px-5 py-[18px]">
        {tab === "trades" ? (
          <TradesTab zone={zone} tradesAsOf={tradesAsOf} />
        ) : (
          <ProgressTab zone={zone} officialAsOf={officialAsOf} items={items} />
        )}
      </div>
    </section>
  );
}
