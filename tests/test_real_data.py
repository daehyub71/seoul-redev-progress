"""실제 추진현황 엑셀로 하는 통합 테스트. 원본 파일이 없으면 건너뛴다(저장소에 원본을 두지 않는다)."""

from __future__ import annotations

import datetime
from collections import Counter
from pathlib import Path

import pytest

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
