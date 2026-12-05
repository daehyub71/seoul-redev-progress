"use client";
// 구역 상세 · 진행현황 탭 (F15 · F16) — 단계 타임라인(확인됨 표식), 소식 · 영상(판정 표식), 주변.
import { GROUP_COLOR, STAGE_LABEL, stageGroup } from "@/lib/format";
import { timelineSteps } from "@/lib/timeline";
import type { Item, Zone } from "@/lib/types";

import VerdictBadge from "./VerdictBadge";

interface ProgressTabProps {
  zone: Zone;
  officialAsOf: string;
  items: Item[];
}

/** 소식 · 영상 목록 한 칸 — 날짜 · 매체 · 영상 표시 · 제목 링크. */
function ItemRow({ item }: { item: Item }) {
  return (
    <li className="flex flex-col gap-1.5 border-b border-[#EEF0F3] pb-3 last:border-b-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-[#5A6170]">
        <VerdictBadge verdict={item.verdict} />
        {item.type === "video" ? (
          <span className="rounded border border-[#C3C8D1] px-1.5 py-px text-[11px] text-[#3A3F4A]">영상</span>
        ) : null}
        <span>
          {item.published ?? "날짜 없음"} · {item.publisher}
        </span>
      </div>
      <a href={item.url} target="_blank" rel="noopener noreferrer" className="text-sm font-medium leading-snug text-[#1F5BD6] hover:underline">
        {item.title}
      </a>
      {item.primaryUrl ? (
        <a href={item.primaryUrl} target="_blank" rel="noopener noreferrer" className="text-xs text-[#5A6170] underline">
          1차 출처
        </a>
      ) : null}
    </li>
  );
}

/**
 * 진행현황 탭.
 * @param props 구역 · 공식 자료 기준일 · 이 구역의 소식 · 영상
 */
