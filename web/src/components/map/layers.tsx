"use client";
// 지도 레이어 — 지하철 · 새 철도 노선 · 학교 · 공매 물건. 레이어 칩이 켠 것만 그린다.
import L from "leaflet";
import type { Feature, FeatureCollection, Geometry, Point } from "geojson";
import { useEffect, useMemo, useState } from "react";
import { CircleMarker, GeoJSON, Marker, Polyline, Popup, Tooltip, useMap, useMapEvents } from "react-leaflet";
import Supercluster from "supercluster";

import { formatMan } from "@/lib/format";
import type { OnbidUnit, RailLine, RailStation, School, Tier } from "@/lib/types";

/** 지하철 속성 (파이프라인 그대로) */
interface SubwayProps {
  colour?: string;
  name?: string;
  kind?: string;
  ref?: string;
}

/** 철도 노선 색 · 선 모양 (DESIGN · 지도 시안) */
const RAIL_STYLE: Record<Tier, L.PathOptions> = {
  1: { color: "#D9480F", weight: 4, opacity: 0.9 },
  2: { color: "#E8590C", weight: 3, opacity: 0.9, dashArray: "8 6" },
  3: { color: "#ADB5BD", weight: 2.5, opacity: 0.9, dashArray: "2 6", lineCap: "round" },
};
const RAIL_STATION = "#D9480F";
const ONBID_BLUE = "#1F5FBF";

/** 지도 범위 [서, 남, 동, 북] */
export type Bounds = [number, number, number, number];

/** 범위 안인지 */
export function inBounds(lat: number, lng: number, b: Bounds): boolean {
  return lat >= b[1] && lat <= b[3] && lng >= b[0] && lng <= b[2];
}

// ---- 지하철 ----

