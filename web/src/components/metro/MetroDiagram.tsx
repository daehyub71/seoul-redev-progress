"use client";
// 노선도 도식: 노선을 45° 로 편 SVG 위에 역 · 꼬리표를 얹는다. 끌어서 이동, 휠 · 버튼으로 확대.
import Link from "next/link";
import { useEffect, useMemo, useRef, useState, type PointerEvent, type WheelEvent } from "react";

import { formatMan, GROUP_COLOR, stageGroup, zonePpp } from "@/lib/format";
import {
  edgePlacements,
  MIN_SCALE,
  octilinearPath,
  truncateName,
  zoomAt,
  type MetroData,
  type MetroStation,
  type View,
  type ZoneNear,
} from "@/lib/metro";

/** 꼬리표는 이 배율 이상에서만 보인다 */
const TAG_MIN_SCALE = 1;
/** 역 하나에 붙이는 꼬리표 수 */
const TAGS_PER_STATION = 3;

interface MetroDiagramProps {
  metro: MetroData;
  /** 역 id → 반경 안 구역 (정렬 완료) */
  near: Map<string, ZoneNear[]>;
  /** 선택한 노선 (null 이면 전체) */
  line: string | null;
  /** 선택한 역 이름 */
  selected: string | null;
  onSelect: (stationName: string) => void;
}

/**
 * 노선도 도식 본체. 격자 px 좌표를 CSS transform 으로 옮기고 키운다.
 * @param props 자료 · 역별 구역 · 선택 노선 · 선택 역
 */
