"""구역 맞춤 결과를 data/ 의 JSON·GeoJSON·빌드 보고서로 만드는 빌드 모듈.

`python -m pipeline.build [--cache DIR] [--out DIR] [--link-threshold 0.5] [--check]`

- 원본은 캐시(versions.json)에서 찾는다. 맞춤 수동 입력은 data/aliases.json 에 둔다.
- 쓰기는 내용이 같으면 파일을 다시 쓰지 않는다(바이트 재현).
- --check 는 쓰지 않고 검사 항목만 본다(종료 코드 0 또는 1).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from pipeline.boundary import PROPEL_STAGE, Polygon, centroid, contains, select_scope, simplify_rings
from pipeline.fetch import DEFAULT_CACHE, VERSIONS_FILE
from pipeline.items import build_items, host_allowed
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
from pipeline.zones import DATA_FIRST_ROW, STAGES, Zone, dump_json, parse_as_of, parse_zones

ROOT: Final = Path(__file__).resolve().parent.parent
DEFAULT_OUT: Final = ROOT / "data"
ALIASES_PATH: Final = ROOT / "data" / "aliases.json"
ZONES_NAME: Final = "zones.json"
GEOJSON_NAME: Final = "zones.geojson"
REPORT_NAME: Final = "build_report.json"
ITEMS_NAME: Final = "items.json"
RESEARCH_DIR: Final = ROOT / "research"
SIMPLIFY_M: Final = 5.0
SIZE_LIMIT_BYTES: Final = 3 * 1024 * 1024
# 서울 범위(검사 ②). 위도 · 경도.
LAT_RANGE: Final = (37.40, 37.72)
LNG_RANGE: Final = (126.75, 127.20)
COORD_DIGITS: Final = 6
KNOWN_STAGES: Final = frozenset(STAGES) | frozenset(PROPEL_STAGE.values())
CITY_WIDE_SGG: Final = "11000"

Ring = Sequence[tuple[float, float]]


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


def build_outputs(
    cache_dir: Path,
    link_threshold: float,
    aliases_path: Path = ALIASES_PATH,
    research_dir: Path = RESEARCH_DIR,
) -> Outputs:
    """캐시 원본으로 세 파일의 내용을 만든다(쓰지 않는다).

    Args:
        cache_dir: 원본 캐시 폴더(versions.json 이 있어야 한다).
        link_threshold: 신통·모아타운 ↔ 재개발 연결 기준 겹침 비율.
        aliases_path: 수동 맞춤 파일.
        research_dir: 연구 폴더(verify-*.json · news-*.md · youtube-*.json).

    Returns:
        Outputs.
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
    geojson_doc: dict[str, Any] = {"type": "FeatureCollection", "features": features}
    geojson_text = json.dumps(geojson_doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"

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
    # ⑫ 실거래 색인(trades_index.json)의 구역 id 가 모두 zones.json 에 있고, 구역 파일마다 색인에 있다
    index_path = out_dir / "trades_index.json"
    if index_path.is_file():
        trade_zones = json.loads(index_path.read_text(encoding="utf-8"))["zones"]
        for zid in trade_zones:
            if zid not in ids:
                failures.append(f"⑫ 실거래 구역 id 가 zones.json 에 없음: {zid}")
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

    outputs = build_outputs(args.cache, args.link_threshold, research_dir=args.research)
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
        f"경계만 {sum(counts['boundary_only'].values())} · 제외 {counts['excluded_completed']})"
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
    }
    changed = [name for name, text in texts.items() if write_if_changed(args.out / name, text)]
    state = "갱신: " + ", ".join(changed) if changed else "내용 같음(다시 쓰지 않음)"
    print(f"{summary} -> {args.out} · {state}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
