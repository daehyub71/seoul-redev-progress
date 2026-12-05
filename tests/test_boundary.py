"""pipeline.boundary 테스트: 범위 선별 · 단계 매핑 · 넓이 · 중심 · 포함 · 겹침 · 단순화 · 거리."""

from __future__ import annotations

import json
import math

import pytest

from pipeline import boundary
from pipeline.boundary import (
    PROPEL_STAGE,
    SCOPE_SCLAS,
    BoundaryError,
    Polygon,
    centroid,
    contains,
    distance_m,
    overlap_ratio,
    scope_report,
    select_scope,
    simplify_rings,
)
from pipeline.shp import Record

BASE_X, BASE_Y = 200000.0, 450000.0  # EPSG:5174 서울 부근 (WGS84 약 126.99, 37.5)


def _square5174(x0: float, y0: float, size: float) -> tuple[tuple[float, float], ...]:
    """5174 평면 정사각형 고리(닫힘)."""
    return ((x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size), (x0, y0))


def _rec(
    pid: str,
    name: str,
    sclas: str,
    propel: str,
    rings: tuple[tuple[tuple[float, float], ...], ...],
    created: str = "20230115",
    sgg: str = "11410",
) -> Record:
    attrs = {
        "PRESENT_SN": pid,
        "DGM_NM": name,
        "SIGNGU_SE": sgg,
        "SCLAS_CL": sclas,
        "PROPEL_CD": propel,
        "CREATE_DAT": created,
    }
    return Record(attrs=attrs, rings=rings)


def _wgs_square(
    lng0: float, lat0: float, x_m: float, y_m: float, size_m: float
) -> list[list[tuple[float, float]]]:
    """WGS84 정사각형(미터 격자를 근사 도 단위로 바꾼 것). lng0/lat0 는 기준점."""
    kx = 111320.0 * math.cos(math.radians(lat0))
    ky = 110574.0

    def pt(dx: float, dy: float) -> tuple[float, float]:
        return (lng0 + (x_m + dx) / kx, lat0 + (y_m + dy) / ky)

    return [[pt(0, 0), pt(size_m, 0), pt(size_m, size_m), pt(0, size_m), pt(0, 0)]]


SQUARE_LL = [[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)]]
HOLED_LL = [
    [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)],
    [(2.0, 2.0), (2.0, 4.0), (4.0, 4.0), (4.0, 2.0), (2.0, 2.0)],
]


# ---------------------------------------------------------------- 포함 · 중심 · 넓이


def test_contains_square_inside_and_outside() -> None:
    assert contains(SQUARE_LL, 5.0, 5.0)
    assert not contains(SQUARE_LL, 15.0, 5.0)
    assert not contains(SQUARE_LL, -0.1, 5.0)


def test_contains_respects_hole() -> None:
    assert contains(HOLED_LL, 1.0, 1.0)
    assert not contains(HOLED_LL, 3.0, 3.0)  # 구멍 안
    assert contains(HOLED_LL, 5.0, 5.0)


def test_centroid_of_square_is_middle() -> None:
    lng, lat = centroid(SQUARE_LL)
    assert lng == pytest.approx(5.0, abs=1e-6)
    assert lat == pytest.approx(5.0, abs=1e-6)


def test_centroid_uses_largest_outer_ring() -> None:
    small = [[(100.0, 100.0), (100.001, 100.0), (100.001, 100.001), (100.0, 100.001), (100.0, 100.0)]]
    lng, lat = centroid(SQUARE_LL + small)
    assert lng == pytest.approx(5.0, abs=1e-6)
    assert lat == pytest.approx(5.0, abs=1e-6)


def test_select_scope_area_is_outer_minus_hole() -> None:
    rec = _rec(
        "A1",
        "구멍구역",
        "BZ103",
        "PP0206",
        # 구멍은 바깥 고리와 반대 방향(SHP 관례)으로 감는다
        (_square5174(BASE_X, BASE_Y, 100.0), tuple(reversed(_square5174(BASE_X + 40, BASE_Y + 40, 20.0)))),
    )
    poly = select_scope([rec])[0]
    assert poly.area_m2 == pytest.approx(9600.0, rel=1e-9)


# ---------------------------------------------------------------- 단순화


def test_simplify_removes_collinear_point() -> None:
    ring = [
        (127.0, 37.5),
        (127.0005, 37.5),
        (127.001, 37.5),
        (127.001, 37.501),
        (127.0, 37.501),
        (127.0, 37.5),
    ]
    out = simplify_rings([ring])[0]
    assert (127.0005, 37.5) not in out
    assert out[0] == out[-1]
    assert len(out) == 5


