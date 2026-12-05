"""pipeline.schools 테스트 — 손으로 만든 작은 CSV 로 검사한다 (F28)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pipeline import schools

FIXTURES = Path(__file__).parent / "fixtures"


def _utf8() -> bytes:
    return (FIXTURES / "schools_utf8.csv").read_bytes()


def _cp949() -> bytes:
    return (FIXTURES / "schools_cp949.csv").read_bytes()


def test_decode_detects_utf8_and_cp949() -> None:
    assert schools.decode_csv(_utf8()).startswith("학교ID,")
    assert schools.decode_csv(_cp949()).startswith("학교ID,")


def test_parse_utf8_and_cp949_give_same_schools() -> None:
    a, _ = schools.parse_schools(_utf8())
    b, _ = schools.parse_schools(_cp949())
    assert a == b
    assert len(a) == 3


def test_parse_keeps_only_seoul_operating_elementary_middle_high() -> None:
    result, _ = schools.parse_schools(_utf8())
    assert [s["id"] for s in result] == ["7530001", "7530002", "7530006"]
    assert [s["level"] for s in result] == ["elem", "middle", "elem"]


def test_parse_excludes_closed_other_region_and_special_schools() -> None:
    result, _ = schools.parse_schools(_utf8())
    ids = {s["id"] for s in result}
    assert "7530003" not in ids  # 폐교
    assert "7530004" not in ids  # 부산
    assert "7530005" not in ids  # 특수학교


def test_parse_counts_rows_without_coordinates() -> None:
    # 7530007 은 서울 운영 중학교지만 좌표가 비어 있어 빼고 센다
    _, stats = schools.parse_schools(_utf8())
    assert stats["no_coordinates"] == 1


def test_parse_rounds_coordinates_to_six_decimals() -> None:
    result, _ = schools.parse_schools(_utf8())
    first = result[0]
    assert first == {"id": "7530001", "name": "가나초등학교", "level": "elem", "lat": 37.57, "lng": 126.98}


def test_build_document_has_source_as_of_and_schools() -> None:
    document = schools.build_document(_utf8())
    assert set(document) == {"source", "as_of", "schools"}
    assert document["as_of"] == "2024-03-01"
    assert "15021148" in document["source"]


def test_serialize_is_deterministic() -> None:
    document = schools.build_document(_utf8())
    first = schools.serialize(document)
    assert first == schools.serialize(json.loads(first))
    assert first.endswith(b"\n")


def test_parse_raises_when_seoul_school_is_outside_bbox() -> None:
    text = (
        "학교ID,학교명,학교급구분,운영상태,소재지지번주소,소재지도로명주소,위도,경도,변경일자\r\n"
        "9,이상초등학교,초등학교,운영,서울특별시 어딘가,,35.0000,127.0000,2024-01-01\r\n"
    )
    with pytest.raises(ValueError, match="범위"):
        schools.parse_schools(text.encode("utf-8"))


def test_parse_raises_when_required_column_missing() -> None:
    with pytest.raises(ValueError, match="필수 열"):
        schools.parse_schools("학교ID,학교명\r\n1,가\r\n".encode())


def test_check_output_accepts_clean_document(tmp_path: Path) -> None:
    path = tmp_path / "schools.json"
    path.write_bytes(schools.serialize(schools.build_document(_utf8())))
    assert schools.check_output(path) == []


def test_check_output_reports_unsorted_and_bad_level(tmp_path: Path) -> None:
    document: dict[str, Any] = schools.build_document(_utf8())
    document["schools"] = list(reversed(document["schools"]))
    document["schools"][0]["level"] = "univ"
    path = tmp_path / "schools.json"
    path.write_bytes(schools.serialize(document))
    problems = schools.check_output(path)
    assert any("정렬" in p for p in problems)
    assert any("level" in p for p in problems)


def test_check_output_reports_missing_file(tmp_path: Path) -> None:
    assert schools.check_output(tmp_path / "none.json")


def test_schools_fetch_items_to_csv_parses_back() -> None:
    """API 항목을 CSV 로 바꾸면 파서가 서울 학교만 읽는다."""
    from pipeline.schools import parse_schools
    from pipeline.schools_fetch import items_to_csv

    items = [
        {"schoolId": "B2", "schoolNm": "가초등학교", "schoolSe": "초등학교", "operSttus": "운영",
         "lnmadr": "서울특별시 동작구 사당동 1", "rdnmadr": "서울특별시 동작구 가로 1",
         "latitude": "37.48", "longitude": "126.98", "changeDate": "2026-07-08"},
        {"schoolId": "B1", "schoolNm": "나고등학교", "schoolSe": "고등학교", "operSttus": "운영",
         "lnmadr": "인천광역시 부평구 부개동 1", "rdnmadr": "인천광역시 부평구 나로 1",
         "latitude": "37.49", "longitude": "126.73", "changeDate": "2026-07-08"},
    ]
    schools, _ = parse_schools(items_to_csv(items).encode("utf-8"))
    assert [s["id"] for s in schools] == ["B2"]