/** 기존 지하철: 선은 항상, 역 이름은 줌 14 이상 · 화면 안만 */
export function SubwayLayer({ zoom, bounds }: { zoom: number; bounds: Bounds | null }) {
  const [data, setData] = useState<FeatureCollection<Geometry, SubwayProps> | null>(null);
  useEffect(() => {
    let alive = true;
    fetch("/data/subway.geojson")
      .then((r) => r.json() as Promise<FeatureCollection<Geometry, SubwayProps>>)
      .then((d) => {
        if (alive) setData(d);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  if (data === null) return null;
  const lines = data.features.filter((f) => f.geometry.type !== "Point");
  const stations = zoom >= 14 && bounds
    ? data.features.filter((f): f is Feature<Point, SubwayProps> => {
        if (f.geometry.type !== "Point") return false;
        const [lng, lat] = f.geometry.coordinates;
        return inBounds(lat, lng, bounds);
      })
    : [];

  return (
    <>
      {lines.map((f, i) => (
        <GeoJSON
          key={`s${i}`}
          data={f}
          style={{ color: f.properties.colour ?? "#6C757D", weight: 4, opacity: 0.85 }}
        />
      ))}
      {stations.map((f, i) => {
        const [lng, lat] = f.geometry.coordinates;
        return (
          <CircleMarker
            key={`st${i}`}
            center={[lat, lng]}
            radius={4}
            pathOptions={{ color: "#3A3F4A", weight: 1.5, fillColor: "#FFFFFF", fillOpacity: 1 }}
          >
            <Tooltip direction="top" offset={[0, -6]} permanent>
              {f.properties.name ?? ""}
            </Tooltip>
          </CircleMarker>
        );
      })}
    </>
  );
}

// ---- 새 철도 노선 ----

/** 새 철도 노선 선형 (dashed · tier) 과 새 역 */
export function RailLayer({ lines, stations }: { lines: RailLine[]; stations: RailStation[] }) {
  return (
    <>
      {lines.map((l) => (
        <Polyline key={l.sectionId} positions={l.coords} pathOptions={RAIL_STYLE[l.tier]}>
          <Tooltip sticky>{l.line}</Tooltip>
        </Polyline>
      ))}
      {stations.map((s, i) => (
        <CircleMarker
          key={`rs${i}`}
          center={[s.lat, s.lng]}
          radius={5}
          pathOptions={{ color: RAIL_STATION, weight: 2.5, fillColor: "#FFFFFF", fillOpacity: 1 }}
        >
          <Tooltip>{`${s.name} · ${s.line}`}</Tooltip>
        </CircleMarker>
      ))}
    </>
  );
}

// ---- 학교 ----

const SCHOOL_LETTER: Record<School["level"], string> = { elem: "초", middle: "중", high: "고" };
const schoolIconCache = new Map<School["level"], L.DivIcon>();

/** 학교 글자 아이콘 (수준별 한 번만 만든다) */
function schoolIcon(level: School["level"]): L.DivIcon {
  let icon = schoolIconCache.get(level);
  if (!icon) {
    icon = L.divIcon({
      className: "",
      html:
        `<div style="box-sizing:border-box;width:16px;height:16px;border-radius:50%;background:#FFFFFF;` +
        `border:1.5px solid #3A3F4A;color:#3A3F4A;font:700 9px/13px system-ui,sans-serif;text-align:center;">` +
        `${SCHOOL_LETTER[level]}</div>`,
      iconSize: [16, 16],
      iconAnchor: [8, 8],
    });
    schoolIconCache.set(level, icon);
  }
  return icon;
}

/** 학교 점 — 줌 14 이상 · 화면 안만 */
export function SchoolLayer({ schools, zoom, bounds }: { schools: School[]; zoom: number; bounds: Bounds | null }) {
  if (zoom < 14 || !bounds) return null;
  return (
    <>
      {schools
        .filter((s) => inBounds(s.lat, s.lng, bounds))
        .map((s) => (
          <Marker key={s.id} position={[s.lat, s.lng]} icon={schoolIcon(s.level)}>
            <Tooltip>{s.name}</Tooltip>
          </Marker>
        ))}
    </>
  );
}

// ---- 공매 물건 (묶음) ----

interface UnitProps {
  uid: string;
}

const clusterIconCache = new Map<string, L.DivIcon>();

/** 묶음 원 — 건수에 따라 지름, 같은 모양은 캐시 */
function clusterIcon(count: number): L.DivIcon {
  const size = count < 100 ? 34 : count < 1000 ? 42 : 50;
  const label = count.toLocaleString("en-US");
  const key = `${size}:${label}`;
  let icon = clusterIconCache.get(key);
  if (!icon) {
    icon = L.divIcon({
      className: "",
      html:
        `<div style="box-sizing:border-box;width:${size}px;height:${size}px;border-radius:50%;` +
        `background:rgba(31,95,191,0.88);border:3px solid #FFFFFF;color:#FFFFFF;` +
        `font:700 13px/1 system-ui,sans-serif;display:flex;align-items:center;justify-content:center;">${label}</div>`,
      iconSize: [size, size],
      iconAnchor: [size / 2, size / 2],
    });
    clusterIconCache.set(key, icon);
  }
  return icon;
}

/** 공매 물건 점 묶기 (supercluster) — 지도 범위 · 줌마다 다시 계산한다 */
export function OnbidLayer({ units }: { units: OnbidUnit[] }) {
  const map = useMap();
  const [view, setView] = useState(() => readView(map));
  useMapEvents({ moveend: () => setView(readView(map)) });

  const index = useMemo(() => {
    const idx = new Supercluster<UnitProps>({ radius: 60, maxZoom: 17 });
    idx.load(
      units.map((u) => ({
        type: "Feature" as const,
        properties: { uid: u.uid },
        geometry: { type: "Point" as const, coordinates: [u.lng, u.lat] },
      })),
    );
    return idx;
  }, [units]);
  const byUid = useMemo(() => new Map(units.map((u) => [u.uid, u] as const)), [units]);

  const items = useMemo(() => index.getClusters(view.bounds, view.zoom), [index, view]);

  return (
    <>
      {items.map((f) => {
        const [lng, lat] = f.geometry.coordinates;
        if ("cluster" in f.properties && f.properties.cluster) {
          const clusterId = f.properties.cluster_id;
          const count = f.properties.point_count;
          return (
            <Marker
              key={`c${clusterId}`}
              position={[lat, lng]}
              icon={clusterIcon(count)}
              eventHandlers={{
                click: () => {
                  const zoomTo = Math.min(index.getClusterExpansionZoom(clusterId), 18);
                  map.setView([lat, lng], zoomTo);
                },
              }}
            />
          );
        }
        const uid = f.properties.uid;
        const u = byUid.get(uid);
        if (!u) return null;
        return (
          <CircleMarker
            key={`u${uid}`}
            center={[u.lat, u.lng]}
            radius={7}
            pathOptions={{ color: "#FFFFFF", weight: 2, fillColor: ONBID_BLUE, fillOpacity: 1 }}
          >
            <Popup>
              <div style={{ fontSize: 13, lineHeight: 1.5, maxWidth: 260 }}>
                <div style={{ fontWeight: 700 }}>{u.nm}</div>
                <div>{u.use}</div>
                {u.min !== null ? <div>최저입찰가 {formatMan(u.min / 10000)}</div> : null}
                <a href={u.url} target="_blank" rel="noopener noreferrer">온비드에서 보기</a>
              </div>
            </Popup>
          </CircleMarker>
        );
      })}
    </>
  );
}

/** 지금 지도 범위와 줌 */
function readView(map: L.Map): { bounds: [number, number, number, number]; zoom: number } {
  const b = map.getBounds();
  return { bounds: [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], zoom: Math.round(map.getZoom()) };
}