export default function MetroDiagram({ metro, near, line, selected, onSelect }: MetroDiagramProps) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<View>({ scale: 0.5, x: 20, y: 20 });
  const drag = useRef<{ x: number; y: number; vx: number; vy: number } | null>(null);
  const placements = useMemo(() => edgePlacements(metro), [metro]);

  // 처음 열 때 화면에 맞춘다
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const fit = Math.min(1, (el.clientWidth - 40) / metro.width, (el.clientHeight - 40) / metro.height);
    setView({ scale: Math.max(MIN_SCALE, fit), x: 20, y: 20 });
  }, [metro]);

  const zoomBy = (factor: number) => {
    const el = boxRef.current;
    if (!el) return;
    setView((v) => zoomAt(v, factor, el.clientWidth / 2, el.clientHeight / 2));
  };

  const onWheel = (e: WheelEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const factor = e.deltaY < 0 ? 1.1 : 1 / 1.1;
    setView((v) => zoomAt(v, factor, e.clientX - r.left, e.clientY - r.top));
  };

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y };
  };

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    setView((v) => ({ ...v, x: d.vx + e.clientX - d.x, y: d.vy + e.clientY - d.y }));
  };

  const endDrag = () => {
    drag.current = null;
  };

  const showTags = view.scale >= TAG_MIN_SCALE;

  return (
    <div
      ref={boxRef}
      className="relative h-full w-full cursor-grab overflow-hidden bg-[#FAFAF8] select-none active:cursor-grabbing"
      onWheel={onWheel}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerLeave={endDrag}
    >
      <div
        className="absolute left-0 top-0 origin-top-left"
        style={{
          width: metro.width,
          height: metro.height,
          transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})`,
        }}
      >
        <svg width={metro.width} height={metro.height} className="absolute left-0 top-0" aria-hidden="true">
          {placements.map((p, i) => (
            <path
              key={`${p.ref}-${i}`}
              d={octilinearPath(p.from, p.to, p.offset)}
              fill="none"
              stroke={p.colour}
              strokeWidth={8}
              strokeLinejoin="round"
              strokeLinecap="round"
              opacity={!line || p.ref === line ? 1 : 0.15}
            />
          ))}
        </svg>
        {metro.stations.map((s) => (
          <StationNode
            key={s.id}
            station={s}
            zones={near.get(s.id) ?? []}
            above={s.y < metro.height / 2}
            dim={line !== null && !s.lines.includes(line)}
            selected={selected === s.name}
            showTags={showTags}
            onSelect={onSelect}
          />
        ))}
      </div>

      <div className="absolute right-3 top-3 flex flex-col gap-1">
        <button type="button" aria-label="확대" onClick={() => zoomBy(1.25)} className="h-8 w-8 rounded-md border border-[#D5D8DE] bg-white text-[18px]">+</button>
        <button type="button" aria-label="축소" onClick={() => zoomBy(1 / 1.25)} className="h-8 w-8 rounded-md border border-[#D5D8DE] bg-white text-[18px]">−</button>
      </div>

      <div className="absolute bottom-4 left-4 flex flex-wrap gap-3 rounded-lg bg-white px-3 py-2.5 text-[12px] shadow-[0_1px_4px_rgba(0,0,0,.15)]">
        {GROUP_LEGEND.map((g, i) => (
          <span key={g} className="flex items-center gap-1.5">
            <span className="h-3 w-3 rounded-[3px]" style={{ background: GROUP_COLOR[i] }} />
            {g}
          </span>
        ))}
      </div>
      <div className="absolute bottom-4 right-4 text-[11px] text-[#5A6170]">노선 © OpenStreetMap 기여자 (ODbL)</div>
    </div>
  );
}

const GROUP_LEGEND = ["후보·선정·고시", "구역지정·추진위", "조합·심의·사업시행", "관리처분", "착공"];

interface StationNodeProps {
  station: MetroStation;
  zones: ZoneNear[];
  above: boolean;
  dim: boolean;
  selected: boolean;
  showTags: boolean;
  onSelect: (name: string) => void;
}

/** 역 하나: 표식 · 이름 · 구역 수 · (확대 시) 꼬리표 */
function StationNode({ station, zones, above, dim, selected, showTags, onSelect }: StationNodeProps) {
  const interchange = station.lines.length >= 2;
  const shown = zones.slice(0, TAGS_PER_STATION);
  const rest = zones.length - shown.length;
  const size = selected ? 22 : 16;
  const markerClass = interchange
    ? "block h-3 w-[18px] rounded-[6px] border-[3px] border-[#1B1F27] bg-white"
    : "block rounded-full border-[3px] border-[#1B1F27] bg-white";

  return (
    <div className="absolute left-0 top-0" style={{ left: station.x, top: station.y, opacity: dim ? 0.15 : 1 }}>
      <button
        type="button"
        aria-label={`${station.name}역`}
        onClick={() => onSelect(station.name)}
        className="absolute left-0 top-0 cursor-pointer p-0"
        style={{ transform: "translate(-50%, -50%)" }}
      >
        <span
          className={markerClass}
          style={
            interchange
              ? selected
                ? { boxShadow: "0 0 0 6px rgba(31,91,214,.25)", borderWidth: 4 }
                : undefined
              : {
                  width: size,
                  height: size,
                  borderWidth: selected ? 4 : 3,
                  boxShadow: selected ? "0 0 0 6px rgba(31,91,214,.25)" : undefined,
                }
          }
        />
      </button>
      <div
        className={`absolute left-0 top-0 flex items-center ${above ? "flex-col-reverse" : "flex-col"} gap-[3px]`}
        style={{ transform: above ? "translate(-50%, calc(-100% - 12px))" : "translate(-50%, 12px)" }}
      >
        <button
          type="button"
          onClick={() => onSelect(station.name)}
          className="flex cursor-pointer items-center gap-1 whitespace-nowrap p-0"
        >
          <span
            className={selected ? "text-[14px] font-extrabold" : "text-[12px] font-medium"}
            style={{ textShadow: "0 0 3px #fff, 0 0 3px #fff, 0 0 2px #fff" }}
          >
            {station.name}
          </span>
          {zones.length > 0 ? <span className="text-[11px] text-[#5A6170]">· {zones.length}</span> : null}
        </button>
        {showTags
          ? shown.map(({ zone }) => {
              const ppp = zonePpp(zone);
              return (
                <Link
                  key={zone.id}
                  href={`/?zone=${encodeURIComponent(zone.id)}`}
                  className="flex h-[22px] items-center gap-[5px] whitespace-nowrap rounded border border-[#D5D8DE] bg-white pr-[7px] text-[11px] text-[#1B1F27] no-underline"
                >
                  <span className="w-[6px] self-stretch rounded-l-[3px]" style={{ background: GROUP_COLOR[stageGroup(zone.stage)] }} />
                  <b className="font-bold">{truncateName(zone.name, 8)}</b>
                  {ppp === null ? null : <span>{formatMan(ppp)}</span>}
                </Link>
              );
            })
          : null}
        {showTags && rest > 0 ? <span className="text-[11px] text-[#5A6170]">+{rest}구역</span> : null}
      </div>
    </div>
  );
}
