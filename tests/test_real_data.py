"""실제 추진현황 엑셀로 하는 통합 테스트. 원본 파일이 없으면 건너뛴다(저장소에 원본을 두지 않는다)."""

from __future__ import annotations

import datetime
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from pipeline.boundary import centroid, contains, scope_report, select_scope, simplify_rings
from pipeline.shp import load_bundle
from pipeline.xlsx import read_sheet
from pipeline.zones import Zone, dump_json, parse_as_of, parse_lot, parse_zones, zones_document

RAW_XLSX = Path.home() / ".cache" / "seoul-redev-progress" / "raw" / "redev_status_202606.xlsx"


@pytest.fixture(scope="module")
def zones() -> list[Zone]:
    if not RAW_XLSX.exists():
        pytest.skip(f"원본 없음: {RAW_XLSX}")
    return parse_zones(read_sheet(RAW_XLSX))


def test_real_zone_count_and_as_of(zones: list[Zone]) -> None:
    assert len(zones) == 496
    assert parse_as_of(read_sheet(RAW_XLSX).name) == datetime.date(2026, 6, 30)


def test_real_stage_counts(zones: list[Zone]) -> None:
    counts = Counter(z.stage for z in zones)
    assert counts == {
        "association": 124,
        "disposal": 75,
        "committee": 73,
        "project": 66,
        "construction": 62,
        "designated": 52,
        "design_review": 44,
    }


def test_real_kind_and_flags(zones: list[Zone]) -> None:
    kinds = Counter(z.kind for z in zones)
    assert kinds == {"redev": 302, "rebuild": 194}
    assert sum(1 for z in zones if z.public) == 35
    assert sum(1 for z in zones if z.promo) == 99


def test_real_known_zone_jongno(zones: list[Zone]) -> None:
    zone = next(z for z in zones if z.code == 1460)
    assert zone.sgg == "종로구"
    assert zone.name == "수송1-2"
    assert zone.stage == "design_review"
    assert zone.dates["zone_first"] == "2010-12-30"


def test_real_known_zone_hongje4(zones: list[Zone]) -> None:
    zone = next(z for z in zones if z.name == "홍제4" and z.sgg == "서대문구")
    assert zone.stage == "committee"
    assert zone.dates["zone_first"] == "2025-12-26"
    assert zone.dates["committee"] == "2025-12-19"
    assert zone.lot_text == "홍제동267-1"


def test_real_lot_parse_coverage(zones: list[Zone]) -> None:
    parsed = sum(1 for z in zones if parse_lot(z.lot_text) is not None)
    assert parsed >= 490


def test_real_dump_json_is_byte_stable(zones: list[Zone]) -> None:
    as_of = parse_as_of(read_sheet(RAW_XLSX).name)
    first = dump_json(zones_document(zones, as_of, RAW_XLSX.name))
    second = dump_json(zones_document(zones, as_of, RAW_XLSX.name))
    assert first == second


# ---------------------------------------------------------------- 서울플랜+ 경계 자료 (T2 통합)

BOUNDARY_ZIP = Path.home() / ".cache" / "seoul-redev-progress" / "raw" / "boundary_20260910.zip"
ZONES_JSON = Path(__file__).resolve().parent.parent / "data" / "zones_status.json"
ONBID_DIR = Path("/Users/sunchulkim/youtube_src/sudogwon-onbid")
ADDR_INDEX = Path.home() / ".cache" / "sudogwon-onbid" / "addr_index.sqlite"
# 자치구 코드(시군구 5자리) → 이름. 서울 25개 구.
SGG_NAMES: dict[str, str] = {
    "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구", "11215": "광진구",
    "11230": "동대문구", "11260": "중랑구", "11290": "성북구", "11305": "강북구", "11320": "도봉구",
    "11350": "노원구", "11380": "은평구", "11410": "서대문구", "11440": "마포구", "11470": "양천구",
    "11500": "강서구", "11530": "구로구", "11545": "금천구", "11560": "영등포구", "11590": "동작구",
    "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구", "11740": "강동구",
}
# 다른 사업군 코드(PP0802 역세권 장기전세 사전검토)가 붙은 재개발 도형 — 표에 「입안 중」으로 명시했다.
CROSS_FAMILY_PID: str = "11215UQ120PS202609020004"


