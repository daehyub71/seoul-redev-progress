"use client";
// 지도판 (첫 화면) — 걸러 보기 칩 · 구역 목록 · 지도 · 구역 상세. 걸러 보기 상태는 주소창 쿼리가 쥔다.
import type L from "leaflet";
import dynamic from "next/dynamic";
import { useCallback, useMemo, useState, useSyncExternalStore } from "react";

import ZoneDetail from "@/components/detail/ZoneDetail";
import TopBar from "@/components/TopBar";
import { DesktopChips, MobileChips } from "@/components/map/FilterBar";
import MapOverlays from "@/components/map/MapOverlays";
import MobileSheet, { type SheetLevel } from "@/components/map/MobileSheet";
import ZoneList from "@/components/map/ZoneList";
import type { BaseKey, MapView, PanTarget } from "@/components/map/constants";
import { type MapFilter, applyMapFilter, parseMapQuery, sortZones, toMapQuery } from "@/lib/filter";
import { useSite } from "@/lib/useSite";
import type { Zone } from "@/lib/types";

/** 지도 칸은 Leaflet 이 창을 쓰므로 서버에서 그리지 않는다 */
const MapCanvas = dynamic(() => import("@/components/map/MapCanvas"), { ssr: false });

/** 주소창 쿼리가 바뀌었다고 알리는 자체 이벤트 (replaceState 는 이벤트를 내지 않는다) */
const QUERY_EVENT = "seoul-redev-query";
const NO_ZONES: Zone[] = [];

/** 주소창 쿼리 구독 */
function subscribeQuery(onChange: () => void): () => void {
  window.addEventListener("popstate", onChange);
  window.addEventListener(QUERY_EVENT, onChange);
  return () => {
    window.removeEventListener("popstate", onChange);
    window.removeEventListener(QUERY_EVENT, onChange);
  };
}

/** 서버 미리 그리기 때는 쿼리가 없다고 본다 (화면이 어긋나지 않게) */
function serverQuery(): string {
  return "";
}

