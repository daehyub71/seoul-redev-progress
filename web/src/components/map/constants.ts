// 지도판 공용 타입과 상수 — Leaflet 을 가져오지 않는다 (페이지가 정적으로 미리 그릴 때도 안전하게 쓴다).

/** 바탕 지도 — 일반(회색 OSM) · 위성(브이월드, 키가 있을 때만) */
export type BaseKey = "gray" | "satellite";

/** 브이월드 키 (빌드 때 넣는다. 없으면 위성 · 지적도는 쓸 수 없다) */
export const VWORLD_KEY = process.env.NEXT_PUBLIC_VWORLD_KEY ?? "";

/** 지도 현재 범위 [서, 남, 동, 북] · 줌 */
export interface MapView {
  bounds: [number, number, number, number];
  zoom: number;
}
