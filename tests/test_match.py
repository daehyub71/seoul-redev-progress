"""pipeline.match 테스트: 이름 정규화 · 맞춤 사다리 · 충돌 · alias · 겹침 연결.

도형은 손으로 만든 정사각형(WGS84), 지오코더는 가짜 함수로 대체한다.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from pipeline.boundary import Polygon
from pipeline.match import (
    SGG_CODES,
    Geocoder,
    Point,
    link_overlaps,
    make_geocoder,
    match_zones,
    norm_name,
)
from pipeline.zones import Lot, Zone

BASE_LNG, BASE_LAT = 126.95, 37.55  # 서울 부근


def _square(lng0: float, lat0: float, size: float) -> tuple[tuple[tuple[float, float], ...], ...]:
    """WGS84 정사각형 고리(닫힘) 하나짜리 도형."""
    ring = (
        (lng0, lat0),
        (lng0 + size, lat0),
        (lng0 + size, lat0 + size),
        (lng0, lat0 + size),
        (lng0, lat0),
    )
    return (ring,)


def _poly(
    pid: str,
    name: str,
    sgg_code: str = "11110",
    kind: str = "redev",
    lng0: float = BASE_LNG,
    lat0: float = BASE_LAT,
    size: float = 0.01,
    stage: str = "designated",
) -> Polygon:
    """테스트용 범위 도형."""
    return Polygon(
        pid=pid,
        name=name,
        sgg_code=sgg_code,
        kind=kind,
        sclas="BZ102" if kind == "redev" else "BZ101",
        propel="PP0201",
        stage=stage,
        created="2023-01-15",
        area_m2=0.0,
        rings=_square(lng0, lat0, size),
    )


def _zone(code: int, sgg: str, name: str, lot: str = "", stage: str = "designated") -> Zone:
    """테스트용 엑셀 구역."""
    return Zone(
        code=code,
        seq=code,
        sgg=sgg,
        name=name,
        lot_text=lot,
        road_text="",
        public=False,
        promo=False,
        biz_type="주택정비형 재개발",
        kind="redev",
        stage=stage,
        dates={},
        existing_households=None,
        households=None,
        households_sale=None,
        households_rental=None,
    )


def _no_geo(sgg: str, lot: Lot) -> Point | None:
    """좌표를 주지 않는 지오코더."""
    return None


def _table_geo(table: dict[tuple[str, str], Point]) -> Geocoder:
    """(자치구, 동) → 점 표로 답하는 가짜 지오코더."""

    def geo(sgg: str, lot: Lot) -> Point | None:
        return table.get((sgg, lot.dong))

    return geo


INSIDE_P1 = Point(BASE_LNG + 0.005, BASE_LAT + 0.005, "building")  # 기본 도형 안
OUTSIDE = Point(BASE_LNG + 0.5, BASE_LAT + 0.5, "building")


# ---------------------------------------------------------------- norm_name


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("홍제3(재촉)", "홍제3재촉"),
        ("응암동101번지일대", "응암동101"),
        ("수송1-2구역", "수송1-2"),
        ("수송 1 ‐ 2", "수송1-2"),
        ("ＡＢ·가", "AB-가"),
        ("[마포] 공덕 ◯", "마포공덕◯"),
        ("한강로2가 일대", "한강로2가"),
    ],
)
def test_match_norm_name_examples(text: str, expected: str) -> None:
    assert norm_name(text) == expected


def test_match_norm_name_is_idempotent() -> None:
    once = norm_name("홍제3(재촉) 일대")
    assert norm_name(once) == once


# ---------------------------------------------------------------- 사다리


def test_match_name_step_exact_single() -> None:
    zones = [_zone(1, "종로구", "수송1-2")]
    polys = [_poly("P1", "수송1-2")]
    res = match_zones(zones, polys, {}, _no_geo)
    assert res.pid_by_code == {1: "P1"}
    assert res.method_by_code == {1: "name"}
    assert res.unmatched == []


def test_match_ignores_other_gu_and_sintong() -> None:
    zones = [_zone(1, "종로구", "수송1-2")]
    polys = [
        _poly("P_other", "수송1-2", sgg_code="11140"),  # 중구
        _poly("P_sin", "수송1-2", kind="sintong"),  # 신통 도형은 맞춤 대상 아님
    ]
    res = match_zones(zones, polys, {}, _no_geo)
    assert res.pid_by_code == {}
    assert res.unmatched == [{"code": 1, "sgg": "종로구", "name": "수송1-2", "reason": "no_candidate"}]


def test_match_name_ambiguous_then_lot_resolves() -> None:
    """같은 이름 도형이 둘이면 name 은 실패, 지번 좌표가 하나만 감싸면 lot 으로 붙는다."""
    zones = [_zone(1, "종로구", "가나", lot="수송동146-12")]
    polys = [
        _poly("P1", "가나", lng0=BASE_LNG, lat0=BASE_LAT),
        _poly("P2", "가나", lng0=BASE_LNG + 0.2, lat0=BASE_LAT),
    ]
    geo = _table_geo({("종로구", "수송동"): INSIDE_P1})
    res = match_zones(zones, polys, {}, geo)
    assert res.pid_by_code == {1: "P1"}
    assert res.method_by_code == {1: "lot"}


def test_match_name_ambiguous_without_lot_is_ambiguous() -> None:
    zones = [_zone(1, "종로구", "가나")]
    polys = [_poly("P1", "가나"), _poly("P2", "가나", lng0=BASE_LNG + 0.2)]
    res = match_zones(zones, polys, {}, _no_geo)
    assert res.pid_by_code == {}
    assert res.unmatched[0]["reason"] == "ambiguous"


def test_match_lot_step_needs_building_not_dong_center() -> None:
    zones = [_zone(1, "종로구", "다른이름", lot="수송동146-12")]
    polys = [_poly("P1", "엉뚱")]
    dong_center = Point(BASE_LNG + 0.005, BASE_LAT + 0.005, "dong_center")
    res = match_zones(zones, polys, {}, _table_geo({("종로구", "수송동"): dong_center}))
    assert res.pid_by_code == {}


def test_match_name_partial_positive() -> None:
    zones = [_zone(1, "종로구", "신흥")]
    polys = [_poly("P1", "신흥재정비촉진")]
    res = match_zones(zones, polys, {}, _no_geo)
    assert res.pid_by_code == {1: "P1"}
    assert res.method_by_code == {1: "name_partial"}


def test_match_name_partial_not_for_single_char() -> None:
    zones = [_zone(1, "종로구", "가")]
    polys = [_poly("P1", "가나다")]
    res = match_zones(zones, polys, {}, _no_geo)
    assert res.pid_by_code == {}


def test_match_partial_does_not_steal_from_similar_zone() -> None:
    """'홍제3' 은 '홍제3(재촉)' 도형에 부분 일치로 붙지 않는다(그 이름을 가진 다른 구역이 있다)."""
    zones = [_zone(1, "서대문구", "홍제3"), _zone(2, "서대문구", "홍제3(재촉)")]
    polys = [_poly("P1", "홍제3(재촉)", sgg_code="11410")]
    res = match_zones(zones, polys, {}, _no_geo)
    assert res.pid_by_code == {2: "P1"}
    assert res.method_by_code == {2: "name"}
    assert {"code": 1, "sgg": "서대문구", "name": "홍제3", "reason": "no_candidate"} in res.unmatched


def test_match_11000_polygon_needs_point_inside_for_name() -> None:
    zones = [_zone(1, "종로구", "수송1-2", lot="수송동146-12")]
    polys = [_poly("P1", "수송1-2", sgg_code="11000")]
    inside = _table_geo({("종로구", "수송동"): INSIDE_P1})
    assert match_zones(zones, polys, {}, inside).pid_by_code == {1: "P1"}
    assert match_zones(zones, polys, {}, _no_geo).pid_by_code == {}
    outside = _table_geo({("종로구", "수송동"): OUTSIDE})
    assert match_zones(zones, polys, {}, outside).pid_by_code == {}


def test_match_11000_polygon_used_by_lot_step() -> None:
    zones = [_zone(1, "종로구", "이름다름", lot="수송동146-12")]
    polys = [_poly("P1", "전혀다른", sgg_code="11000")]
    res = match_zones(zones, polys, {}, _table_geo({("종로구", "수송동"): INSIDE_P1}))
    assert res.pid_by_code == {1: "P1"}
    assert res.method_by_code == {1: "lot"}


def test_match_partial_blocked_by_other_zone_name() -> None:
    """도형 이름을 포함관계로 가진 다른 엑셀 구역이 있으면 부분 일치하지 않는다."""
    zones = [_zone(1, "종로구", "신흥"), _zone(2, "종로구", "신흥재정비촉진")]
    polys = [_poly("P1", "신흥재정비촉진구역")]
    res = match_zones(zones, polys, {}, _no_geo)
    # 구역 2 는 정규화 이름이 같아 name 으로 붙고, 구역 1 은 같은 도형에 부분 일치하지 못한다.
    assert res.pid_by_code == {2: "P1"}
    assert res.method_by_code == {2: "name"}
    assert res.unmatched == [{"code": 1, "sgg": "종로구", "name": "신흥", "reason": "no_candidate"}]


# ---------------------------------------------------------------- 충돌 · alias


def test_match_conflict_both_unmatched() -> None:
    zones = [_zone(1, "종로구", "나다"), _zone(2, "종로구", "나다")]
    polys = [_poly("P1", "나다")]
    res = match_zones(zones, polys, {}, _no_geo)
    assert res.pid_by_code == {}
    assert sorted(u["reason"] for u in res.unmatched) == ["conflict", "conflict"]
    assert res.conflicts == [{"pid": "P1", "name": "나다", "codes": [1, 2]}]


def test_match_conflict_keeps_alias_winner() -> None:
    zones = [_zone(1, "종로구", "나다"), _zone(2, "종로구", "라마")]
    polys = [_poly("P1", "나다"), _poly("P2", "라마", lng0=BASE_LNG + 0.2)]
    # 구역 2 는 이름이 '라마' 라 P1 과 무관하지만, alias 로 P1 을 가져가게 한다.
    res = match_zones(zones, polys, {"2": "P1"}, _no_geo)
    assert res.pid_by_code == {2: "P1"}
    assert res.method_by_code == {2: "alias"}
    assert res.unmatched == [{"code": 1, "sgg": "종로구", "name": "나다", "reason": "conflict"}]
    assert res.conflicts == [{"pid": "P1", "name": "나다", "codes": [1, 2]}]


def test_match_alias_pid_and_none() -> None:
    zones = [_zone(1, "종로구", "엉뚱한이름"), _zone(2, "종로구", "무관")]
    polys = [_poly("P1", "다른이름")]
    res = match_zones(zones, polys, {"1": "P1", "2": None}, _no_geo)
    assert res.pid_by_code == {1: "P1"}
    assert res.method_by_code == {1: "alias"}
    assert {"code": 2, "sgg": "종로구", "name": "무관", "reason": "alias_none"} in res.unmatched


def test_match_alias_unknown_pid_raises() -> None:
    zones = [_zone(1, "종로구", "수송1-2")]
    with pytest.raises(ValueError):
        match_zones(zones, [_poly("P1", "수송1-2")], {"1": "NOPE"}, _no_geo)


def test_match_result_is_deterministic() -> None:
    zones = [_zone(i, "종로구", f"구역{i % 3}") for i in range(1, 9)]
    polys = [_poly(f"P{i}", f"구역{i}", lng0=BASE_LNG + i * 0.02) for i in range(3)]
    base = match_zones(zones, polys, {}, _no_geo)
    rng = random.Random(7)
    for _ in range(3):
        shuffled_z = list(zones)
        shuffled_p = list(polys)
        rng.shuffle(shuffled_z)
        rng.shuffle(shuffled_p)
        assert match_zones(shuffled_z, shuffled_p, {}, _no_geo) == base


def test_match_sgg_codes_table() -> None:
    assert SGG_CODES["11410"] == "서대문구"
    assert len(SGG_CODES) == 25


def test_match_make_geocoder_without_index(tmp_path: Path) -> None:
    assert make_geocoder(tmp_path / "none.sqlite") == (None, None)


# ---------------------------------------------------------------- 겹침 연결


def test_match_link_overlaps_full_cover() -> None:
    sin = _poly("S1", "신통", kind="sintong", size=0.02)
    red = _poly("R1", "재개발", size=0.01, lng0=BASE_LNG + 0.005, lat0=BASE_LAT + 0.005)
    rows = link_overlaps([red, sin], 0.5)
    assert len(rows) == 1
    row = rows[0]
    assert row["pid"] == "S1" and row["other_pid"] == "R1" and row["kind"] == "sintong"
    assert row["ratio"] == pytest.approx(1.0, abs=0.02)
    assert row["linked"] is True


def test_match_link_overlaps_half_and_threshold() -> None:
    sin = _poly("S1", "신통", kind="sintong", size=0.01)
    red = _poly("R1", "재개발", size=0.01, lng0=BASE_LNG + 0.005)
    rows = link_overlaps([sin, red], 0.6)
    assert len(rows) == 1
    assert rows[0]["ratio"] == pytest.approx(0.5, abs=0.03)
    assert rows[0]["linked"] is False
    assert link_overlaps([sin, red], 0.4)[0]["linked"] is True


def test_match_link_overlaps_none_and_small() -> None:
    sin = _poly("S1", "신통", kind="sintong", size=0.01)
    far = _poly("R1", "재개발", size=0.01, lng0=BASE_LNG + 0.1)
    assert link_overlaps([sin, far], 0.5) == []
    # 겹침 비율이 0.1 미만이면 목록에 없다(모서리만 닿는 경우).
    corner = _poly("R2", "재개발", size=0.01, lng0=BASE_LNG + 0.0099, lat0=BASE_LAT + 0.0099)
    assert link_overlaps([sin, corner], 0.5) == []


def test_match_link_overlaps_sorted() -> None:
    sin_a = _poly("S2", "가", kind="moatown", size=0.02)
    sin_b = _poly("S1", "나", kind="sintong", size=0.02)
    red = _poly("R1", "다", size=0.01, lng0=BASE_LNG + 0.005, lat0=BASE_LAT + 0.005)
    rows = link_overlaps([sin_a, red, sin_b], 0.5)
    assert [r["pid"] for r in rows] == ["S1", "S2"]


def test_match_dong_variants_admin_dong_to_legal() -> None:
    from pipeline.match import dong_variants

    assert dong_variants("독산2동") == ["독산2동", "독산동"]
    assert dong_variants("홍제동") == ["홍제동"]
    assert dong_variants("당산동5가") == ["당산동5가"]
