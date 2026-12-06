"""구역 맞춤 결과를 data/ 의 JSON·GeoJSON·빌드 보고서로 만드는 빌드 모듈.

`python -m pipeline.build [--cache DIR] [--out DIR] [--link-threshold 0.5] [--check]`

- 원본은 캐시(versions.json)에서 찾는다. 맞춤 수동 입력은 data/aliases.json 에 둔다.
- 쓰기는 내용이 같으면 파일을 다시 쓰지 않는다(바이트 재현).
- --check 는 쓰지 않고 검사 항목만 본다(종료 코드 0 또는 1).
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlparse

from pipeline.boundary import (
    PROPEL_STAGE,
    Polygon,
    _area_wgs,
    centroid,
    contains,
    select_scope,
    select_small,
    simplify_rings,
)
from pipeline.fetch import DEFAULT_CACHE, VERSIONS_FILE
from pipeline.items import build_items, host_allowed
from pipeline.live import LIVE_PATH, LiveError, load_live
from pipeline.match import (
    DEFAULT_INDEX_PATH,
    LINK_KINDS,
    ONBID_DIR,
    SGG_CODES,
    TARGET_KINDS,
    Geocoder,
    Point,
    link_overlaps,
    make_geocoder,
    match_zones,
)
from pipeline.shp import load_bundle
from pipeline.verify import apply_updates, is_primary_url, load_records
from pipeline.xlsx import read_sheet
from pipeline.zones import DATA_FIRST_ROW, STAGES, Zone, dump_json, parse_as_of, parse_lot, parse_zones

ROOT: Final = Path(__file__).resolve().parent.parent
DEFAULT_OUT: Final = ROOT / "data"
ALIASES_PATH: Final = ROOT / "data" / "aliases.json"
ZONES_NAME: Final = "zones.json"
GEOJSON_NAME: Final = "zones.geojson"
REPORT_NAME: Final = "build_report.json"
ITEMS_NAME: Final = "items.json"
# 소규모 정비(BZ202~BZ205)는 대형 구역 파일과 따로 쓴다. id 는 "s" + PRESENT_SN.
SMALL_ZONES_NAME: Final = "small_zones.json"
SMALL_GEOJSON_NAME: Final = "small_zones.geojson"
SMALL_ID_PREFIX: Final = "s"
NEW_ZONES_PATH: Final = ROOT / "data" / "new_zones.json"
# 점 구역에 손으로 그린 근사 경계(위치도 기준). 경계가 없는 새 구역만 그릴 수 있다.
DRAWN_PATH: Final = ROOT / "data" / "drawn_boundaries.json"
DRAWN_LNG_RANGE: Final = (126.7, 127.3)
DRAWN_LAT_RANGE: Final = (37.4, 37.75)
DRAWN_AREA_TOL: Final = 0.10
RESEARCH_DIR: Final = ROOT / "research"
# F24 새 구역: 종류별로 허용하는 단계(D17). 재개발 · 재건축은 구역 지정, 모아타운은 관리계획 고시 단계.
NEW_ZONE_STAGES: Final[dict[str, frozenset[str]]] = {
    "redev": frozenset({"designated"}),
    "rebuild": frozenset({"designated"}),
    "moatown": frozenset({"notified"}),
    # SPEC v0.6(2026-12-05): 경계 자료에 아직 없는 신통 후보지 — 서울시 선정위원회 결과로 확인된 것만
    "sintong": frozenset({"selected"}),
}
# 고시 번호(n2026-447) · 신통 선정 회차-연번(n2025-s5-03) · 정보몽땅 목록 연번(n2026-l-01)
NEW_ZONE_ID_RE: Final = re.compile(r"n\d{4}-(?:\d{3}|s\d-\d{2}|l-\d{2})")
# 근거: release = 고시 · 서울시 보도자료(날짜 있음)
#       list = 정비사업 정보몽땅 목록만(선정일 미확인, 화면에 「확인 필요」)
NEW_ZONE_BASES: Final = frozenset({"release", "list"})
NEW_ZONE_SGG: Final = frozenset(SGG_CODES.values())
NEW_ZONE_REQUIRED: Final = ("name", "sgg", "kind", "stage", "dates", "lot_text", "notice", "source_url")
SIMPLIFY_M: Final = 5.0
SIZE_LIMIT_BYTES: Final = 3 * 1024 * 1024
# 서울 범위(검사 ②). 위도 · 경도.
LAT_RANGE: Final = (37.40, 37.72)
LNG_RANGE: Final = (126.75, 127.20)
COORD_DIGITS: Final = 6
KNOWN_STAGES: Final = frozenset(STAGES) | frozenset(PROPEL_STAGE.values())
CITY_WIDE_SGG: Final = "11000"

Ring = Sequence[tuple[float, float]]


class NewZoneError(ValueError):
    """새 구역 입력(data/new_zones.json)이 규칙에 맞지 않을 때 던지는 오류."""


@dataclass(frozen=True)
class Outputs:
    """빌드 결과 세 파일의 문서와 본문 텍스트.

    Attributes:
        zones_doc: data/zones.json 문서.
        zones_text: 그 본문.
        geojson_doc: data/zones.geojson 문서.
        geojson_text: 그 본문.
        report: data/build_report.json 문서.
        report_text: 그 본문.
        excel_rows: 엑셀 데이터 행 수(검사 ① 기준).
        items_doc: data/items.json 문서(소식 · 영상 항목).
        items_text: 그 본문(항목 문서를 만들지 않은 결과면 빈 문자열).
        small_zones_doc: data/small_zones.json 문서(소규모 정비, 완료 제외).
        small_zones_text: 그 본문.
        small_geojson_doc: data/small_zones.geojson 문서.
        small_geojson_text: 그 본문.
    """

    zones_doc: dict[str, Any]
    zones_text: str
    geojson_doc: dict[str, Any]
    geojson_text: str
    report: dict[str, Any]
    report_text: str
    excel_rows: int
    items_doc: dict[str, Any] = field(default_factory=dict)
    items_text: str = ""
    small_zones_doc: dict[str, Any] = field(default_factory=dict)
    small_zones_text: str = ""
    small_geojson_doc: dict[str, Any] = field(default_factory=dict)
    small_geojson_text: str = ""


def _load_json(path: Path) -> dict[str, Any]:
    """JSON 객체 파일을 읽는다.

    Raises:
        ValueError: 최상위가 객체가 아닐 때.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"객체가 아니다: {path}")
    return data