def test_simplify_keeps_original_when_under_four_points() -> None:
    ring = [(127.0, 37.5), (127.001, 37.5), (127.0, 37.501), (127.0, 37.5)]
    out = simplify_rings([ring], tolerance_m=1e6)[0]
    assert out == tuple(ring)


def test_simplify_keeps_closed_ring_and_rounds_to_five_decimals() -> None:
    ring = [(127.123456789, 37.5), (127.2, 37.5), (127.2, 37.6), (127.123456789, 37.5)]
    out = simplify_rings([ring], tolerance_m=0.0)[0]
    assert out[0] == out[-1]
    for lng, lat in out:
        assert round(lng, 5) == lng and round(lat, 5) == lat


def test_simplify_is_byte_reproducible() -> None:
    ring = [(127.0, 37.5), (127.0005, 37.50003), (127.001, 37.5), (127.001, 37.501), (127.0, 37.5)]
    a = json.dumps(simplify_rings([ring]))
    b = json.dumps(simplify_rings([ring]))
    assert a == b


# ---------------------------------------------------------------- 겹침 · 거리


def test_overlap_same_shape_is_one() -> None:
    a = _wgs_square(127.0, 37.5, 0.0, 0.0, 100.0)
    assert overlap_ratio(a, a, grid_m=2.0) == pytest.approx(1.0, rel=0.02)


def test_overlap_disjoint_is_zero() -> None:
    a = _wgs_square(127.0, 37.5, 0.0, 0.0, 100.0)
    b = _wgs_square(127.0, 37.5, 500.0, 0.0, 100.0)
    assert overlap_ratio(a, b, grid_m=2.0) == 0.0


def test_overlap_half_shift_is_about_half() -> None:
    a = _wgs_square(127.0, 37.5, 0.0, 0.0, 100.0)
    b = _wgs_square(127.0, 37.5, 50.0, 0.0, 100.0)
    assert overlap_ratio(a, b, grid_m=2.0) == pytest.approx(0.5, abs=0.03)


def test_distance_m_one_degree_latitude() -> None:
    assert distance_m(127.0, 37.0, 127.0, 38.0) == pytest.approx(111195.0, abs=5.0)
    assert distance_m(127.0, 37.5, 127.0, 37.5) == 0.0


# ---------------------------------------------------------------- 범위 선별 · 단계


def test_select_scope_keeps_only_scope_sclas_and_maps_kind() -> None:
    records = [
        _rec("S1", "신통", "BZ101", "PP0101", (_square5174(BASE_X, BASE_Y, 50.0),)),
        _rec("R1", "재개발", "BZ102", "PP0201", (_square5174(BASE_X + 100, BASE_Y, 50.0),)),
        _rec("C1", "재건축", "BZ105", "PP0206", (_square5174(BASE_X + 200, BASE_Y, 50.0),)),
        _rec("M1", "모아", "BZ201", "PP0401", (_square5174(BASE_X + 300, BASE_Y, 50.0),)),
        _rec("X1", "범위밖", "BZ301", "PP0206", (_square5174(BASE_X + 400, BASE_Y, 50.0),)),
    ]
    polys = select_scope(records)
    assert [p.kind for p in polys] == ["sintong", "redev", "rebuild", "moatown"]
    assert all(isinstance(p, Polygon) for p in polys)


def test_select_scope_maps_stage_and_created_date() -> None:
    rec = _rec("R2", "단계구역", "BZ103", "PP0206", (_square5174(BASE_X, BASE_Y, 50.0),), created="20230115")
    poly = select_scope([rec])[0]
    assert poly.stage == "association"
    assert poly.created == "2023-01-15"
    assert poly.pid == "R2"
    assert poly.name == "단계구역"
    assert poly.sgg_code == "11410"


def test_select_scope_unknown_propel_raises() -> None:
    rec = _rec("U1", "모름", "BZ103", "PP9999", (_square5174(BASE_X, BASE_Y, 50.0),))
    with pytest.raises(BoundaryError):
        select_scope([rec])


def test_select_scope_skips_empty_shapes() -> None:
    rec = _rec("E1", "빈도형", "BZ103", "PP0206", ())
    assert select_scope([rec]) == []


def test_scope_report_counts_kinds_empty_and_out_of_scope() -> None:
    records = [
        _rec("S1", "신통", "BZ101", "PP0101", (_square5174(BASE_X, BASE_Y, 50.0),)),
        _rec("R1", "재개발", "BZ102", "PP0201", (_square5174(BASE_X, BASE_Y, 50.0),)),
        _rec("E1", "빈", "BZ103", "PP0201", ()),
        _rec("X1", "밖", "BZ301", "PP0201", (_square5174(BASE_X, BASE_Y, 50.0),)),
    ]
    report = scope_report(records)
    assert report["sintong"] == 1
    assert report["redev"] == 1
    assert report["rebuild"] == 0
    assert report["moatown"] == 0
    assert report["empty"] == 1
    assert report["out_of_scope"] == 1
    assert sum(report.values()) == len(records)


