"use client";
// 지도 위 겉 요소 — 확대 · 축소, 바탕 지도 고르기, 범례, 출처. 시안 Main.dc.html 위치 그대로.
import type L from "leaflet";

import { GROUP_COLOR, GROUP_LABEL } from "@/lib/format";

import { type BaseKey, VWORLD_KEY } from "./constants";

interface MapOverlaysProps {
  map: L.Map | null;
  base: BaseKey;
  onBase: (b: BaseKey) => void;
}

/** 공통 단추 모양 */
const BTN = "h-[34px] px-2.5 text-[12px] disabled:cursor-not-allowed disabled:opacity-40";

/** 지도 위 겉 요소 묶음 (지도 칸 안에서 절대 위치) */
export default function MapOverlays({ map, base, onBase }: MapOverlaysProps) {
  return (
    <>
      {/* 확대 · 축소 — 오른쪽 위 */}
      <div className="absolute right-4 top-4 z-[1000] flex flex-col rounded-lg bg-white shadow-[0_1px_4px_rgba(0,0,0,.15)] max-[899px]:top-[140px]">
        <button
          type="button"
          aria-label="확대"
          onClick={() => map?.zoomIn()}
          className="h-10 w-10 text-[20px] leading-none"
        >
          +
        </button>
        <button
          type="button"
          aria-label="축소"
          onClick={() => map?.zoomOut()}
          className="h-10 w-10 border-t border-[#E6E8EC] text-[20px] leading-none"
        >
          −
        </button>
      </div>

      {/* 바탕 지도 고르기 */}
      <div className="absolute right-4 top-[112px] z-[1000] flex flex-col overflow-hidden rounded-lg bg-white text-[12px] shadow-[0_1px_4px_rgba(0,0,0,.15)] max-[899px]:top-[236px]">
        <button
          type="button"
          aria-pressed={base === "gray"}
          onClick={() => onBase("gray")}
          className={`${BTN} ${base === "gray" ? "bg-[#1B1F27] text-white" : ""}`}
        >
          일반
        </button>
        <button
          type="button"
          disabled
          title="브이월드 키 필요"
          className={BTN}
        >
          지적도
        </button>
        <button
          type="button"
          aria-pressed={base === "satellite"}
          disabled={!VWORLD_KEY}
          title={VWORLD_KEY ? undefined : "브이월드 키 필요"}
          onClick={() => onBase("satellite")}
          className={`${BTN} ${base === "satellite" ? "bg-[#1B1F27] text-white" : ""}`}
        >
          위성
        </button>
      </div>

      {/* 범례 — 왼쪽 아래 */}
      <div className="absolute bottom-4 left-4 z-[1000] flex flex-wrap gap-3 rounded-lg bg-white p-2.5 shadow-[0_1px_4px_rgba(0,0,0,.15)] max-[899px]:bottom-[136px] max-[899px]:left-3 max-[899px]:right-3">
        {GROUP_LABEL.map((label, i) => (
          <span key={label} className="flex items-center gap-1.5 text-[12px]">
            <span className="h-3 w-3 rounded-[3px]" style={{ background: GROUP_COLOR[i] }} />
            {label}
          </span>
        ))}
      </div>

      {/* 출처 — 오른쪽 아래 (Leaflet 출처 칸 바로 위) */}
      <span className="absolute bottom-7 right-2 z-[1000] bg-white/80 px-1.5 py-0.5 text-[11px] text-[#5A6170] max-[899px]:bottom-[136px] max-[899px]:right-3">
        지하철 © OpenStreetMap · 경계 서울플랜+
      </span>
    </>
  );
}