def _shoelace(ring: Ring) -> float:
    """고리의 부호 있는 넓이(평면 좌표 근사, 방향 판정용)."""
    pts = list(ring)
    if len(pts) < 3:
        return 0.0
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    total = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:], strict=False):
        total += x1 * y2 - x2 * y1
    return total / 2.0


def _close(ring: Ring) -> list[list[float]]:
    """GeoJSON 용 닫힌 좌표 목록([lng, lat])."""
    pts = [[float(x), float(y)] for x, y in ring]
    if pts and pts[0] != pts[-1]:
        pts.append(list(pts[0]))
    return pts


def polygon_geometry(rings: Sequence[Ring]) -> dict[str, Any]:
    """고리들을 GeoJSON MultiPolygon 으로 바꾼다.

    가장 넓은 고리와 방향이 같은 고리는 바깥, 반대 방향은 구멍이다. 구멍은 그것을 감싸는
    가장 작은 바깥 고리에 붙이고, 감싸는 바깥이 없으면 독립 다각형으로 둔다.

    Args:
        rings: WGS84 (lng, lat) 고리들(첫 점과 끝 점이 같을 필요는 없다).

    Returns:
        {"type": "MultiPolygon", "coordinates": [...]} 문서 조각.
    """
    usable = [r for r in rings if len(r) >= 3]
    if not usable:
        return {"type": "MultiPolygon", "coordinates": []}
    areas = [_shoelace(r) for r in usable]
    biggest = max(areas, key=abs)
    outer_sign = 1.0 if biggest >= 0 else -1.0
    outer_idx = [i for i, a in enumerate(areas) if a != 0.0 and (a > 0) == (outer_sign > 0)]
    hole_idx = [i for i, a in enumerate(areas) if a != 0.0 and i not in outer_idx]

    parts: dict[int, list[list[list[float]]]] = {i: [_close(usable[i])] for i in outer_idx}
    standalone: list[list[list[list[float]]]] = []
    for h in hole_idx:
        probe = usable[h][0]
        holders = [o for o in outer_idx if contains((usable[o],), probe[0], probe[1])]
        if holders:
            owner = min(holders, key=lambda o: abs(areas[o]))
            parts[owner].append(_close(usable[h]))
        else:
            standalone.append([_close(usable[h])])
    coords = [parts[i] for i in outer_idx] + standalone
    return {"type": "MultiPolygon", "coordinates": coords}


def write_if_changed(path: Path, text: str) -> bool:
    """내용이 다를 때만 파일을 쓴다. UTF-8 바이트 그대로 쓴다.

    Args:
        path: 쓸 경로.
        text: 내용.

    Returns:
        실제로 썼으면 True.
    """
    data = text.encode("utf-8")
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def _round_point(lng: float, lat: float) -> dict[str, float]:
    """좌표를 소수 6자리 객체로 바꾼다."""
    return {"lng": round(lng, COORD_DIGITS), "lat": round(lat, COORD_DIGITS)}


def _center_of(poly: Polygon | None, point: Point | None) -> tuple[dict[str, float] | None, str]:
    """구역의 중심과 그 출처. 도형 중심 → 지오코딩 점 → 없음 순."""
    if poly is not None:
        lng, lat = centroid(poly.rings)
        return _round_point(lng, lat), "boundary"
    if point is not None:
        return _round_point(point.lng, point.lat), point.geo
    return None, "none"


def _stage_gap(zone_stage: str, boundary_stage: str | None) -> bool:
    """경계 단계가 엑셀 단계보다 뒤인지(둘 다 STAGES 에 있을 때만)."""
    if boundary_stage is None or boundary_stage not in STAGES or zone_stage not in STAGES:
        return False
    return STAGES.index(boundary_stage) > STAGES.index(zone_stage)


