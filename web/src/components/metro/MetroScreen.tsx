"use client";
// 노선도판 화면 상태: 자료 받기 · URL 매개변수(station · r · line) · 데스크톱 · 모바일 배치.
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState, type ReactNode } from "react";

import TopBar from "@/components/TopBar";
import { lineRefs, loadMetro, zonesNearStation, type MetroData, type ZoneNear } from "@/lib/metro";
import { useSite } from "@/lib/useSite";

import MetroDiagram from "./MetroDiagram";
import MobileMetro from "./MobileMetro";
import StationPanel from "./StationPanel";

const DEFAULT_RADIUS = 900;
/** 모바일의 기본 노선 */
const MOBILE_DEFAULT_LINE = "2";

/**
 * 노선도판. 데스크톱(900px 이상)은 도식 + 역 패널, 모바일은 세로 노선 띠.
 * URL: ?station=역이름&r=500|900&line=노선표기
 */
export default function MetroScreen() {
  const { data: site, error: siteError } = useSite();
  const [metro, setMetro] = useState<MetroData | null>(null);
  const [metroError, setMetroError] = useState<string | null>(null);
  const params = useSearchParams();
  const router = useRouter();

  useEffect(() => {
    let alive = true;
    loadMetro().then(
      (m) => alive && setMetro(m),
      (e: unknown) => alive && setMetroError(String(e)),
    );
    return () => {
      alive = false;
    };
  }, []);

  const radius = params.get("r") === "500" ? 500 : DEFAULT_RADIUS;
  const line = params.get("line") || null;
  const stationName = params.get("station");

  const near = useMemo(() => {
    const out = new Map<string, ZoneNear[]>();
    if (!metro || !site) return out;
    for (const s of metro.stations) out.set(s.id, zonesNearStation(s, site.zones, radius));
    return out;
  }, [metro, site, radius]);

  const refs = useMemo(() => (metro ? lineRefs(metro) : []), [metro]);

  const update = (changes: Record<string, string>) => {
    const sp = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(changes)) sp.set(k, v);
    router.replace(`/metro/?${sp.toString()}`, { scroll: false });
  };

  if (metroError || siteError) {
    return (
      <>
        <TopBar active="metro" />
        <main className="p-6 text-[14px]">자료를 불러오지 못했다: {metroError ?? siteError}</main>
      </>
    );
  }
  if (!metro || !site) {
    return (
      <>
        <TopBar active="metro" />
        <main className="p-6 text-[14px] text-[#5A6170]">불러오는 중…</main>
      </>
    );
  }

  const selected = metro.stations.find((s) => s.name === stationName) ?? null;
  const selectedNear: ZoneNear[] = selected ? (near.get(selected.id) ?? []) : [];
  const badges = selected
    ? selected.lines.map((ref) => ({ ref, colour: metro.lines.find((l) => l.ref === ref)?.colour ?? "#1B1F27" }))
    : [];

  return (
    <>
      <div className="hidden h-screen flex-col min-[900px]:flex">
        <TopBar active="metro" right={`역에서 ${radius}m 안 구역 · 대지 평당가는 최근 24개월 중앙값`} />
        <div className="flex flex-wrap items-center gap-2 border-b border-[#E1E4E9] bg-white px-5 py-2.5">
          <span className="text-[13px] text-[#3A3F4A]">노선</span>
          <Chip active={line === null} onClick={() => update({ line: "" })}>전체</Chip>
          {refs.map((ref) => {
            const colour = metro.lines.find((l) => l.ref === ref)?.colour ?? "#1B1F27";
            return (
              <Chip key={ref} active={line === ref} onClick={() => update({ line: ref })}>
                <span className="h-2.5 w-2.5 rounded-full" style={{ background: colour }} />
                {ref}
              </Chip>
            );
          })}
          <span className="mx-1 h-[22px] w-px bg-[#D5D8DE]" />
          <Chip active={radius === 500} onClick={() => update({ r: "500" })}>반경 500m</Chip>
          <Chip active={radius === 900} onClick={() => update({ r: "900" })}>900m</Chip>
        </div>
        <div className="flex min-h-0 flex-1">
          <main className="relative min-w-0 flex-1">
            <MetroDiagram
              metro={metro}
              near={near}
              line={line}
              selected={selected?.name ?? null}
              focus={stationName}
              onSelect={(name) => update({ station: name })}
            />
          </main>
          <aside className="flex w-[360px] flex-none flex-col border-l border-[#E1E4E9] bg-white">
            <StationPanel station={selected} badges={badges} zones={selectedNear} radius={radius} />
          </aside>
        </div>
      </div>

      <div className="min-[900px]:hidden">
        <MobileMetro
          metro={metro}
          near={near}
          radius={radius}
          line={line && refs.includes(line) ? line : MOBILE_DEFAULT_LINE}
          onLine={(ref) => update({ line: ref })}
        />
      </div>
    </>
  );
}

/** 칩 버튼 (노선 · 반경 선택) */
function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={`flex h-[34px] cursor-pointer items-center gap-1.5 rounded-full border px-3 text-[13px] ${
        active ? "border-[#1F5BD6] bg-[#EAF1FF] font-bold text-[#1F5BD6]" : "border-[#D5D8DE] bg-white text-[#3A3F4A]"
      }`}
    >
      {children}
    </button>
  );
}
