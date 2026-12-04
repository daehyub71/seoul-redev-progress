"""pipeline.xlsx 테스트. 테스트 전용 엑셀은 tests/helpers.py 로 만든다."""

from __future__ import annotations

import datetime
import zipfile
from pathlib import Path

import pytest

from pipeline.xlsx import XlsxError, col_index, excel_date, read_sheet
from tests.helpers import make_xlsx, sheet_xml, write_package

MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'


def test_xlsx_reads_shared_strings_and_numbers(tmp_path: Path) -> None:
    path = make_xlsx(tmp_path / "a.xlsx", "시트A", {"A1": "구역명", "B1": 12.0, "C1": "수송1-2"}, [])
    sheet = read_sheet(path)
    assert sheet.name == "시트A"
    assert sheet.get(1, 1) == "구역명"
    assert sheet.get(1, 2) == 12.0
    assert sheet.text(1, 2) == "12"
    assert sheet.text(1, 3) == "수송1-2"
    assert sheet.max_row == 1
    assert sheet.max_col == 3


def test_xlsx_empty_cells_are_absent(tmp_path: Path) -> None:
    path = make_xlsx(tmp_path / "b.xlsx", "S", {"A1": "x", "B1": "", "A3": 1.5}, [])
    sheet = read_sheet(path)
    assert (1, 2) not in sheet.cells
    assert sheet.get(2, 2) is None
    assert sheet.text(2, 2) == ""
    assert sheet.text(1, 2) == ""
    assert sheet.text(3, 1) == "1.5"


def test_xlsx_text_strips_and_keeps_inner_newline(tmp_path: Path) -> None:
    path = make_xlsx(
        tmp_path / "c.xlsx",
        "S",
        {"A1": "  구역지정\n(아파트 지구는 정비계획 수립)  ", "B1": 7.0},
        [],
    )
    sheet = read_sheet(path)
    assert sheet.text(1, 1) == "구역지정\n(아파트 지구는 정비계획 수립)"
    assert sheet.text(1, 2) == "7"


def test_xlsx_merges_are_parsed(tmp_path: Path) -> None:
    path = make_xlsx(tmp_path / "d.xlsx", "S", {"E1": "위치"}, ["E1:F3", "G1:I3"])
    sheet = read_sheet(path)
    assert sheet.merges == ((1, 5, 3, 6), (1, 7, 3, 9))


def test_xlsx_rich_text_phonetic_guide_is_excluded(tmp_path: Path) -> None:
    shared = (
        f'<?xml version="1.0" encoding="UTF-8"?><sst {MAIN}>'
        '<si><t>김</t><rPh sb="0" eb="1"><t>キム</t></rPh><t>철수</t></si>'
        "<si><t>가</t><t>나</t></si>"
        "</sst>"
    )
    shared_cells: list[str] = []
    xml = sheet_xml({"A1": "김철수", "A2": "가나"}, [], shared_cells)
    path = tmp_path / "e.xlsx"
    write_package(path, [("S", "xl/worksheets/sheet1.xml", xml)], shared)
    sheet = read_sheet(path)
    assert sheet.get(1, 1) == "김철수"
    assert sheet.get(2, 1) == "가나"


def test_xlsx_inline_and_str_and_bool_cells(tmp_path: Path) -> None:
    path = make_xlsx(
        tmp_path / "f.xlsx", "S", {"A1": "인라인 문자", "B1": 3.0}, [], with_shared_strings=False
    )
    sheet = read_sheet(path)
    assert sheet.get(1, 1) == "인라인 문자"
    assert sheet.get(1, 2) == 3.0

    body = (
        f'<?xml version="1.0" encoding="UTF-8"?><worksheet {MAIN}><sheetData>'
        '<row r="1"><c r="A1" t="str"><f>B1</f><v>수식결과</v></c>'
        '<c r="B1" t="b"><v>1</v></c>'
        '<c r="C1" t="n"><v>2.5</v></c></row>'
        "</sheetData></worksheet>"
    )
    path2 = tmp_path / "g.xlsx"
    write_package(path2, [("S", "xl/worksheets/sheet1.xml", body)], None)
    sheet2 = read_sheet(path2)
    assert sheet2.get(1, 1) == "수식결과"
    assert sheet2.get(1, 2) == "TRUE"
    assert sheet2.get(1, 3) == 2.5


def test_xlsx_without_shared_strings_file_reads(tmp_path: Path) -> None:
    path = make_xlsx(tmp_path / "h.xlsx", "S", {"A1": 1.0, "A2": 2.0}, [], with_shared_strings=False)
    with zipfile.ZipFile(path) as zf:
        assert "xl/sharedStrings.xml" not in zf.namelist()
    sheet = read_sheet(path)
    assert sheet.get(2, 1) == 2.0


def test_xlsx_sheet_part_found_via_rels_not_file_name(tmp_path: Path) -> None:
    first = sheet_xml({"A1": "첫 시트"}, [], [], inline=True)
    second = sheet_xml({"A1": "둘째 시트"}, [], [], inline=True)
    path = tmp_path / "i.xlsx"
    # 워크북 순서와 부품 번호가 어긋나도 rels 를 따라가야 한다.
    write_package(
        path,
        [("첫", "xl/worksheets/sheet9.xml", first), ("둘째", "xl/worksheets/sheet2.xml", second)],
        None,
    )
    assert read_sheet(path, 0).name == "첫"
    assert read_sheet(path, 0).get(1, 1) == "첫 시트"
    assert read_sheet(path, 1).name == "둘째"
    assert read_sheet(path, 1).get(1, 1) == "둘째 시트"


def test_xlsx_sheet_name_with_backtick_and_index_error(tmp_path: Path) -> None:
    name = "`26.6월말 기준_재개발, 재건축 추진현황"
    path = make_xlsx(tmp_path / "j.xlsx", name, {"A1": "x"}, [])
    assert read_sheet(path).name == name
    with pytest.raises(XlsxError):
        read_sheet(path, 5)


def test_col_index() -> None:
    assert col_index("A") == 1
    assert col_index("Z") == 26
    assert col_index("AA") == 27
    assert col_index("AB") == 28
    assert col_index("W") == 23


def test_excel_date_serial_to_date() -> None:
    assert excel_date(46107) == datetime.date(2026, 3, 26)
    assert excel_date(40542) == datetime.date(2010, 12, 30)


def test_xlsx_broken_zip_raises(tmp_path: Path) -> None:
    path = tmp_path / "broken.xlsx"
    path.write_bytes(b"this is not a zip file at all")
    with pytest.raises(XlsxError):
        read_sheet(path)


def test_xlsx_missing_workbook_raises(tmp_path: Path) -> None:
    path = tmp_path / "nowb.xlsx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("readme.txt", "hello")
    with pytest.raises(XlsxError):
        read_sheet(path)