def _iso_ok(value: object) -> bool:
    """YYYY-MM-DD 형식의 실제 날짜인지 본다."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def load_new_zones(path: Path, existing_ids: set[str]) -> list[dict[str, Any]]:
    """data/new_zones.json 을 읽고 검사한다(F24, D17). 파일이 없으면 빈 목록.

    Args:
        path: 새 구역 파일.
        existing_ids: 이미 있는 구역 id(겹치면 안 된다).

    Returns:
        검사를 통과한 항목 목록(파일 순서).

    Raises:
        NewZoneError: 형식 · 단계 · 날짜 · 출처 규칙을 어겼을 때.
    """
    if not path.is_file():
        return []
    doc = _load_json(path)
    if not _iso_ok(doc.get("checked_on")):
        raise NewZoneError(f"{path.name}: checked_on 이 ISO 날짜가 아니다")
    raw = doc.get("zones")
    if not isinstance(raw, list):
        raise NewZoneError(f"{path.name}: zones 목록이 없다")
    seen: set[str] = set()
    entries: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise NewZoneError(f"{path.name}: 항목이 객체가 아니다")
        zid = entry.get("id")
        where = f"{path.name} · {zid}"
        if not isinstance(zid, str) or NEW_ZONE_ID_RE.fullmatch(zid) is None:
            raise NewZoneError(f"{where}: id 형식이 n2026-NNN 이 아니다")
        if zid in seen or zid in existing_ids:
            raise NewZoneError(f"{where}: id 가 중복이거나 기존 구역과 겹친다")
        seen.add(zid)
        for key in NEW_ZONE_REQUIRED:
            # dates 는 근거가 list 이면 비어 있어도 된다(아래에서 검사)
            if key == "dates" and isinstance(entry.get(key), dict):
                continue
            if not entry.get(key):
                raise NewZoneError(f"{where}: {key} 이 비어 있다")
        if entry["sgg"] not in NEW_ZONE_SGG:
            raise NewZoneError(f"{where}: 모르는 자치구: {entry['sgg']}")
        kind = entry["kind"]
        if kind not in NEW_ZONE_STAGES:
            raise NewZoneError(f"{where}: 모르는 사업 종류: {kind}")
        stage = entry["stage"]
        if stage not in NEW_ZONE_STAGES[kind]:
            raise NewZoneError(f"{where}: {kind} 에 허용되지 않은 단계: {stage}")
        basis = entry.get("basis", "release")
        if basis not in NEW_ZONE_BASES:
            raise NewZoneError(f"{where}: 모르는 근거: {basis}")
        dates = entry["dates"]
        if not isinstance(dates, dict) or (stage not in dates and basis != "list"):
            raise NewZoneError(f"{where}: dates 에 단계 {stage} 의 날짜가 없다")
        for key, value in dates.items():
            if not _iso_ok(value):
                raise NewZoneError(f"{where}: 날짜가 ISO 가 아니다({key}): {value}")
        if parse_lot(str(entry["lot_text"])) is None:
            raise NewZoneError(f"{where}: 지번을 읽을 수 없다: {entry['lot_text']}")
        if entry.get("point_lot") and parse_lot(str(entry["point_lot"])) is None:
            raise NewZoneError(f"{where}: point_lot 지번을 읽을 수 없다: {entry['point_lot']}")
        if not is_primary_url(entry["source_url"]):
            raise NewZoneError(f"{where}: source_url 호스트가 go.kr 이 아니다")
        entries.append(entry)
    return entries


def _is_number(value: object) -> bool:
    """정수 또는 실수인지(bool 은 뺀다)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def load_drawn(path: Path, point_ids: set[str]) -> list[dict[str, Any]]:
    """data/drawn_boundaries.json 을 읽고 검사한다(위치도를 보고 그린 근사 경계). 파일이 없으면 빈 목록.

    Args:
        path: 그린 경계 파일.
        point_ids: 경계가 없는 점 구역 id. 여기에 없는 id 는 그릴 수 없다.

    Returns:
        검사를 통과한 항목 목록(파일 순서). 각 항목에 그린 넓이 area_m2(정수 m²)가 붙는다.

    Raises:
        NewZoneError: 형식 · 범위 · 면적 규칙을 어겼을 때.
    """
    if not path.is_file():
        return []
    doc = _load_json(path)
    raw = doc.get("boundaries")
    if not isinstance(raw, list):
        raise NewZoneError(f"{path.name}: boundaries 목록이 없다")
    seen: set[str] = set()
    entries: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise NewZoneError(f"{path.name}: 항목이 객체가 아니다")
        zid = entry.get("id")
        where = f"{path.name} · {zid}"
        if not isinstance(zid, str) or zid not in point_ids:
            raise NewZoneError(f"{where}: 경계가 없는 점 구역이 아니다(없는 id 이거나 경계가 이미 있다)")
        if zid in seen:
            raise NewZoneError(f"{where}: id 가 중복이다")
        seen.add(zid)
        for key in ("source_note", "method"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise NewZoneError(f"{where}: {key} 이 비어 있다")
        if not _iso_ok(entry.get("drawn_on")):
            raise NewZoneError(f"{where}: drawn_on 이 ISO 날짜가 아니다")
        source_url = entry.get("source_url")
        parsed = urlparse(source_url) if isinstance(source_url, str) else None
        if parsed is None or parsed.scheme != "https" or not parsed.netloc:
            raise NewZoneError(f"{where}: source_url 이 https 주소가 아니다")
        ring = entry.get("ring")
        if not isinstance(ring, list) or len(ring) < 4:
            raise NewZoneError(f"{where}: ring 은 점 4개 이상이어야 한다")
        for pt in ring:
            if not (isinstance(pt, list) and len(pt) == 2 and all(_is_number(v) for v in pt)):
                raise NewZoneError(f"{where}: ring 의 점이 [lng, lat] 형식이 아니다: {pt}")
            lng, lat = float(pt[0]), float(pt[1])
            if not (DRAWN_LNG_RANGE[0] <= lng <= DRAWN_LNG_RANGE[1]) or not (
                DRAWN_LAT_RANGE[0] <= lat <= DRAWN_LAT_RANGE[1]
            ):
                raise NewZoneError(f"{where}: ring 의 점이 서울 범위 밖이다: {pt}")
        if ring[0] != ring[-1]:
            raise NewZoneError(f"{where}: ring 이 닫혀 있지 않다(첫 점과 끝 점이 같아야 한다)")
        area = _area_wgs([[(float(x), float(y)) for x, y in ring]])
        if area <= 0.0:
            raise NewZoneError(f"{where}: ring 넓이가 0 이다")
        official = entry.get("area_official_m2")
        if official is not None:
            if not _is_number(official) or official <= 0:
                raise NewZoneError(f"{where}: area_official_m2 가 양수가 아니다: {official}")
            if abs(area - official) / official > DRAWN_AREA_TOL:
                raise NewZoneError(
                    f"{where}: 그린 넓이 {area:.0f}㎡ 가 공식 넓이 {official:.0f}㎡ 와 10% 넘게 다르다"
                )
        entries.append({**entry, "area_m2": round(area)})
    return entries


def apply_drawn(docs: Sequence[dict[str, Any]], entries: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """그린 경계를 구역 문서에 붙이고 geojson 도형 목록을 만든다.

    구역 문서는 geo 를 "drawn" 으로 바꾸고 drawn 메타를 단다.
    중심(center)은 경계 안이면 그대로 두고, 밖이면 경계 중심으로 옮긴다.

    Args:
        docs: 구역 문서 목록(제자리에서 고친다).
        entries: load_drawn 이 준 항목.

    Returns:
        그린 구역의 geojson Feature 목록.
    """
    doc_by_id = {str(d["id"]): d for d in docs}
    features: list[dict[str, Any]] = []
    for de in entries:
        zdoc = doc_by_id[de["id"]]
        ring = [(float(x), float(y)) for x, y in de["ring"]]
        center = zdoc.get("center")
        # 대표 지번 점이 그린 경계 밖이면(대략 위치 등) 표식이 경계와 떨어져 보이므로
        # 경계 중심으로 옮긴다 (T9-3)
        if not center or not contains([ring], float(center["lng"]), float(center["lat"])):
            zdoc["center"] = _round_point(*centroid([ring]))
        zdoc["geo"] = "drawn"
        zdoc["drawn"] = {
            "source_url": de["source_url"],
            "source_note": de["source_note"],
            "method": de["method"],
            "drawn_on": de["drawn_on"],
            "area_m2": de["area_m2"],
            "area_official_m2": de.get("area_official_m2"),
        }
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [_close(de["ring"])]},
                "properties": {"id": de["id"]},
            }
        )
    return features