def test_polygon_rings_are_wgs84_rounded_to_seven_decimals() -> None:
    poly = select_scope([_rec("P1", "좌표", "BZ103", "PP0206", (_square5174(BASE_X, BASE_Y, 50.0),))])[0]
    lng, lat = poly.rings[0][0]
    assert 126.76 <= lng <= 127.19 and 37.4 <= lat <= 37.7
    assert round(lng, 7) == lng and round(lat, 7) == lat


def test_scope_sclas_table_is_the_contract() -> None:
    assert SCOPE_SCLAS == {
        "BZ101": "sintong",
        "BZ102": "redev",
        "BZ103": "redev",
        "BZ104": "rebuild",
        "BZ105": "rebuild",
        "BZ201": "moatown",
    }
    assert PROPEL_STAGE["PP0206"] == "association"
    assert PROPEL_STAGE["PP0211"] == "completed"
    assert PROPEL_STAGE["PP0401"] == "planning"


def test_module_exposes_public_names() -> None:
    for name in (
        "Polygon",
        "BoundaryError",
        "select_scope",
        "scope_report",
        "simplify_rings",
        "centroid",
        "contains",
        "overlap_ratio",
        "distance_m",
    ):
        assert hasattr(boundary, name)


# ---------------------------------------------------------------- 소규모 정비(BZ202~BZ205)


def test_boundary_small_sclas_maps_to_small_types() -> None:
    assert boundary.SMALL_SCLAS == {
        "BZ202": "garo",
        "BZ203": "jayul",
        "BZ204": "small_rebuild",
        "BZ205": "small_redev",
    }
    assert not set(boundary.SMALL_SCLAS) & set(SCOPE_SCLAS)


def test_boundary_small_stage_table_covers_each_type_codes() -> None:
    assert boundary.SMALL_PROPEL_STAGE["PP0500"] == "prep"
    assert boundary.SMALL_PROPEL_STAGE["PP0505"] == "completed"
    assert boundary.SMALL_PROPEL_STAGE["PP0601"] == "prep"
    assert boundary.SMALL_PROPEL_STAGE["PP0605"] == "completed"
    assert boundary.SMALL_PROPEL_STAGE["PP0701"] == "prep"
    assert boundary.SMALL_PROPEL_STAGE["PP0706"] == "completed"


def test_boundary_select_small_builds_small_polygons() -> None:
    recs = [
        _rec("S1", "가로A", "BZ202", "PP0501", (_square5174(BASE_X, BASE_Y, 50.0),)),
        _rec("S2", "자율B", "BZ203", "PP0603", (_square5174(BASE_X, BASE_Y, 50.0),)),
        _rec("S3", "재건C", "BZ204", "PP0704", (_square5174(BASE_X, BASE_Y, 50.0),)),
        _rec("S4", "재개D", "BZ205", "PP0702", (_square5174(BASE_X, BASE_Y, 50.0),)),
    ]
    polys = boundary.select_small(recs)
    assert [(p.pid, p.kind, p.small_type, p.stage) for p in polys] == [
        ("S1", "small", "garo", "association"),
        ("S2", "small", "jayul", "project"),
        ("S3", "small", "small_rebuild", "project"),
        ("S4", "small", "small_redev", "association"),
    ]
    assert polys[0].area_m2 == pytest.approx(2500.0, rel=1e-9)


def test_boundary_select_small_unknown_propel_raises() -> None:
    rec = _rec("S9", "이상", "BZ202", "PP0999", (_square5174(BASE_X, BASE_Y, 10.0),))
    with pytest.raises(BoundaryError, match="PP0999"):
        boundary.select_small([rec])


def test_boundary_select_small_skips_empty_and_big_scope() -> None:
    recs = [
        _rec("S1", "빈", "BZ202", "PP0501", ((),)),
        _rec("B1", "재개발", "BZ102", "PP0206", (_square5174(BASE_X, BASE_Y, 10.0),)),
        _rec("S2", "가로", "BZ202", "PP0500", (_square5174(BASE_X, BASE_Y, 10.0),)),
    ]
    assert [p.pid for p in boundary.select_small(recs)] == ["S2"]


def test_boundary_select_scope_ignores_small_sclas() -> None:
    rec = _rec("S1", "가로", "BZ202", "PP0501", (_square5174(BASE_X, BASE_Y, 10.0),))
    assert boundary.select_scope([rec]) == []
    assert scope_report([rec])["out_of_scope"] == 1
