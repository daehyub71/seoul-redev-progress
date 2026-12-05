"use client";
// 지도 본체 — 구역 면 · 라벨 상자 · 바탕 지도 · 레이어. 페이지가 걸러 준 구역만 받는다.
import "leaflet/dist/leaflet.css";
import L from "leaflet";
import type { Feature, FeatureCollection, Geometry } from "geojson";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MapContainer, Marker, TileLayer, useMap, useMapEvents } from "react-leaflet";

import { GROUP_COLOR, KIND_LABEL, newZoneBasisTag, SMALL_TYPE_LABEL, shortSmallName, STAGE_LABEL, formatMan, stageGroup, zonePpp } from "@/lib/format";
import { effectiveStage } from "@/lib/timeline";
import type { LayerKey } from "@/lib/filter";
import type { School, SiteData, Zone } from "@/lib/types";

import type { BaseKey, MapView } from "./constants";
import { VWORLD_KEY } from "./constants";
import { Bounds, OnbidLayer, RailLayer, SchoolLayer, SubwayLayer, inBounds } from "./layers";

export interface MapCanvasProps {
  /** 걸러진 구역 (지도에 면 · 라벨로 그린다) */
  zones: Zone[];
  /** 걸러진 소규모 정비 구역 (레이어가 꺼져 있으면 빈 목록) — F32 */
  small: Zone[];
  site: SiteData;
  selectedId: string | null;
  layers: LayerKey[];
  base: BaseKey;
  onSelect: (id: string) => void;
  onView: (v: MapView) => void;
  onMapReady: (map: L.Map) => void;
}

/** 라벨 상자 최대 개수 (화면 안 구역) */
const LABEL_CAP = 80;
/** 라벨이 나타나는 줌 */
const LABEL_ZOOM = 15;
/** 소규모 정비 라벨이 나타나는 줌 (F32) */
const SMALL_LABEL_ZOOM = 17; // 16 에서는 가로주택 라벨이 겹쳐 읽을 수 없다(화면 점검 12-05)
/** 고른 구역에 맞출 때 최대 줌 */
const FIT_MAX_ZOOM = 16;

/** 구역 경계 파일 (zones.geojson) — properties.id 로 구역과 잇는다 */
type ZoneShapes = FeatureCollection<Geometry, { id: string }>;

/** 구역 면 · 점 스타일 — 고르면 진해진다 (DESIGN §3) */
function zoneStyle(zone: Zone, selected: boolean): L.PathOptions {
  const color = GROUP_COLOR[stageGroup(effectiveStage(zone))];
  // 그린 근사 경계는 윤곽을 점선으로 그려 실측 경계와 구별한다
  const dashArray = zone.geo === "drawn" ? "6 4" : undefined;
  return selected
    ? { color, weight: 3, fillColor: color, fillOpacity: 0.45, dashArray }
    : { color, weight: 1.6, fillColor: color, fillOpacity: 0.22, dashArray };
}

/** 라벨 상자 HTML — 머리띠(유형 · 단계) + 이름 + 대지 평당가 */
function labelHtml(z: Zone): string {
  const color = GROUP_COLOR[stageGroup(effectiveStage(z))];
  const ppp = zonePpp(z);
  const pppText = ppp === null ? "대지 —" : `대지 ${formatMan(ppp)}<span style="font-weight:400;color:#5A6170">/평</span>`;
  const tag = newZoneBasisTag(z);
  const head = `${KIND_LABEL[z.kind]} · ${STAGE_LABEL[effectiveStage(z)]}${tag ? ` · ${tag.short}` : ""}`;
  return (
    `<div style="transform:translate(-50%,-100%);border:1px ${tag?.caution ? "dashed" : "solid"} ${color};border-radius:6px;background:#fff;` +
    `box-shadow:0 2px 6px rgba(20,30,50,.18);white-space:nowrap;text-align:left;font-family:inherit;cursor:pointer;">` +
    `<span style="display:block;background:${color};color:#fff;font-size:11px;font-weight:500;padding:2px 7px;border-radius:5px 5px 0 0">${escapeHtml(head)}</span>` +
    `<span style="display:block;padding:3px 7px 0;font-size:13px;font-weight:700;color:#1B1F27">${escapeHtml(z.name)}</span>` +
    `<span style="display:block;padding:2px 7px 4px;font-size:12px;font-weight:700;color:#1B1F27">${pppText}</span>` +
    `</div>`
  );
}