def apply_live(docs: Sequence[dict[str, Any]], entries: Sequence[dict[str, Any]]) -> dict[str, Polygon]:
    """서울플랜+ 공식 경계(D33)를 점 구역에 붙인다.

    구역 문서는 geo 를 "boundary" 로, 중심을 도형 중심으로 바꾸고 live_boundary 메타를 단다.

    Args:
        docs: 구역 문서 목록(제자리에서 고친다).
        entries: load_live 가 준 항목.

    Returns:
        구역 id → 도형(geojson 단순화 · 겹침 계산에 기존 경계와 같이 쓴다).
    """
    doc_by_id = {str(d["id"]): d for d in docs}
    polys: dict[str, Polygon] = {}
    for le in entries:
        zdoc = doc_by_id[le["id"]]
        rings = tuple(tuple((float(x), float(y)) for x, y in r) for r in le["rings"])
        poly = Polygon(
            pid=str(le["present_sn"]),
            name=str(le["name_official"]),
            sgg_code=str(le["present_sn"])[:5],
            kind=str(zdoc.get("kind", "")),
            sclas="",
            propel="",
            stage=str(zdoc.get("stage", "")),
            created=str(le["fetched_on"]),
            area_m2=float(le["area_official_m2"]),
            rings=rings,
        )
        center, geo = _center_of(poly, None)
        zdoc["center"] = center
        zdoc["geo"] = geo
        zdoc["live_boundary"] = {
            "present_sn": le["present_sn"],
            "name_official": le["name_official"],
            "area_official_m2": le["area_official_m2"],
            "fetched_on": le["fetched_on"],
            "source_url": le["source_url"],
        }
        polys[le["id"]] = poly
    return polys


def new_zone_doc(entry: Mapping[str, Any], checked_on: str, geocoder: Geocoder | None) -> dict[str, Any]:
    """새 구역 한 개를 zones.json 항목으로 바꾼다(지번 좌표, 경계 없음).

    Args:
        entry: load_new_zones 가 돌려준 항목.
        checked_on: 새 구역 파일의 확인 날짜.
        geocoder: 지번 지오코더(없으면 좌표 없음).

    Returns:
        구역 문서. geo 는 "building"(건물 좌표) · "approx"(동 중심) · "none".
    """
    # 좌표는 point_lot(대표 지번에 건물 좌표가 없을 때 고른 이웃 필지)이 있으면 그것으로 찍는다
    lot = parse_lot(str(entry.get("point_lot") or entry["lot_text"]))
    point = geocoder(str(entry["sgg"]), lot) if geocoder is not None and lot is not None else None
    if point is None:
        center, geo = None, "none"
    else:
        center = _round_point(point.lng, point.lat)
        geo = "building" if point.geo == "building" else "approx"
    return {
        "id": entry["id"],
        "source": "new",
        "name": entry["name"],
        "sgg": entry["sgg"],
        "kind": entry["kind"],
        "stage": entry["stage"],
        "dates": dict(entry["dates"]),
        "households": None,
        "households_sale": None,
        "households_rental": None,
        "existing_households": None,
        "public": False,
        "promo": False,
        "biz_type": entry.get("biz_type"),
        "lot_text": entry["lot_text"],
        "road_text": None,
        "pid": None,
        "match": None,
        "boundary_stage": None,
        "stage_gap": False,
        "center": center,
        "geo": geo,
        "new_zone": {
            "notice": entry["notice"],
            "source_url": entry["source_url"],
            "checked_on": checked_on,
            "basis": entry.get("basis", "release"),
        },
    }


def find_zone_overlaps(
    point: tuple[float, float], zone_rings: Sequence[tuple[str, Sequence[Ring]]]
) -> list[str]:
    """점(lng, lat)이 든 기존 구역 id 목록. 경계가 있는 구역만 넣는다.

    Args:
        point: 경도 · 위도.
        zone_rings: (구역 id, 고리 목록) 목록.

    Returns:
        점이 안에 든 구역 id 들(입력 순서).
    """
    lng, lat = point
    return [zid for zid, rings in zone_rings if contains(rings, lng, lat)]


def _excel_doc(
    zone: Zone, pid: str | None, method: str | None, poly: Polygon | None, point: Point | None
) -> dict[str, Any]:
    """엑셀 구역 한 개를 zones.json 항목으로 바꾼다(linked 는 나중에 채운다)."""
    center, geo = _center_of(poly, point)
    bstage = poly.stage if poly is not None else None
    return {
        "id": f"x{zone.code}",
        "source": "status",
        "name": zone.name,
        "sgg": zone.sgg,
        "kind": zone.kind,
        "stage": zone.stage,
        "dates": zone.dates,
        "households": zone.households,
        "households_sale": zone.households_sale,
        "households_rental": zone.households_rental,
        "existing_households": zone.existing_households,
        "public": zone.public,
        "promo": zone.promo,
        "biz_type": zone.biz_type,
        "lot_text": zone.lot_text,
        "road_text": zone.road_text,
        "pid": pid,
        "match": method,
        "boundary_stage": bstage,
        "stage_gap": _stage_gap(zone.stage, bstage),
        "center": center,
        "geo": geo,
    }


def small_zone_doc(poly: Polygon) -> dict[str, Any]:
    """소규모 정비 도형 하나의 구역 문서(small_zones.json 항목).

    Args:
        poly: select_small 이 준 도형(kind 는 "small").

    Returns:
        구역 문서. 중심은 대형 구역과 같은 규칙(도형 중심, 소수 6자리)으로 잡는다.
    """
    center, geo = _center_of(poly, None)
    return {
        "id": f"{SMALL_ID_PREFIX}{poly.pid}",
        "pid": poly.pid,
        "name": poly.name,
        "sgg": None if poly.sgg_code == CITY_WIDE_SGG else SGG_CODES.get(poly.sgg_code),
        "kind": "small",
        "small_type": poly.small_type,
        "stage": poly.stage,
        "center": center,
        "geo": geo,
        "created": poly.created,
    }