export default function ProgressTab({ zone, officialAsOf, items }: ProgressTabProps) {
  const steps = timelineSteps(zone);
  const unplacedUpdate = zone.update && !steps.some((s) => s.confirmed) ? zone.update : null;
  // 소규모 정비: 경계 자료의 단계명만 있고 날짜와 소식 · 영상은 없다 (F32)
  const isSmall = zone.kind === "small";

  return (
    <div className="flex flex-col gap-[18px]">
      <div className="flex flex-col gap-3">
        <ol className="m-0 list-none p-0">
          {steps.map((step, i) => {
            const last = i === steps.length - 1;
            const color = step.stage ? GROUP_COLOR[stageGroup(step.stage)] : GROUP_COLOR[4];
            const lineColor = step.done && !last ? color : "#D5D8DE";
            return (
              <li key={step.key} className="relative flex items-start gap-3.5 pb-5 last:pb-0">
                {!last ? (
                  <span className="absolute top-5 bottom-[-14px] left-[6px] w-0.5" style={{ background: lineColor }} aria-hidden="true" />
                ) : null}
                <span
                  aria-hidden="true"
                  className={step.current ? "mt-0.5 h-[18px] w-[18px] shrink-0 rounded-full ml-[-2px] shadow-[0_0_0_4px_#DCE6FA]" : "mt-0.5 h-3.5 w-3.5 shrink-0 rounded-full"}
                  style={
                    step.done
                      ? { background: color, border: `2px solid ${color}` }
                      : { background: "#fff", border: "2px solid #C3C8D1" }
                  }
                />
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span className={step.current ? "text-[15px] font-extrabold text-[#1B1F27]" : step.done ? "text-[15px] font-medium text-[#1B1F27]" : "text-[15px] font-medium text-[#8A919E]"}>
                    {step.label}
                    {step.current ? " · 현재 단계" : ""}
                  </span>
                  <span className="flex flex-wrap items-center gap-x-2 text-[13px] text-[#5A6170]">
                    <span>{step.date ?? "—"}</span>
                    {step.confirmed && step.confirmedDate ? (
                      <>
                        <span className="rounded px-1.5 py-0.5 text-[11px] font-medium" style={{ color: "#1F5BD6", background: "#EAF1FF" }}>
                          확인됨 {step.confirmedDate}
                        </span>
                        {step.sourceUrl ? (
                          <a href={step.sourceUrl} target="_blank" rel="noopener noreferrer" className="text-xs text-[#1F5BD6] underline">
                            출처
                          </a>
                        ) : null}
                      </>
                    ) : null}
                  </span>
                </span>
              </li>
            );
          })}
        </ol>
        {unplacedUpdate ? (
          <p className="m-0 text-[13px] text-[#3A3F4A]">
            확인된 변경: {STAGE_LABEL[unplacedUpdate.stage]} · {unplacedUpdate.date}{" "}
            <a href={unplacedUpdate.sourceUrl} target="_blank" rel="noopener noreferrer" className="text-[#1F5BD6] underline">
              출처
            </a>
          </p>
        ) : null}
        <div className="rounded-lg bg-[#F4F5F7] px-3.5 py-3 text-[13px] leading-relaxed text-[#3A3F4A]">
          {isSmall ? (
            "경계 자료의 단계명 · 날짜 없음 (서울플랜+ 경계 2026-09 판)"
          ) : (
            <>
              날짜는 서울시 정비사업 추진현황({officialAsOf} 기준). 그 뒤 서울시 · 구청 고시로 확인된 변경은{" "}
              <b className="text-[#1F5BD6]">확인됨</b> 표시와 출처 링크로 따로 붙는다.
            </>
          )}
        </div>
      </div>

{isSmall ? null : (
      <div>
        <h2 className="m-0 mb-2 text-base font-bold text-[#1B1F27]">소식 · 영상</h2>
        {items.length === 0 ? (
          <div className="rounded-lg border border-dashed border-[#C3C8D1] p-3.5 text-[13px] text-[#5A6170]">
            이 구역에 확인된 소식이 아직 없다. 주간 수집(금요일) 뒤 확인됨 · 확인 중 · 공식 자료와 다름 표식과 함께 실린다.
          </div>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-3 p-0">
            {items.map((item) => (
              <ItemRow key={item.id} item={item} />
            ))}
          </ul>
        )}
        <p className="m-0 mt-2 text-xs leading-relaxed text-[#5A6170]">
          확인됨 = 1차 출처(서울시 · 구청 고시, 보도자료)와 대조됨. 확인 중 = 1차 출처를 아직 못 찾음. 공식 자료와 다름 = 공식 자료와 내용이 달라 단계는 바꾸지 않음.
        </p>
      </div>
        )}

            <div>
        <h2 className="m-0 mb-2 text-base font-bold text-[#1B1F27]">주변</h2>
        <div className="flex flex-col gap-1.5 text-[13px] text-[#3A3F4A]">
          {zone.nearSubway ? (
            <span>
              지하철 {zone.nearSubway.name} {/^\d+$/.test(zone.nearSubway.line) ? `${zone.nearSubway.line}호선` : zone.nearSubway.line}{" "}
              {zone.nearSubway.distM.toLocaleString("en-US")}m
            </span>
          ) : (
            <span>지하철 — 가까운 역 없음</span>
          )}
          {zone.nearRail ? (
            <span>
              새 철도 역 {zone.nearRail.name} ({zone.nearRail.line}) {zone.nearRail.distM.toLocaleString("en-US")}m
            </span>
          ) : null}
          {zone.nearRailLine ? (
            <span>
              새 철도 노선 {zone.nearRailLine.name} {zone.nearRailLine.distM.toLocaleString("en-US")}m
            </span>
          ) : null}
          <span>
            공매 물건 구역 안 {zone.onbidInside} · 500m 안 {zone.onbid500m}
          </span>
        </div>
      </div>
    </div>
  );
}