/** 걸러 보기 상태를 주소창에 쓴다 (새 기록을 쌓지 않는다 — 정적 내보내기라 서버는 없다) */
function writeQuery(next: MapFilter): void {
  const qs = toMapQuery(next);
  window.history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}`);
  window.dispatchEvent(new Event(QUERY_EVENT));
}

/** 범위 안인지 (구역 중심 기준) */
function inView(lat: number, lng: number, b: MapView["bounds"]): boolean {
  return lat >= b[1] && lat <= b[3] && lng >= b[0] && lng <= b[2];
}

/**
 * 지도판 페이지.
 * @returns 지도 화면
 */
export default function MapPage() {
  const { data: site, error } = useSite();
  const search = useSyncExternalStore(subscribeQuery, () => window.location.search, serverQuery);
  const filter = useMemo(() => parseMapQuery(search), [search]);

  const [view, setView] = useState<MapView | null>(null);
  const [map, setMap] = useState<L.Map | null>(null);
  const [base, setBase] = useState<BaseKey>("gray");
  const [pan, setPan] = useState<PanTarget | null>(null);
  const [sheet, setSheet] = useState<SheetLevel>("min");

  /** 바꿀 항목만 넘기면 나머지는 주소창의 현재 값을 따른다 */
  const update = useCallback((patch: Partial<MapFilter>) => {
    writeQuery({ ...parseMapQuery(window.location.search), ...patch });
  }, []);

  const zones = site?.zones ?? NO_ZONES;
  const passing = useMemo(() => applyMapFilter(zones, filter), [zones, filter]);
  const inScreen = useMemo(
    () => (view === null ? passing : passing.filter((z) => inView(z.center.lat, z.center.lng, view.bounds))),
    [passing, view],
  );
  const listed = useMemo(() => sortZones(inScreen, filter.sort), [inScreen, filter.sort]);
  const selected = useMemo(
    () => (filter.zone === null ? null : (zones.find((z) => z.id === filter.zone) ?? null)),
    [zones, filter.zone],
  );

  const selectZone = useCallback(
    (id: string) => {
      update({ zone: id });
      setSheet("mid");
    },
    [update],
  );
  const pickZone = useCallback(
    (z: Zone) => {
      update({ zone: z.id });
      setPan((p) => ({ lat: z.center.lat, lng: z.center.lng, seq: (p?.seq ?? 0) + 1 }));
      setSheet("mid");
    },
    [update],
  );
  const closeZone = useCallback(() => update({ zone: null }), [update]);
  const onMapReady = useCallback((m: L.Map) => setMap(m), []);
  const onSort = useCallback((s: MapFilter["sort"]) => update({ sort: s }), [update]);
  const onSearch = useCallback((q: string) => update({ q }), [update]);

  const searchBox = (
    <input
      aria-label="구역 검색"
      placeholder="구역 이름 · 구 · 지번 · 역 이름"
      value={filter.q}
      onChange={(e) => onSearch(e.target.value)}
      className="min-w-0 flex-1 bg-transparent text-[14px] outline-none"
    />
  );

  let panelBody: React.ReactNode = null;
  if (site) {
    panelBody =
      selected !== null ? (
        <div className="flex min-h-0 flex-1 flex-col overflow-auto">
          <ZoneDetail
            zone={selected}
            items={site.items.filter((i) => i.zoneId === selected.id)}
            officialAsOf={site.officialAsOf}
            tradesAsOf={site.tradesAsOf}
            onClose={closeZone}
          />
        </div>
      ) : (
        <ZoneList
          zones={listed}
          sort={filter.sort}
          selectedId={filter.zone}
          onSort={onSort}
          onPick={pickZone}
        />
      );
  }

  return (
    <div className="flex h-dvh flex-col bg-[#F4F5F7] text-[#1B1F27]">
      {/* 데스크톱 머리 · 칩 줄 */}
      <div className="max-[899px]:hidden">
        <TopBar
          active="map"
          right={site ? `공식 자료 ${site.officialAsOf} 기준 · 실거래 ${site.tradesAsOf}까지` : null}
        >
          <label className="flex h-[38px] w-[420px] max-w-[40vw] items-center gap-2 rounded-lg bg-[#F1F3F6] px-3">
            <SearchIcon />
            {searchBox}
          </label>
        </TopBar>
        {site ? (
          <div className="flex flex-wrap items-center gap-2 border-b border-[#E1E4E9] bg-white px-5 py-2.5">
            <DesktopChips
              filter={filter}
              onChange={update}
              railOk={site.sources.rail.ok}
              onbidOk={site.sources.onbid.ok}
            />
          </div>
        ) : null}
      </div>

      <div className="relative flex min-h-0 flex-1">
        {site ? (
          <MobileSheet level={sheet} onLevel={setSheet}>
            {panelBody}
          </MobileSheet>
        ) : null}

        <main className="relative min-w-0 flex-1 overflow-hidden bg-[#E9ECEF]">
          {site ? (
            <MapCanvas
              zones={passing}
              site={site}
              selectedId={filter.zone}
              layers={filter.layers}
              base={base}
              panTo={pan}
              onSelect={selectZone}
              onView={setView}
              onMapReady={onMapReady}
            />
          ) : (
            <div className="p-6 text-[15px]">
              {error ? "자료를 받지 못했습니다. 잠시 뒤 다시 열어 주세요." : "자료를 불러오는 중…"}
            </div>
          )}

          {site ? (
            <>
              <MapOverlays map={map} base={base} onBase={setBase} />
              {/* 휴대폰 머리 — 검색 · 노선도 · 칩 줄 (지도 위에 떠 있다) */}
              <div className="absolute left-3 right-3 top-3 z-[1000] flex flex-col gap-2 min-[900px]:hidden">
                <div className="flex h-11 items-center gap-2 rounded-[10px] bg-white px-3 shadow-[0_2px_8px_rgba(0,0,0,.15)]">
                  <SearchIcon />
                  {searchBox}
                  <a href="/metro/" className="whitespace-nowrap text-[13px] font-bold text-[#1F5BD6]">
                    노선도
                  </a>
                </div>
                <MobileChips
                  filter={filter}
                  onChange={update}
                  railOk={site.sources.rail.ok}
                  onbidOk={site.sources.onbid.ok}
                />
              </div>
            </>
          ) : null}
        </main>
      </div>
    </div>
  );
}

/** 돋보기 선 아이콘 */
function SearchIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#5A6170" strokeWidth="2" aria-hidden="true">
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-3.5-3.5" />
    </svg>
  );
}