@pytest.fixture(scope="module")
def boundary_records() -> list:
    if not BOUNDARY_ZIP.exists():
        pytest.skip(f"원본 없음: {BOUNDARY_ZIP}")
    records, _book, _prj = load_bundle(BOUNDARY_ZIP)
    return records


@pytest.fixture(scope="module")
def scope_polygons(boundary_records: list) -> list:
    return select_scope(boundary_records)


def test_real_boundary_record_and_scope_counts(boundary_records: list) -> None:
    assert len(boundary_records) == 2776
    report = scope_report(boundary_records)
    assert report["sintong"] == 231
    assert report["redev"] == 297
    assert report["rebuild"] == 198
    assert report["moatown"] == 107
    assert report["sintong"] + report["redev"] + report["rebuild"] + report["moatown"] == 833


def test_real_scope_cross_family_code_is_proposed(scope_polygons: list) -> None:
    """다른 사업군 코드가 붙은 도형도 명시한 단계로 실린다."""
    found = [p for p in scope_polygons if p.pid == CROSS_FAMILY_PID]
    assert len(found) == 1 and found[0].propel == "PP0802" and found[0].stage == "proposed"


def test_real_scope_polygons_centers_inside_seoul(scope_polygons: list) -> None:
    assert len(scope_polygons) == 833
    for poly in scope_polygons:
        lng, lat = centroid(poly.rings)
        assert 37.4 <= lat <= 37.7, poly.pid
        assert 126.76 <= lng <= 127.19, poly.pid


def test_real_geojson_size_after_simplify(scope_polygons: list) -> None:
    features = []
    for poly in scope_polygons:
        rings = simplify_rings(poly.rings, tolerance_m=5.0)
        features.append({
            "type": "Feature",
            "properties": {"pid": poly.pid, "kind": poly.kind, "stage": poly.stage},
            "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in r] for r in rings]},
        })
    collection = {"type": "FeatureCollection", "features": features}
    text = json.dumps(collection, ensure_ascii=False, separators=(",", ":"))
    assert len(text.encode("utf-8")) <= 600_000


def test_real_zone_lots_fall_inside_boundary_polygons(scope_polygons: list) -> None:
    """교차 검사: 구역 지번을 주소 색인으로 좌표화해 같은 이름 도형 안에 드는 비율 ≥ 0.90.

    M0 실측은 310건 중 292건(94.2%). 크게 다르면 테스트를 고치지 말고 보고한다.
    """
    from pipeline.zones import parse_lot

    if not ADDR_INDEX.exists():
        pytest.skip(f"주소 색인 없음: {ADDR_INDEX}")
    sys.path.insert(0, str(ONBID_DIR))
    try:
        from feed.addr_index import DEFAULT_INDEX_PATH, AddrIndex
        from feed.coords import utmk_to_wgs84
    except ImportError as exc:
        pytest.skip(f"sudogwon-onbid 모듈 없음: {exc}")

    zones = json.loads(ZONES_JSON.read_text(encoding="utf-8"))["zones"]
    by_key: dict[tuple[str, str], list] = {}
    for poly in scope_polygons:
        if poly.kind in ("redev", "rebuild"):
            by_key.setdefault((SGG_NAMES[poly.sgg_code], poly.name), []).append(poly)

    resolved = inside = 0
    with AddrIndex(DEFAULT_INDEX_PATH) as index:
        for zone in zones:
            if zone["kind"] not in ("redev", "rebuild"):
                continue
            cands = by_key.get((zone["sgg"], zone["name"]), [])
            if len(cands) != 1:
                continue
            lot = parse_lot(zone["lot_text"])
            if lot is None:
                continue
            xy = None
            for code in index.codes_for("서울특별시", zone["sgg"], lot.dong):
                xy = index.lot_building(code, lot.san, lot.bon, lot.bu)
                if xy is not None:
                    break
            if xy is None:
                continue
            lng, lat = utmk_to_wgs84(*xy)
            resolved += 1
            inside += int(contains(cands[0].rings, lng, lat))

    assert resolved >= 250
    assert inside / resolved >= 0.90