/** HTML 특수문자 가리기 (구역 이름을 그대로 넣으므로) */
function escapeHtml(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

const labelIconCache = new Map<string, L.DivIcon>();

/** 라벨 아이콘 — 같은 HTML 은 한 번만 만든다 */
function labelIcon(html: string): L.DivIcon {
  let icon = labelIconCache.get(html);
  if (!icon) {
    icon = L.divIcon({ className: "", html, iconSize: [0, 0], iconAnchor: [0, 0] });
    labelIconCache.set(html, icon);
  }
  return icon;
}

/** 지금 지도 범위와 줌 */
function readView(map: L.Map): MapView {
  const b = map.getBounds();
  return { bounds: [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], zoom: map.getZoom() };
}

/** 지도 인스턴스를 위로 알린다 (확대 · 축소 단추 등 겉 요소가 쓴다) */
function MapHandle({ onReady }: { onReady: (map: L.Map) => void }) {
  const map = useMap();
  useEffect(() => {
    onReady(map);
  }, [map, onReady]);
  return null;
}

/** 지도 범위가 바뀔 때 알린다 */
function ViewWatcher({ onChange }: { onChange: (v: MapView) => void }) {
  const map = useMap();
  useMapEvents({ moveend: () => onChange(readView(map)) });
  useEffect(() => {
    onChange(readView(map));
  }, [map, onChange]);
  return null;
}

/** 구역 한 개에 맞춘다 — 경계가 있으면 경계 전체, 없으면 중심 (최대 줌 16) */
function fitTo(map: L.Map, item: { layer: L.FeatureGroup | L.CircleMarker; zone: Zone; circle: boolean }): void {
  if (item.circle) {
    map.setView([item.zone.center.lat, item.zone.center.lng], FIT_MAX_ZOOM);
    return;
  }
  map.fitBounds((item.layer as L.FeatureGroup).getBounds(), { maxZoom: FIT_MAX_ZOOM, padding: [40, 40] });
}

/** 구역 면 · 점. 걸러진 구역만 그리고, 고른 구역만 진하게 한다. */
function ZoneShapesLayer({
  zones,
  selectedId,
  onSelect,
  skipFitRef,
}: {
  zones: Zone[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** 지도 안에서 고른 구역 id — 이 경우는 맞춤을 건너뛴다 */
  skipFitRef: React.MutableRefObject<string | null>;
}) {
  const map = useMap();
  const [shapes, setShapes] = useState<ZoneShapes | null>(null);
  const selectedRef = useRef<string | null>(selectedId);
  const pendingFitRef = useRef<string | null>(null);
  const itemsRef = useRef(new Map<string, { layer: L.FeatureGroup | L.CircleMarker; zone: Zone; circle: boolean }>());

  useEffect(() => {
    let alive = true;
    fetch("/data/zones.geojson")
      .then((r) => r.json() as Promise<ZoneShapes>)
      .then((d) => {
        if (alive) setShapes(d);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  // 고른 구역이 바뀌면 두 개만 다시 칠하고, 지도 밖에서 고른 것이면 그 구역에 맞춘다
  useEffect(() => {
    selectedRef.current = selectedId;
    for (const [id, item] of itemsRef.current) {
      const sel = id === selectedId;
      if (item.circle) {
        const c = item.layer as L.CircleMarker;
        c.setStyle(zoneStyle(item.zone, sel));
        c.setRadius(sel ? 8 : 6);
      } else {
        (item.layer as L.FeatureGroup).setStyle(zoneStyle(item.zone, sel));
      }
    }
    if (selectedId === null) {
      pendingFitRef.current = null;
      return;
    }
    if (skipFitRef.current === selectedId) {
      skipFitRef.current = null;
      return;
    }
    const item = itemsRef.current.get(selectedId);
    if (item) {
      fitTo(map, item);
      pendingFitRef.current = null;
    } else {
      pendingFitRef.current = selectedId; // 면을 아직 못 받았으면 받은 뒤에 맞춘다
    }
  }, [selectedId, map, skipFitRef]);

  // 걸러진 구역이 바뀌면 다시 그린다
  useEffect(() => {
    if (shapes === null) return;
    const group = L.layerGroup().addTo(map);
    const items = new Map<string, { layer: L.FeatureGroup | L.CircleMarker; zone: Zone; circle: boolean }>();
    const byId = new Map(zones.map((z) => [z.id, z] as const));

    for (const f of shapes.features as Feature<Geometry, { id: string }>[]) {
      const id = f.properties.id;
      const zone = byId.get(id);
      if (!zone) continue;
      const g = L.geoJSON(f, { style: () => zoneStyle(zone, selectedRef.current === id) });
      g.on("click", () => onSelect(id));
      group.addLayer(g);
      items.set(id, { layer: g, zone, circle: false });
    }
    // 경계가 없는 구역은 중심에 점으로 둔다
    for (const zone of zones) {
      if (items.has(zone.id)) continue;
      const c = L.circleMarker([zone.center.lat, zone.center.lng], {
        ...zoneStyle(zone, selectedRef.current === zone.id),
        radius: selectedRef.current === zone.id ? 8 : 6,
      });
      c.on("click", () => onSelect(zone.id));
      group.addLayer(c);
      items.set(zone.id, { layer: c, zone, circle: true });
    }
    itemsRef.current = items;
    const pending = pendingFitRef.current;
    if (pending !== null) {
      const item = items.get(pending);
      if (item) {
        fitTo(map, item);
        pendingFitRef.current = null;
      }
    }

    return () => {
      group.remove();
      itemsRef.current = new Map();
    };
  }, [map, shapes, zones, onSelect]);

  return null;
}

/** 라벨 상자 — 줌 15 이상, 화면 안 구역만, 최대 80개 */
function ZoneLabels({
  zones,
  view,
  onSelect,
}: {
  zones: Zone[];
  view: MapView | null;
  onSelect: (id: string) => void;
}) {
  const items = useMemo(() => {
    if (view === null || view.zoom < LABEL_ZOOM) return [];
    return zones
      .filter((z) => inBounds(z.center.lat, z.center.lng, view.bounds))
      .slice(0, LABEL_CAP)
      .map((z) => ({ id: z.id, lat: z.center.lat, lng: z.center.lng, icon: labelIcon(labelHtml(z)) }));
  }, [zones, view]);

  return (
    <>
      {items.map((it) => (
        <Marker
          key={it.id}
          position={[it.lat, it.lng]}
          icon={it.icon}
          eventHandlers={{ click: () => onSelect(it.id) }}
        />
      ))}
    </>
  );
}

/** 소규모 정비 면을 그리는 칸 이름 — 큰 구역(overlay 400)보다 아래 (390) */
const SMALL_PANE = "smallZones";

/** 소규모 정비 면 스타일 (DESIGN DS5) — 점선 · 흐린 채움. 고르면 조금 진해진다. */
function smallStyle(zone: Zone, selected: boolean): L.PathOptions {
  const color = GROUP_COLOR[stageGroup(effectiveStage(zone))];
  return selected
    ? { color, weight: 2, fillColor: color, fillOpacity: 0.4, dashArray: "4 3" }
    : { color, weight: 1, fillColor: color, fillOpacity: 0.18, dashArray: "4 3" };
}

/** 소규모 정비 라벨 상자 HTML — 머리띠(유형 · 단계) + 이름, 11px */
function smallLabelHtml(z: Zone): string {
  const color = GROUP_COLOR[stageGroup(effectiveStage(z))];
  const type = z.smallType ? SMALL_TYPE_LABEL[z.smallType] : KIND_LABEL.small;
  const head = `${type} · ${STAGE_LABEL[effectiveStage(z)]}`;
  return (
    `<div style="transform:translate(-50%,-100%);border:1px solid ${color};border-radius:5px;background:#fff;` +
    `box-shadow:0 1px 4px rgba(20,30,50,.15);white-space:nowrap;text-align:left;font-family:inherit;cursor:pointer;">` +
    `<span style="display:block;background:${color};color:#fff;font-size:11px;padding:1px 6px;border-radius:4px 4px 0 0">${escapeHtml(head)}</span>` +
    `<span style="display:block;padding:2px 6px 3px;font-size:11px;font-weight:700;color:#1B1F27">${escapeHtml(shortSmallName(z.name))}</span>` +
    `</div>`
  );
}

/** 소규모 정비 면 · 고른 구역 맞춤 항목 */
interface SmallItem {
  layer: L.FeatureGroup;
  zone: Zone;
  circle: false;
}

/**
 * 소규모 정비 면. 레이어를 켰을 때만 마운트되어 경계 자료를 그때 받는다 (지연 로드).
 * 큰 구역 아래 칸에 그려서, 겹치면 큰 구역이 먼저 눌린다.
 */
function SmallShapesLayer({
  zones,
  selectedId,
  onSelect,
  skipFitRef,
}: {
  zones: Zone[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  skipFitRef: React.MutableRefObject<string | null>;
}) {
  const map = useMap();
  const [shapes, setShapes] = useState<ZoneShapes | null>(null);
  const selectedRef = useRef<string | null>(selectedId);
  const pendingFitRef = useRef<string | null>(null);
  const itemsRef = useRef(new Map<string, SmallItem>());

  // 전용 칸 (큰 구역 면보다 아래)
  useEffect(() => {
    if (!map.getPane(SMALL_PANE)) map.createPane(SMALL_PANE).style.zIndex = "390";
  }, [map]);

  // 경계 자료는 레이어를 켠 뒤 처음 한 번 받는다. 없으면 빈 도형으로 두고 구역은 그리지 않는다.
  useEffect(() => {
    let alive = true;
    fetch("/data/small_zones.geojson")
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.json() as Promise<ZoneShapes>;
      })
      .then((d) => {
        if (alive) setShapes(d);
      })
      .catch(() => {
        if (alive) setShapes({ type: "FeatureCollection", features: [] });
      });
    return () => {
      alive = false;
    };
  }, []);

  // 고른 소규모 구역 스타일 · 맞춤 (지도 안에서 고른 것은 맞춤을 건너뛴다)
  useEffect(() => {
    selectedRef.current = selectedId;
    for (const [id, item] of itemsRef.current) item.layer.setStyle(smallStyle(item.zone, id === selectedId));
    if (selectedId === null) {
      pendingFitRef.current = null;
      return;
    }
    if (skipFitRef.current === selectedId) {
      skipFitRef.current = null;
      return;
    }
    const item = itemsRef.current.get(selectedId);
    if (item) {
      fitTo(map, { ...item, circle: false });
      pendingFitRef.current = null;
    } else {
      pendingFitRef.current = selectedId; // 경계를 아직 못 받았으면 받은 뒤에 맞춘다
    }
  }, [selectedId, map, skipFitRef]);

  // 보일 소규모 구역이 바뀌면 다시 그린다
  useEffect(() => {
    if (shapes === null) return;
    const group = L.layerGroup().addTo(map);
    const items = new Map<string, SmallItem>();
    const byId = new Map(zones.map((z) => [z.id, z] as const));

    for (const f of shapes.features as Feature<Geometry, { id: string }>[]) {
      const id = f.properties.id;
      const zone = byId.get(id);
      if (!zone) continue;
      const g = L.geoJSON(f, { pane: SMALL_PANE, style: () => smallStyle(zone, selectedRef.current === id) });
      g.on("click", () => onSelect(id));
      group.addLayer(g);
      items.set(id, { layer: g, zone, circle: false });
    }
    itemsRef.current = items;
    const pending = pendingFitRef.current;
    if (pending !== null) {
      const item = items.get(pending);
      if (item) {
        fitTo(map, { ...item, circle: false });
        pendingFitRef.current = null;
      }
    }

    return () => {
      group.remove();
      itemsRef.current = new Map();
    };
  }, [map, shapes, zones, onSelect]);

  return null;
}

/** 소규모 정비 라벨 — 줌 17 이상, 화면 안, 최대 80개 (글자 11px) */
function SmallLabels({ zones, view, onSelect }: { zones: Zone[]; view: MapView | null; onSelect: (id: string) => void }) {
  const items = useMemo(() => {
    if (view === null || view.zoom < SMALL_LABEL_ZOOM) return [];
    return zones
      .filter((z) => inBounds(z.center.lat, z.center.lng, view.bounds))
      .slice(0, LABEL_CAP)
      .map((z) => ({ id: z.id, lat: z.center.lat, lng: z.center.lng, icon: labelIcon(smallLabelHtml(z)) }));
  }, [zones, view]);

  return (
    <>
      {items.map((it) => (
        <Marker key={it.id} position={[it.lat, it.lng]} icon={it.icon} eventHandlers={{ click: () => onSelect(it.id) }} />
      ))}
    </>
  );
}

/** 바탕 지도 타일 */
function BaseTiles({ base }: { base: BaseKey }) {
  if (base === "satellite") {
    if (!VWORLD_KEY) return null;
    return (
      <TileLayer
        url={`https://api.vworld.kr/req/wmts/1.0.0/${VWORLD_KEY}/Satellite/{z}/{y}/{x}.jpeg`}
        attribution="&copy; 브이월드"
        maxZoom={19}
      />
    );
  }
  return (
    <TileLayer
      url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
      attribution="&copy; OpenStreetMap contributors"
      className="tiles-gray"
      maxZoom={19}
    />
  );
}

/** 지도 본체 */
export default function MapCanvas({
  zones,
  small,
  site,
  selectedId,
  layers,
  base,
  onSelect,
  onView,
  onMapReady,
}: MapCanvasProps) {
  const [view, setView] = useState<MapView | null>(null);
  // 지도 안(면 · 라벨)에서 고른 것은 맞춤을 건너뛴다 — 목록 · 주소창에서 고른 것만 맞춘다
  const skipFitRef = useRef<string | null>(null);
  const handleMapSelect = useCallback(
    (id: string) => {
      skipFitRef.current = id;
      onSelect(id);
    },
    [onSelect],
  );
  // 범위 알림은 안정된 함수로 — 바뀔 때마다 지도가 다시 묻지 않게
  const handleView = useCallback(
    (v: MapView) => {
      setView(v);
      onView(v);
    },
    [onView],
  );
  // 고른 구역이 소규모 정비면 큰 구역 강조는 끄고 소규모 쪽에 넘긴다
  const smallIds = useMemo(() => new Set(site.small.map((z) => z.id)), [site.small]);
  const smallSelectedId = selectedId !== null && smallIds.has(selectedId) ? selectedId : null;
  const bigSelectedId = smallSelectedId === null ? selectedId : null;
  const smallOn = layers.includes("small");
  const bounds = view?.bounds ?? null;
  const zoom = view?.zoom ?? 0;
  const railOn = layers.includes("rail") && site.sources.rail.ok;
  const onbidOn = layers.includes("onbid") && site.sources.onbid.ok && site.onbid !== null;

  return (
    <MapContainer
      center={[37.55, 126.99]}
      zoom={12}
      minZoom={9}
      maxZoom={19}
      zoomControl={false}
      style={{ height: "100%", width: "100%" }}
    >
      <MapHandle onReady={onMapReady} />
      <ViewWatcher onChange={handleView} />
      <BaseTiles base={base} />
      {smallOn ? (
        <SmallShapesLayer zones={small} selectedId={smallSelectedId} onSelect={handleMapSelect} skipFitRef={skipFitRef} />
      ) : null}
      <ZoneShapesLayer zones={zones} selectedId={bigSelectedId} onSelect={handleMapSelect} skipFitRef={skipFitRef} />
      {layers.includes("subway") ? <SubwayLayer zoom={zoom} bounds={bounds} /> : null}
      {railOn && site.railLines ? (
        <RailLayer lines={site.railLines} stations={site.railStations ?? []} />
      ) : null}
      {layers.includes("school") ? (
        <SchoolLayerLoader zoom={zoom} bounds={bounds} />
      ) : null}
      {onbidOn && site.onbid ? <OnbidLayer units={site.onbid} /> : null}
      <ZoneLabels zones={zones} view={view} onSelect={handleMapSelect} />
      {smallOn ? <SmallLabels zones={small} view={view} onSelect={handleMapSelect} /> : null}
    </MapContainer>
  );
}

/** 학교 자료를 받아 학교 레이어에 넘긴다 */
function SchoolLayerLoader({ zoom, bounds }: { zoom: number; bounds: Bounds | null }) {
  const [schools, setSchools] = useState<School[] | null>(null);
  useEffect(() => {
    let alive = true;
    fetch("/data/schools.json")
      .then((r) => r.json() as Promise<{ schools: School[] }>)
      .then((d) => {
        if (alive) setSchools(d.schools);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);
  if (schools === null) return null;
  return <SchoolLayer schools={schools} zoom={zoom} bounds={bounds} />;
}