def build_small_files(
    kept: Sequence[Polygon], boundary_version: str
) -> tuple[dict[str, Any], str, dict[str, Any], str]:
    """소규모 정비 도형(완료 제외된 목록)으로 small_zones.json · small_zones.geojson 을 만든다.

    Args:
        kept: 산출에 넣을 소규모 도형.
        boundary_version: 경계 자료 버전(zones.json 과 같은 값).

    Returns:
        (small_zones 문서, 본문, geojson 문서, 본문). 구역은 id 순, 도형은 대형 구역과 같은 단순화를 거친다.
    """
    docs = sorted((small_zone_doc(p) for p in kept), key=lambda d: str(d["id"]))
    zones_doc: dict[str, Any] = {"boundary_version": boundary_version, "count": len(docs), "zones": docs}
    features: list[dict[str, Any]] = []
    for poly in sorted(kept, key=lambda p: f"{SMALL_ID_PREFIX}{p.pid}"):
        geometry = polygon_geometry(simplify_rings(poly.rings, tolerance_m=SIMPLIFY_M))
        features.append(
            {"type": "Feature", "geometry": geometry, "properties": {"id": f"{SMALL_ID_PREFIX}{poly.pid}"}}
        )
    geo_doc: dict[str, Any] = {"type": "FeatureCollection", "features": features}
    geo_text = json.dumps(geo_doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
    return zones_doc, dump_json(zones_doc), geo_doc, geo_text


def build_outputs(
    cache_dir: Path,
    link_threshold: float,
    aliases_path: Path = ALIASES_PATH,
    research_dir: Path = RESEARCH_DIR,
    new_zones_path: Path = NEW_ZONES_PATH,
    drawn_path: Path = DRAWN_PATH,
    live_path: Path = LIVE_PATH,
) -> Outputs:
    """캐시 원본으로 세 파일의 내용을 만든다(쓰지 않는다).

    Args:
        cache_dir: 원본 캐시 폴더(versions.json 이 있어야 한다).
        link_threshold: 신통·모아타운 ↔ 재개발 연결 기준 겹침 비율.
        aliases_path: 수동 맞춤 파일.
        research_dir: 연구 폴더(verify-*.json · news-*.md · youtube-*.json).
        new_zones_path: 새 구역 파일(F24).
        drawn_path: 점 구역에 그린 근사 경계 파일(없으면 그린 경계 없음).
        live_path: 점 구역에 붙일 서울플랜+ 공식 경계 파일(D33, 없으면 없음).

    Returns:
        Outputs.

    Raises:
        NewZoneError: 새 구역 입력이 규칙에 맞지 않을 때.
    """
    versions = _load_json(cache_dir / VERSIONS_FILE)
    status_path = cache_dir / str(versions["status"]["file"])
    boundary_path = cache_dir / str(versions["boundary"]["file"])
    boundary_version = str(versions["boundary"]["name"])

    sheet = read_sheet(status_path)
    as_of = parse_as_of(sheet.name)
    zones = parse_zones(sheet)
    excel_rows = len({r for (r, _c) in sheet.cells if r >= DATA_FIRST_ROW})

    records, _codebook, _prj = load_bundle(boundary_path)
    polygons = select_scope(records)
    poly_by_pid = {p.pid: p for p in polygons}
    created = [p.created for p in polygons if p.created]
    aliases = _load_json(aliases_path)["aliases"]
    geocoder: Geocoder | None
    geocoder, month = make_geocoder()

    result = match_zones(zones, polygons, aliases, geocoder)
    overlaps = link_overlaps(polygons, link_threshold)

    matched_pids = set(result.pid_by_code.values())
    code_by_pid = {pid: code for code, pid in result.pid_by_code.items()}
    kept = [p for p in polygons if p.pid not in matched_pids and p.kind in (*TARGET_KINDS, *LINK_KINDS)]
    kept = [p for p in kept if p.stage != "completed"]
    excluded = [
        p
        for p in polygons
        if p.pid not in matched_pids and p.stage == "completed" and p.kind in (*TARGET_KINDS, *LINK_KINDS)
    ]
    kept_pids = {p.pid for p in kept}

    def zone_id_for(pid: str) -> str | None:
        """도형 pid → 구역 id(엑셀 맞춤이면 x{code}, 경계만 구역이면 b{pid}, 제외면 None)."""
        if pid in code_by_pid:
            return f"x{code_by_pid[pid]}"
        if pid in kept_pids:
            return f"b{pid}"
        return None

    # F5(2026-12-04 사용자 결정): 재개발 · 재건축과 겹치는 신속통합기획 도형은 따로 그리지 않고
    # 상대 구역 하나로 합친다 — 상대 구역에 sintong 표식(pid · 단계)만 남긴다.
    links: dict[str, set[str]] = {}
    sintong_of: dict[str, list[dict[str, str]]] = {}
    merged: dict[str, list[str]] = {}
    for row in overlaps:
        if not row["linked"]:
            continue
        a = zone_id_for(row["pid"])
        b = zone_id_for(row["other_pid"])
        if a is None or b is None or a == b:
            continue
        if row["kind"] == "sintong" and a == f"b{row['pid']}":
            sintong_of.setdefault(b, []).append({"pid": row["pid"], "stage": poly_by_pid[row["pid"]].stage})
            merged.setdefault(row["pid"], []).append(b)
            continue
        links.setdefault(a, set()).add(b)
        links.setdefault(b, set()).add(a)
    for code, own_pid in result.pid_by_code.items():
        own = poly_by_pid[own_pid]
        if own.kind == "sintong":
            sintong_of.setdefault(f"x{code}", []).append({"pid": own_pid, "stage": own.stage})
    kept = [p for p in kept if p.pid not in merged]

    docs: list[dict[str, Any]] = []
    geo_sources: dict[str, tuple[str, Polygon]] = {}
    for zone in sorted(zones, key=lambda z: z.code):
        pid = result.pid_by_code.get(zone.code)
        poly = poly_by_pid.get(pid) if pid is not None else None
        method = result.method_by_code.get(zone.code)
        doc = _excel_doc(zone, pid, method, poly, result.point_by_code.get(zone.code))
        docs.append(doc)
        if poly is not None:
            geo_sources[doc["id"]] = (doc["id"], poly)

    for poly in sorted(kept, key=lambda p: p.pid):
        center, geo = _center_of(poly, None)
        zid = f"b{poly.pid}"
        docs.append(
            {
                "id": zid,
                "source": "boundary",
                "name": poly.name,
                "sgg": None if poly.sgg_code == CITY_WIDE_SGG else SGG_CODES.get(poly.sgg_code),
                "kind": poly.kind,
                "stage": poly.stage,
                "pid": poly.pid,
                "center": center,
                "geo": geo,
            }
        )
        geo_sources[zid] = (zid, poly)

    # F24 새 구역(D17): 지번 좌표만 가진 점 구역. 경계가 있는 기존 구역 안에 들면 겹침으로 알린다.
    new_entries = load_new_zones(new_zones_path, {str(d["id"]) for d in docs})
    checked_on = str(_load_json(new_zones_path)["checked_on"]) if new_entries else ""
    new_docs = [new_zone_doc(e, checked_on, geocoder) for e in new_entries]
    new_overlaps: list[dict[str, Any]] = []
    existing_rings = [(zid, poly.rings) for zid, (_, poly) in geo_sources.items()]
    for nd in new_docs:
        if nd["center"] is None:
            continue
        point = (nd["center"]["lng"], nd["center"]["lat"])
        for hit in find_zone_overlaps(point, existing_rings):
            new_overlaps.append({"new_id": nd["id"], "name": nd["name"], "zone_id": hit})
    docs.extend(new_docs)

    # 공식 경계(D33): 반기 경계 자료 뒤에 생긴 점 구역에 서울플랜+ 지도 도형을 붙인다.
    point_ids = {str(d["id"]) for d in docs if d["id"] not in geo_sources}
    live_entries = load_live(live_path, point_ids)
    for zid, poly in apply_live(docs, live_entries).items():
        geo_sources[zid] = (zid, poly)

    # 그린 경계: 그래도 경계 없는 점 구역(새 구역 · 경계 못 찾은 엑셀 구역)에 근사 도형을 붙인다.
    # 중심은 경계 안이면 그대로 두고, 밖이면 경계 중심으로 옮긴다(apply_drawn).
    point_ids = {str(d["id"]) for d in docs if d["id"] not in geo_sources}
    drawn_entries = load_drawn(drawn_path, point_ids)
    drawn_features = apply_drawn(docs, drawn_entries)

    for doc in docs:
        doc["linked"] = sorted(links.get(doc["id"], set()))
        doc["sintong"] = sorted(sintong_of.get(doc["id"], []), key=lambda e: e["pid"])
    docs.sort(key=lambda d: str(d["id"]))

    # 팩트체크 반영: 확인된 단계 갱신(update) · 확인된 준공은 구역에서 뺀다(D13).
    verify_records = load_records(research_dir, {str(d["id"]) for d in docs}, set(KNOWN_STAGES))
    verify_report = apply_updates(docs, verify_records, as_of.isoformat())
    kept_ids = {d["id"] for d in docs}
    for doc in docs:
        doc["linked"] = [x for x in doc["linked"] if x in kept_ids]
    geo_sources = {k: v for k, v in geo_sources.items() if k in kept_ids}
    items_doc, items_report = build_items(research_dir, docs, verify_records)
    items_text = dump_json(items_doc)

    zones_doc: dict[str, Any] = {
        "official_as_of": as_of.isoformat(),
        "boundary_version": boundary_version,
        "boundary_created_max": max(created) if created else None,
        "geocoder_month": month,
        "count": len(docs),
        "zones": docs,
    }
    zones_text = dump_json(zones_doc)

    features: list[dict[str, Any]] = []
    for zid, poly in sorted(geo_sources.values(), key=lambda t: t[0]):
        geometry = polygon_geometry(simplify_rings(poly.rings, tolerance_m=SIMPLIFY_M))
        features.append({"type": "Feature", "geometry": geometry, "properties": {"id": zid}})
    features.extend(drawn_features)
    features.sort(key=lambda f: str(f["properties"]["id"]))
    geojson_doc: dict[str, Any] = {"type": "FeatureCollection", "features": features}
    geojson_text = json.dumps(geojson_doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"

    small_all = select_small(records)
    small_excluded = [p for p in small_all if p.stage == "completed"]
    small_kept = [p for p in small_all if p.stage != "completed"]
    small_doc, small_text, small_geo_doc, small_geo_text = build_small_files(small_kept, boundary_version)

    report = _report(
        zones_doc,
        excel_rows,
        polygons,
        result,
        overlaps,
        excluded,
        merged,
        as_of.isoformat(),
        boundary_version,
        poly_by_pid,
    )
    report["verify"] = verify_report
    report["items"] = items_report
    report["counts"]["new_zones"] = len(new_docs)
    report["counts"]["new_zone_geo"] = dict(Counter(d["geo"] for d in new_docs))
    report["counts"]["drawn"] = len(drawn_entries)
    report["counts"]["live_boundary"] = len(live_entries)
    report["new_zone_overlaps"] = new_overlaps
    report["counts"]["small"] = {
        "kept": len(small_kept),
        "completed_excluded": len(small_excluded),
        "by_type": dict(Counter(p.small_type for p in small_kept)),
    }
    report_text = dump_json(report)
    return Outputs(
        zones_doc=zones_doc,
        zones_text=zones_text,
        geojson_doc=geojson_doc,
        geojson_text=geojson_text,
        report=report,
        report_text=report_text,
        excel_rows=excel_rows,
        items_doc=items_doc,
        items_text=items_text,
        small_zones_doc=small_doc,
        small_zones_text=small_text,
        small_geojson_doc=small_geo_doc,
        small_geojson_text=small_geo_text,
    )


def _report(
    zones_doc: dict[str, Any],
    excel_rows: int,
    polygons: Sequence[Polygon],
    result: Any,
    overlaps: list[dict[str, Any]],
    excluded: Sequence[Polygon],
    merged: Mapping[str, list[str]],
    as_of: str,
    boundary_version: str,
    poly_by_pid: Mapping[str, Polygon],
) -> dict[str, Any]:
    """빌드 보고서 문서(수 · 맞춤 실패 · 충돌 · 겹침 · 제외 · 단계 지연)."""
    docs: list[dict[str, Any]] = zones_doc["zones"]
    excel_docs = [d for d in docs if d["source"] == "status"]
    boundary_docs = [d for d in docs if d["source"] == "boundary"]
    gap_docs = [d for d in excel_docs if d["stage_gap"]]
    counts: dict[str, Any] = {
        "excel_zones": len(excel_docs),
        "excel_rows": excel_rows,
        "boundary_scope": dict(Counter(p.kind for p in polygons)),
        "matched": dict(Counter(d["match"] for d in excel_docs if d["match"])),
        "matched_total": sum(1 for d in excel_docs if d["pid"] is not None),
        "unmatched": dict(Counter(u["reason"] for u in result.unmatched)),
        "boundary_only": dict(Counter(d["kind"] for d in boundary_docs)),
        "geo": dict(Counter(d["geo"] for d in docs)),
        "stage_gap": len(gap_docs),
        "excluded_completed": len(excluded),
        "conflicts": len(result.conflicts),
        "merged_sintong": len(merged),
    }
    return {
        "official_as_of": as_of,
        "boundary_version": boundary_version,
        "counts": counts,
        "unmatched": result.unmatched,
        "conflicts": result.conflicts,
        "overlaps": overlaps,
        "excluded_completed": [
            {"pid": p.pid, "name": p.name, "sgg": SGG_CODES.get(p.sgg_code)}
            for p in sorted(excluded, key=lambda p: p.pid)
        ],
        "merged_sintong": [
            {"pid": pid, "name": poly_by_pid[pid].name, "into": sorted(into)}
            for pid, into in sorted(merged.items())
        ],
        "stage_gap_zones": [
            {"id": d["id"], "name": d["name"], "stage": d["stage"], "boundary_stage": d["boundary_stage"]}
            for d in gap_docs
        ],
    }


def check_outputs(outputs: Outputs, out_dir: Path) -> list[str]:
    """--check 항목을 검사한다. 실패 설명 목록을 돌려준다(빈 목록이면 통과).

    Args:
        outputs: build_outputs 결과.
        out_dir: 저장된 파일이 있는 폴더.

    Returns:
        실패 메시지 목록.
    """
    failures: list[str] = []
    docs: list[dict[str, Any]] = outputs.zones_doc["zones"]
    excel_docs = [d for d in docs if d["source"] == "status"]

    # ① 엑셀 구역 수 == 엑셀 행 수
    # 확인된 준공으로 빠진 구역(verify 보고서)은 더한다(D13).
    removed = len(outputs.report.get("verify", {}).get("completed_confirmed", []))
    if len(excel_docs) + removed != outputs.excel_rows:
        failures.append(
            f"① 엑셀 구역 수 {len(excel_docs)} + 준공 제외 {removed} != 엑셀 행 수 {outputs.excel_rows}"
        )
    # ② 중심 좌표가 서울 범위 안
    for d in docs:
        c = d["center"]
        if c is None:
            continue
        if not (LAT_RANGE[0] <= c["lat"] <= LAT_RANGE[1] and LNG_RANGE[0] <= c["lng"] <= LNG_RANGE[1]):
            failures.append(f"② {d['id']} 좌표가 서울 범위 밖: {c}")
    # ③ 단계 값이 알려진 것
    for d in docs:
        known = STAGES if d["source"] == "status" else KNOWN_STAGES
        if d["stage"] not in known:
            failures.append(f"③ {d['id']} stage 알 수 없음: {d['stage']}")
    # ④ id 중복 없음
    for zid, n in sorted(Counter(d["id"] for d in docs).items()):
        if n > 1:
            failures.append(f"④ id 중복: {zid} ({n}개)")
    # ⑤ 지금 만들면 저장된 파일과 바이트가 같다(재현)
    for name, text in (
        (ZONES_NAME, outputs.zones_text),
        (GEOJSON_NAME, outputs.geojson_text),
        (REPORT_NAME, outputs.report_text),
    ):
        path = out_dir / name
        if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
            failures.append(f"⑤ {name} 재현 안 됨 (파일 없음 또는 내용 다름)")
    # ⑥ geojson 의 id 가 모두 zones.json 에 있다
    ids = {d["id"] for d in docs}
    for feat in outputs.geojson_doc["features"]:
        fid = feat["properties"]["id"]
        if fid not in ids:
            failures.append(f"⑥ geojson id 가 zones.json 에 없음: {fid}")
    # ⑦ 두 파일 합 ≤ 3MB
    total = len(outputs.zones_text.encode("utf-8")) + len(outputs.geojson_text.encode("utf-8"))
    if total > SIZE_LIMIT_BYTES:
        failures.append(f"⑦ 두 파일 합 {total} 바이트 > {SIZE_LIMIT_BYTES}")
    if outputs.items_text:
        # ⑧ items.json 재현(항목 문서를 만든 결과에만 검사한다)
        path = out_dir / ITEMS_NAME
        if not path.is_file() or path.read_bytes() != outputs.items_text.encode("utf-8"):
            failures.append(f"⑧ {ITEMS_NAME} 재현 안 됨 (파일 없음 또는 내용 다름)")
    items = outputs.items_doc.get("items", [])
    # ⑨ 모든 항목의 zone_id 가 zones.json 에 있다
    for item in items:
        if item["zone_id"] not in ids:
            failures.append(f"⑨ 항목 {item['id']} 의 zone_id 가 zones.json 에 없음: {item['zone_id']}")
    # ⑩ 확인된 항목은 1차 출처가 go.kr 이다
    for item in items:
        if item["verdict"] == "confirmed" and not is_primary_url(item["primary_url"]):
            failures.append(f"⑩ 확인된 항목 {item['id']} 의 1차 출처가 go.kr 이 아니다")
    # ⑪ 소식 주소는 허용 도메인이다
    for item in items:
        if item["type"] == "news" and not host_allowed(item["url"]):
            failures.append(f"⑪ 소식 항목 {item['id']} 의 주소가 허용 도메인 밖이다")
    # ⑭~⑯ 소규모 정비 파일: 재현 · geojson id 가 small_zones.json 에 있다 · id 규칙(s 접두, 중복·겹침 없음)
    small_docs: list[dict[str, Any]] = outputs.small_zones_doc.get("zones", [])
    small_ids = {str(d["id"]) for d in small_docs}
    if outputs.small_zones_text:
        for name, text in (
            (SMALL_ZONES_NAME, outputs.small_zones_text),
            (SMALL_GEOJSON_NAME, outputs.small_geojson_text),
        ):
            path = out_dir / name
            if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
                failures.append(f"⑭ {name} 재현 안 됨 (파일 없음 또는 내용 다름)")
    for feat in outputs.small_geojson_doc.get("features", []):
        fid = feat["properties"]["id"]
        if fid not in small_ids:
            failures.append(f"⑮ small_zones.geojson 의 id 가 small_zones.json 에 없음: {fid}")
    for sid, n in sorted(Counter(str(d["id"]) for d in small_docs).items()):
        if n > 1:
            failures.append(f"⑯ 소규모 id 중복: {sid} ({n}개)")
    for sid in sorted(small_ids):
        if not sid.startswith(SMALL_ID_PREFIX):
            failures.append(f"⑯ 소규모 id 는 {SMALL_ID_PREFIX} 로 시작해야 한다: {sid}")
        if sid in ids:
            failures.append(f"⑯ 소규모 id 가 구역 id 와 겹친다: {sid}")
    # ⑬ 새 구역(F24): 수가 보고서와 같고, 모두 출처 · 확인 날짜를 가진다
    new_docs = [d for d in docs if d["source"] == "new"]
    expected_new = outputs.report.get("counts", {}).get("new_zones", 0)
    if len(new_docs) != expected_new:
        failures.append(f"⑬ 새 구역 수 {len(new_docs)} != 보고서 {expected_new}")
    for d in new_docs:
        meta = d.get("new_zone") or {}
        if not is_primary_url(meta.get("source_url")) or not meta.get("checked_on"):
            failures.append(f"⑬ 새 구역 {d['id']} 의 출처 또는 확인 날짜가 없다")
    # ⑰ 그린 경계(geo=drawn)인 구역마다 geojson 에 도형이 있다
    geo_ids = {feat["properties"]["id"] for feat in outputs.geojson_doc["features"]}
    for d in docs:
        if d.get("geo") == "drawn" and d["id"] not in geo_ids:
            failures.append(f"⑰ 그린 경계 구역 {d['id']} 의 도형이 zones.geojson 에 없다")
    # ⑫ 실거래 색인(trades_index.json)의 구역 id 가 모두 zones.json 에 있고, 구역 파일마다 색인에 있다
    index_path = out_dir / "trades_index.json"
    if index_path.is_file():
        trade_zones = json.loads(index_path.read_text(encoding="utf-8"))["zones"]
        for zid in trade_zones:
            if zid not in ids and zid not in small_ids:
                failures.append(f"⑫ 실거래 구역 id 가 zones.json · small_zones.json 에 없음: {zid}")
        trade_dir = out_dir / "trades"
        for zone_file in sorted(trade_dir.glob("*.json")) if trade_dir.is_dir() else []:
            if zone_file.stem not in trade_zones:
                failures.append(f"⑫ 실거래 구역 파일이 색인에 없음: {zone_file.name}")
    return failures


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m pipeline.build` 진입점.

    Args:
        argv: 명령행 인자. None 이면 sys.argv 를 쓴다.

    Returns:
        종료 코드(--check 실패 시 1).
    """
    parser = argparse.ArgumentParser(description="정비구역 맞춤 · 데이터 빌드")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE, help="원본 캐시 폴더")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="출력 폴더")
    parser.add_argument("--link-threshold", type=float, default=0.5, help="연결 기준 겹침 비율")
    parser.add_argument(
        "--research", type=Path, default=RESEARCH_DIR, help="연구 폴더(검증 기록 · 소식 · 영상)"
    )
    parser.add_argument("--check", action="store_true", help="쓰지 않고 검사만 한다")
    parser.add_argument(
        "--allow-no-geocoder", action="store_true", help="주소 색인 없이 돌린다(맞춤 · 좌표가 달라진다)"
    )
    args = parser.parse_args(argv)

    try:
        outputs = build_outputs(args.cache, args.link_threshold, research_dir=args.research)
    except (NewZoneError, LiveError) as exc:
        print(f"[data] 새 구역 · 경계 입력이 규칙에 맞지 않다 — 멈춘다: {exc}")
        return 2
    if outputs.zones_doc["geocoder_month"] is None and not args.allow_no_geocoder:
        # 색인이 없으면 지번 맞춤 · 11000 도형 확인 · 점 좌표가 빠져 결과가 조용히 달라진다.
        print(
            f"[data] 주소 색인을 못 읽음({DEFAULT_INDEX_PATH}, 코드 {ONBID_DIR}) — "
            "결과가 달라지므로 멈춘다. 일부러 그렇게 하려면 --allow-no-geocoder"
        )
        return 2
    counts = outputs.report["counts"]
    summary = (
        f"구역 {len(outputs.zones_doc['zones'])} (엑셀 맞춤 {counts['matched_total']} · "
        f"경계만 {sum(counts['boundary_only'].values())} · 제외 {counts['excluded_completed']} · "
        f"새 구역 {counts['new_zones']} · 소규모 {counts['small']['kept']}"
        f"(완료 제외 {counts['small']['completed_excluded']}))"
    )
    if args.check:
        failures = check_outputs(outputs, args.out)
        if failures:
            print(f"[data] 검사 실패 {len(failures)}건")
            for line in failures:
                print(f"  - {line}")
            return 1
        print(f"데이터 검사 통과 · {summary}")
        return 0

    texts = {
        ZONES_NAME: outputs.zones_text,
        GEOJSON_NAME: outputs.geojson_text,
        REPORT_NAME: outputs.report_text,
        ITEMS_NAME: outputs.items_text,
        SMALL_ZONES_NAME: outputs.small_zones_text,
        SMALL_GEOJSON_NAME: outputs.small_geojson_text,
    }
    changed = [name for name, text in texts.items() if write_if_changed(args.out / name, text)]
    state = "갱신: " + ", ".join(changed) if changed else "내용 같음(다시 쓰지 않음)"
    print(f"{summary} -> {args.out} · {state}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
