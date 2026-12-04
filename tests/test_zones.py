"""pipeline.zones 테스트. 실제 추진현황 엑셀과 같은 모양의 작은 엑셀을 helpers 로 만들어 쓴다."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

import pytest

from pipeline.xlsx import read_sheet
from pipeline.zones import (
    HeaderError,
    Zone,
    dump_json,
    parse_as_of,
    parse_lot,
    parse_zones,
    zones_document,
)
from tests.helpers import make_zone_xlsx


def _row(code: float, name: str, **extra: Any) -> dict[str, Any]:
    """정상 자료 한 행을 만든다. extra 로 일부 칸을 바꾼다."""
    base: dict[str, Any] = {
        "code": code,
        "seq": 1.0,
        "gu": "종로구",
        "zone": name,
        "lot": "수송동146-12",
        "road": "종로1길36",
        "public": "민간",
        "promo": "일반",
        "biz": "도시정비형 재개발",
        "stage": "건축심의",
        "existing": 0.0,
        "zone_first": 40542.0,
        "zone_last": 45617.0,
        "design_review": 46107.0,
        "hh_total": 0.0,
        "hh_sale": 0.0,
        "hh_rent": 0.0,
    }
    base.update(extra)
    return base


def _parse(path: Path) -> list[Zone]:
    return parse_zones(read_sheet(path))


def test_zones_parse_normal_row(tmp_path: Path) -> None:
    path = make_zone_xlsx(tmp_path / "a.xlsx", [_row(1460.0, "수송1-2")])
    zones = _parse(path)
    assert len(zones) == 1
    zone = zones[0]
    assert zone.code == 1460
    assert zone.seq == 1
    assert zone.sgg == "종로구"
    assert zone.name == "수송1-2"
    assert zone.lot_text == "수송동146-12"
    assert zone.road_text == "종로1길36"
    assert zone.public is False
    assert zone.promo is False
    assert zone.biz_type == "도시정비형 재개발"
    assert zone.kind == "redev"
    assert zone.stage == "design_review"
    assert zone.dates == {
        "zone_first": "2010-12-30",
        "zone_last": "2024-11-21",
        "design_review": "2026-03-26",
    }
    assert zone.existing_households == 0
    assert zone.households == 0
    assert zone.households_sale == 0
    assert zone.households_rental == 0


def test_zones_same_result_when_columns_move(tmp_path: Path) -> None:
    rows = [_row(1460.0, "수송1-2"), _row(1461.0, "홍제4", gu="서대문구", stage="조합설립")]
    base = _parse(make_zone_xlsx(tmp_path / "base.xlsx", rows))
    swapped = _parse(make_zone_xlsx(tmp_path / "swap.xlsx", rows, swap_ab=True))
    shifted = _parse(make_zone_xlsx(tmp_path / "shift.xlsx", rows, shift=3))
    assert swapped == base
    assert shifted == base


def test_zones_missing_header_raises_header_error(tmp_path: Path) -> None:
    path = make_zone_xlsx(tmp_path / "m1.xlsx", [_row(1.0, "가")], omit_headers=("K1",))
    with pytest.raises(HeaderError, match="기존가구수"):
        _parse(path)


def test_zones_missing_sub_header_raises_header_error(tmp_path: Path) -> None:
    path = make_zone_xlsx(tmp_path / "m2.xlsx", [_row(1.0, "가")], omit_headers=("L4",))
    with pytest.raises(HeaderError, match="구역지정"):
        _parse(path)


def test_zones_unknown_stage_raises_with_row_and_value(tmp_path: Path) -> None:
    path = make_zone_xlsx(tmp_path / "s.xlsx", [_row(1.0, "가"), _row(2.0, "나", stage="알수없음")])
    with pytest.raises(ValueError, match="6행") as excinfo:
        _parse(path)
    assert "알수없음" in str(excinfo.value)


def test_zones_unknown_biz_type_raises(tmp_path: Path) -> None:
    path = make_zone_xlsx(tmp_path / "b.xlsx", [_row(1.0, "가", biz="이상한사업")])
    with pytest.raises(ValueError, match="이상한사업"):
        _parse(path)


def test_zones_unknown_public_and_promo_raise(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="기타"):
        _parse(make_zone_xlsx(tmp_path / "p.xlsx", [_row(1.0, "가", public="기타")]))
    with pytest.raises(ValueError, match="이상"):
        _parse(make_zone_xlsx(tmp_path / "q.xlsx", [_row(1.0, "가", promo="이상")]))


def test_zones_blank_rows_are_skipped(tmp_path: Path) -> None:
    rows: list[dict[str, Any]] = [_row(1.0, "가"), {}, _row(2.0, "나")]
    zones = _parse(make_zone_xlsx(tmp_path / "blank.xlsx", rows))
    assert [z.code for z in zones] == [1, 2]


def test_zones_biz_type_spacing_is_tolerated(tmp_path: Path) -> None:
    rows = [_row(1.0, "가", biz="공동주택 재건축"), _row(2.0, "나", biz="공동주택재건축")]
    zones = _parse(make_zone_xlsx(tmp_path / "sp.xlsx", rows))
    assert [z.kind for z in zones] == ["rebuild", "rebuild"]
    assert zones[0].biz_type == "공동주택 재건축"


def test_zones_households_blank_is_none_zero_is_zero(tmp_path: Path) -> None:
    rows = [_row(1.0, "가", existing=None, hh_total=None, hh_sale=None, hh_rent=None)]
    zone = _parse(make_zone_xlsx(tmp_path / "h1.xlsx", rows))[0]
    assert zone.existing_households is None
    assert zone.households is None
    assert zone.households_sale is None
    assert zone.households_rental is None

    rows2 = [_row(2.0, "나", hh_total=0.0, hh_sale=0.0, hh_rent=120.0)]
    zone2 = _parse(make_zone_xlsx(tmp_path / "h2.xlsx", rows2))[0]
    assert zone2.households == 0
    assert zone2.households_sale == 0
    assert zone2.households_rental == 120


def test_zones_dash_placeholder_date_is_empty(tmp_path: Path) -> None:
    zone = _parse(make_zone_xlsx(tmp_path / "d1.xlsx", [_row(1.0, "가", zone_last="-")]))[0]
    assert "zone_last" not in zone.dates
    assert zone.dates["zone_first"] == "2010-12-30"


def test_zones_text_date_or_out_of_range_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        _parse(make_zone_xlsx(tmp_path / "d2.xlsx", [_row(1.0, "가", zone_first="2025.12.26")]))
    with pytest.raises(ValueError):
        _parse(make_zone_xlsx(tmp_path / "d3.xlsx", [_row(1.0, "가", zone_first=1000.0)]))


def test_zones_duplicate_code_raises(tmp_path: Path) -> None:
    path = make_zone_xlsx(tmp_path / "dup.xlsx", [_row(1.0, "가"), _row(1.0, "나")])
    with pytest.raises(ValueError, match="1"):
        _parse(path)


def test_zones_committee_and_stage_mapping(tmp_path: Path) -> None:
    rows = [_row(1.0, "홍제4", gu="서대문구", stage="추진위", committee=45000.0, design_review=None)]
    zone = _parse(make_zone_xlsx(tmp_path / "c.xlsx", rows))[0]
    assert zone.stage == "committee"
    assert zone.dates["committee"] == "2023-03-15"
    assert "design_review" not in zone.dates


def test_parse_as_of_from_sheet_name() -> None:
    assert parse_as_of("`26.6월말 기준_재개발, 재건축 추진현황") == datetime.date(2026, 6, 30)
    assert parse_as_of("`26.3월말") == datetime.date(2026, 3, 31)
    assert parse_as_of("`25.12월말 기준") == datetime.date(2025, 12, 31)
    with pytest.raises(ValueError):
        parse_as_of("추진현황")


def test_parse_lot_plain_and_san() -> None:
    assert parse_lot("수송동146-12") is not None
    lot = parse_lot("수송동146-12")
    assert lot is not None
    assert (lot.dong, lot.san, lot.bon, lot.bu) == ("수송동", False, 146, 12)


def test_parse_lot_san_with_ilbae_suffix() -> None:
    lot = parse_lot("홍제동 산1-5 일대")
    assert lot is not None
    assert (lot.dong, lot.san, lot.bon, lot.bu) == ("홍제동", True, 1, 5)


def test_parse_lot_ga_dong_without_bu() -> None:
    lot = parse_lot("신문로1가158")
    assert lot is not None
    assert (lot.dong, lot.san, lot.bon, lot.bu) == ("신문로1가", False, 158, 0)


def test_parse_lot_with_gu_prefix_is_skipped() -> None:
    lot = parse_lot("종로구 수송동 146-12")
    assert lot is not None
    assert (lot.dong, lot.bon, lot.bu) == ("수송동", 146, 12)


def test_parse_lot_multi_segment_dong() -> None:
    lot = parse_lot("당산동5가 1-2")
    assert lot is not None
    assert (lot.dong, lot.bon, lot.bu) == ("당산동5가", 1, 2)


def test_parse_lot_unreadable_is_none() -> None:
    assert parse_lot("") is None
    assert parse_lot("가나다") is None


def test_zones_document_sorted_and_dump_json_is_byte_stable(tmp_path: Path) -> None:
    rows = [_row(1461.0, "홍제4", gu="서대문구", stage="조합설립"), _row(1460.0, "수송1-2")]
    zones = _parse(make_zone_xlsx(tmp_path / "doc.xlsx", rows))
    doc = zones_document(zones, datetime.date(2026, 6, 30), "redev_status_202606.xlsx")
    assert doc["as_of"] == "2026-06-30"
    assert doc["source"] == "redev_status_202606.xlsx"
    assert doc["count"] == 2
    assert [z["code"] for z in doc["zones"]] == [1460, 1461]

    first = dump_json(doc)
    second = dump_json(zones_document(zones, datetime.date(2026, 6, 30), "redev_status_202606.xlsx"))
    assert first == second
    assert first.endswith("\n")
    assert "종로구" in first


def test_zones_duplicate_simple_header_raises(tmp_path: Path) -> None:
    """같은 머리글이 두 열에 있으면 어느 열인지 모호하므로 멈춘다."""
    path = make_zone_xlsx(tmp_path / "d1.xlsx", [_row(1.0, "가")], extra_headers={"AB1": "자치구"})
    with pytest.raises(HeaderError, match="자치구"):
        _parse(path)


def test_zones_duplicate_date_parent_raises(tmp_path: Path) -> None:
    """날짜 상위 머리글이 두 곳에 있으면 멈춘다."""
    path = make_zone_xlsx(tmp_path / "d2.xlsx", [_row(1.0, "가")], extra_headers={"AB3": "착공"})
    with pytest.raises(HeaderError, match="착공"):
        _parse(path)


def test_zones_single_date_split_into_columns_raises(tmp_path: Path) -> None:
    """하위 머리글이 없던 날짜 열(추진위원회)이 여러 열로 나뉘면 첫 열을 조용히 고르지 않고 멈춘다."""
    path = make_zone_xlsx(
        tmp_path / "d3.xlsx",
        [_row(1.0, "가")],
        extra_headers={"AB3": "추진위원회", "AB4": "최초", "AC4": "변경(최종)", "N3": "(옛 열)"},
        extra_merges=("AB3:AC3",),
    )
    with pytest.raises(HeaderError, match="추진위.*나뉘었다"):
        _parse(path)
