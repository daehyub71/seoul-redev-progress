"""서울도시공간포털 서울플랜+ 공식 경계 — 점 구역에 붙일 도형(D33).

열린데이터광장 경계 자료(OA-22712, UQ120 층)는 반기마다 나와서 그 뒤 지정된 구역은 점으로만 보인다.
같은 UQ120 층을 서울도시공간포털 지도 화면이 구역 하나씩(PRESENT_SN) 조회해 그리므로,
그 조회 응답을 손으로 한 번 받아(원본은 저장소 밖 캐시)
WGS84 로 바꿔 `data/live_boundaries.json` 에 싣는다.
어느 구역이 어느 PRESENT_SN 인지는 `research/live_boundary_map.json` 에 손으로 적는다
(이름 · 면적 · 위치 대조).

    python -m pipeline.live --raw-dir ~/.cache/seoul-redev-progress/raw/plan_live
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from pipeline.boundary import _area_wgs
from pipeline.proj import epsg5174_to_wgs84

ROOT: Final = Path(__file__).resolve().parent.parent
LIVE_PATH: Final = ROOT / "data" / "live_boundaries.json"
MAP_PATH: Final = ROOT / "research" / "live_boundary_map.json"
DEFAULT_RAW_DIR: Final = Path.home() / ".cache" / "seoul-redev-progress" / "raw" / "plan_live"
SOURCE_URL: Final = "https://urban.seoul.go.kr/view/html/PMNU1110000001"
PRESENT_SN_RE: Final = re.compile(r"\d{5}UQ120PS\d{12}")
COORD_DIGITS: Final = 7
LNG_RANGE: Final = (126.7, 127.3)
LAT_RANGE: Final = (37.4, 37.75)
# 변환한 도형 넓이와 공식 넓이(DGM_AR)의 허용 차 — 좌표 변환 · 고리 차이만 남아야 한다
AREA_TOL: Final = 0.03


class LiveError(ValueError):
    """공식 경계 응답 · 파일이 규칙에 맞지 않을 때."""


def convert_response(raw: Mapping[str, Any], zone_id: str) -> dict[str, Any]:
    """서울플랜+ 지도 조회 응답(ArcGIS JSON, EPSG:5174) 하나를 공식 경계 항목으로 바꾼다.

    Args:
        raw: PRESENT_SN 하나로 조회한 응답.
        zone_id: 이 경계를 붙일 구역 id.

    Returns:
        {"id", "present_sn", "name_official", "area_official_m2", "rings"}.
        rings 는 닫힌 WGS84 [lng, lat] 고리들.

    Raises:
        LiveError: 좌표계가 5174 가 아니거나 도형이 정확히 하나가 아닐 때.
    """
    sr = raw.get("spatialReference") or {}
    if 5174 not in (sr.get("latestWkid"), sr.get("wkid")):
        raise LiveError(f"{zone_id}: 좌표계가 EPSG:5174 가 아니다: {sr}")
    features = raw.get("features")
    if not isinstance(features, list) or len(features) != 1:
        raise LiveError(f"{zone_id}: 도형이 정확히 하나가 아니다")
    attrs = features[0].get("attributes") or {}
    rings_5174 = (features[0].get("geometry") or {}).get("rings")
    if not isinstance(rings_5174, list) or not rings_5174:
        raise LiveError(f"{zone_id}: 고리가 없다")
    rings: list[list[list[float]]] = []
    for ring in rings_5174:
        pts = [list(epsg5174_to_wgs84(float(x), float(y))) for x, y in ring]
        pts = [[round(lng, COORD_DIGITS), round(lat, COORD_DIGITS)] for lng, lat in pts]
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        rings.append(pts)
    return {
        "id": zone_id,
        "present_sn": str(attrs.get("PRESENT_SN", "")),
        "name_official": str(attrs.get("DGM_NM", "")).strip(),
        "area_official_m2": attrs.get("DGM_AR"),
        "rings": rings,
    }


def build_live_doc(mapping: Mapping[str, Any], raw_dir: Path) -> dict[str, Any]:
    """맞춤표와 캐시 원본으로 data/live_boundaries.json 내용을 만든다.

    Args:
        mapping: {"fetched_on": ISO 날짜, "map": {구역 id: PRESENT_SN}}.
        raw_dir: PRESENT_SN.json 응답이 있는 폴더.

    Returns:
        파일 내용 객체.
    """
    boundaries = []
    for zone_id, sn in mapping["map"].items():
        raw = json.loads((raw_dir / f"{sn}.json").read_text(encoding="utf-8"))
        entry = convert_response(raw, zone_id)
        if entry["present_sn"] != sn:
            raise LiveError(f"{zone_id}: 응답의 PRESENT_SN {entry['present_sn']} 이 맞춤표 {sn} 와 다르다")
        boundaries.append(entry)
    return {"fetched_on": mapping["fetched_on"], "source_url": SOURCE_URL, "boundaries": boundaries}


def load_live(path: Path, point_ids: set[str]) -> list[dict[str, Any]]:
    """data/live_boundaries.json 을 읽고 검사한다. 파일이 없으면 빈 목록.

    Args:
        path: 공식 경계 파일.
        point_ids: 경계가 없는 점 구역 id. 여기에 없는 id 에는 붙이지 않는다.

    Returns:
        검사를 통과한 항목 목록(파일 순서). 각 항목에 fetched_on · source_url 이 붙는다.

    Raises:
        LiveError: 형식 · 범위 · 면적 규칙을 어겼을 때.
    """
    if not path.is_file():
        return []
    doc = json.loads(path.read_text(encoding="utf-8"))
    fetched_on = doc.get("fetched_on")
    try:
        datetime.date.fromisoformat(str(fetched_on))
    except ValueError as exc:
        raise LiveError(f"{path.name}: fetched_on 이 ISO 날짜가 아니다") from exc
    raw = doc.get("boundaries")
    if not isinstance(raw, list):
        raise LiveError(f"{path.name}: boundaries 목록이 없다")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for entry in raw:
        zid = entry.get("id")
        where = f"{path.name} · {zid}"
        if not isinstance(zid, str) or zid not in point_ids:
            raise LiveError(f"{where}: 경계가 없는 점 구역이 아니다")
        if zid in seen:
            raise LiveError(f"{where}: id 가 중복이다")
        seen.add(zid)
        if not PRESENT_SN_RE.fullmatch(str(entry.get("present_sn", ""))):
            raise LiveError(f"{where}: present_sn 형식이 아니다")
        rings: Sequence[Sequence[Sequence[float]]] = entry.get("rings") or []
        if not rings:
            raise LiveError(f"{where}: 고리가 없다")
        for ring in rings:
            if len(ring) < 4 or list(ring[0]) != list(ring[-1]):
                raise LiveError(f"{where}: 고리가 닫혀 있지 않거나 점이 모자라다")
            for lng, lat in ring:
                if not (LNG_RANGE[0] <= lng <= LNG_RANGE[1] and LAT_RANGE[0] <= lat <= LAT_RANGE[1]):
                    raise LiveError(f"{where}: 서울 범위 밖 점 [{lng}, {lat}]")
        official = entry.get("area_official_m2")
        if not isinstance(official, (int, float)) or official <= 0:
            raise LiveError(f"{where}: area_official_m2 가 양수가 아니다")
        area = _area_wgs([[(float(x), float(y)) for x, y in r] for r in rings])
        if abs(area - official) / official > AREA_TOL:
            raise LiveError(
                f"{where}: 도형 넓이 {area:.0f}㎡ 가 공식 넓이 {official:.0f}㎡ 와 3% 넘게 다르다"
            )
        source_url = str(doc.get("source_url", SOURCE_URL))
        out.append({**entry, "fetched_on": str(fetched_on), "source_url": source_url})
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """맞춤표 + 캐시 원본 → data/live_boundaries.json."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--map", type=Path, default=MAP_PATH)
    parser.add_argument("--out", type=Path, default=LIVE_PATH)
    args = parser.parse_args(argv)
    mapping = json.loads(args.map.read_text(encoding="utf-8"))
    doc = build_live_doc(mapping, args.raw_dir)
    args.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"공식 경계 {len(doc['boundaries'])}곳 → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
