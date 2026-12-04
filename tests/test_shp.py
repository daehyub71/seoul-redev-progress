"""pipeline.shp 테스트: DBF·SHP·코드정의표·ZIP 묶음 읽기 (손으로 만든 작은 바이트로 검사)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from pipeline import shp
from pipeline.shp import CodeBook, ShpError, load_bundle, read_codebook, read_dbf, read_shp
from tests.helpers import make_dbf, make_shp, make_zip_cp949, shared_strings_xml, sheet_xml, write_package

SQUARE = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)]
HOLE = [(2.0, 2.0), (2.0, 4.0), (4.0, 4.0), (4.0, 2.0), (2.0, 2.0)]

FIELDS = [("PRESENT_SN", "C", 12, 0), ("DGM_NM", "C", 40, 0), ("DGM_AR", "N", 12, 0)]


def _codebook_xlsx(path: Path) -> Path:
    """코드정의표 모양의 두 시트 xlsx 를 만든다(병합 칸은 빈 칸으로 쓴다)."""
    shared: list[str] = []
    s1 = {
        "A1": "사업유형 대분류 한글명",
        "B1": "LCLAS_CL",
        "C1": "사업유형 중분류 한글명",
        "D1": "사업유형 소분류 한글명",
        "E1": "SCLAS_CL",
        "A2": "정비사업",
        "B2": "BZ100",
        "C2": "재개발구역",
        "D2": "재개발(주택정비형)",
        "E2": "BZ103",
        "D3": "재건축",
        "E3": "BZ104",
        "A4": "기타",
        "B4": "BZ200",
        "C4": "모아타운구역",
        "D4": "모아타운",
        "E4": "BZ201",
    }
    s2 = {
        "A1": "사업구분",
        "B1": "중분류",
        "C1": "PROPEL_CD",
        "D1": "추진단계코드 한글명칭",
        "A2": "재개발·재건축",
        "B2": "추진위원회\n단계",
        "C2": "PP0205",
        "D2": "추진위원회 구성",
        "C3": "PP0206",
        "D3": "조합설립인가",
    }
    x1 = sheet_xml(s1, [], shared)
    x2 = sheet_xml(s2, [], shared)
    write_package(
        path,
        [
            ("01. 사업유형_코드", "xl/worksheets/sheet1.xml", x1),
            ("02. 추진단계_코드", "xl/worksheets/sheet2.xml", x2),
        ],
        shared_strings_xml(shared),
    )
    return path


# ---------------------------------------------------------------- DBF


def test_read_dbf_utf8_file_decodes_korean_names() -> None:
    data = make_dbf(FIELDS, [["P001", "홍제3구역", 1234]], encoding="utf-8")
    rows = read_dbf(data)
    assert rows == [{"PRESENT_SN": "P001", "DGM_NM": "홍제3구역", "DGM_AR": "1234"}]


def test_read_dbf_cp949_file_decodes_korean_names() -> None:
    data = make_dbf(FIELDS, [["P002", "홍제3구역", 5], ["P003", "은평뉴타운", 6]], encoding="cp949")
    rows = read_dbf(data)
    assert [r["DGM_NM"] for r in rows] == ["홍제3구역", "은평뉴타운"]


def test_read_dbf_cp949_cell_valid_as_utf8_keeps_file_encoding() -> None:
    """cp949 "징"(바이트 c2a1)은 UTF-8 로도 풀린다.

    칸마다 판단하면 깨지므로 파일 단위로 cp949 를 골라야 한다.
    """
    assert "징".encode("cp949").decode("utf-8") == "¡"
    data = make_dbf(FIELDS, [["P004", "징", 1], ["P005", "홍제", 2]], encoding="cp949")
    rows = read_dbf(data)
    assert [r["DGM_NM"] for r in rows] == ["징", "홍제"]


def test_read_dbf_ascii_only_file_is_fine() -> None:
    data = make_dbf(FIELDS, [["P006", "ABC", 3]], encoding="cp949")
    assert read_dbf(data)[0]["DGM_NM"] == "ABC"


def test_read_dbf_skips_deleted_records() -> None:
    data = make_dbf(FIELDS, [["P007", "삭제됨", 1], ["P008", "살아있음", 2]], encoding="utf-8", deleted=[0])
    rows = read_dbf(data)
    assert [r["PRESENT_SN"] for r in rows] == ["P008"]


def test_read_dbf_numeric_date_and_float_fields_are_stripped_strings() -> None:
    fields = [("CREATE_DAT", "D", 8, 0), ("SHAPE_AREA", "F", 14, 4), ("DGM_AR", "N", 10, 0)]
    data = make_dbf(fields, [["20230115", 3.5, 42]], encoding="utf-8")
    row = read_dbf(data)[0]
    assert row == {"CREATE_DAT": "20230115", "SHAPE_AREA": "3.5000", "DGM_AR": "42"}


# ---------------------------------------------------------------- SHP


def test_read_shp_single_ring() -> None:
    shapes = read_shp(make_shp([[SQUARE]]))
    assert shapes == [(tuple(SQUARE),)]


def test_read_shp_two_rings_outer_and_hole() -> None:
    shapes = read_shp(make_shp([[SQUARE, HOLE]]))
    assert len(shapes) == 1
    assert len(shapes[0]) == 2
    assert shapes[0][1] == tuple(HOLE)


def test_read_shp_null_shape_is_empty_tuple() -> None:
    shapes = read_shp(make_shp([None, [SQUARE]]))
    assert shapes[0] == ()
    assert shapes[1] == (tuple(SQUARE),)


def test_read_shp_truncated_record_raises_shp_error() -> None:
    data = make_shp([[SQUARE]])
    with pytest.raises(ShpError):
        read_shp(data[:-20])


def test_read_shp_unsupported_shape_type_raises_shp_error() -> None:
    data = bytearray(make_shp([[SQUARE]]))
    data[100 + 8 : 100 + 12] = (3).to_bytes(4, "little")  # 레코드 도형 형식을 3(PolyLine)으로 바꾼다
    with pytest.raises(ShpError):
        read_shp(bytes(data))


# ---------------------------------------------------------------- 코드정의표 xlsx


def test_read_codebook_fills_merged_cells_and_joins_names(tmp_path: Path) -> None:
    book = read_codebook(_codebook_xlsx(tmp_path / "code.xlsx"))
    assert isinstance(book, CodeBook)
    assert book.sclas["BZ103"] == "정비사업/재개발구역/재개발(주택정비형)"
    assert book.sclas["BZ104"] == "정비사업/재개발구역/재건축"
    assert book.lclas["BZ100"] == "정비사업"
    assert book.lclas["BZ200"] == "기타"
    assert book.sclas["BZ201"] == "기타/모아타운구역/모아타운"


def test_read_codebook_propel_names_and_line_break(tmp_path: Path) -> None:
    book = read_codebook(_codebook_xlsx(tmp_path / "code.xlsx"))
    assert book.propel["PP0205"] == "재개발·재건축/추진위원회 단계/추진위원회 구성"
    assert book.propel["PP0206"] == "재개발·재건축/추진위원회 단계/조합설립인가"


# ---------------------------------------------------------------- ZIP 묶음


def _bundle_bytes(tmp_path: Path, shapes_n: int, records_n: int) -> bytes:
    """cp949 파일 이름을 가진 묶음 ZIP 을 만든다."""
    xlsx = _codebook_xlsx(tmp_path / "c.xlsx").read_bytes()
    dbf_rows = [[f"P{i:03d}", f"구역{i}", i] for i in range(records_n)]
    dbf = make_dbf(FIELDS, dbf_rows, encoding="cp949")
    shp_bytes = make_shp([[SQUARE] for _ in range(shapes_n)])
    return make_zip_cp949(
        {
            "도시계획사업/shp파일/UPIS_C_UQ120.shp": shp_bytes,
            "도시계획사업/shp파일/UPIS_C_UQ120.dbf": dbf,
            "도시계획사업/shp파일/UPIS_C_UQ120.prj": b'PROJCS["Korea_2000"]',
            "도시계획사업/서울플랜+코드정의표(대민용).xlsx": xlsx,
        }
    )


def test_load_bundle_reads_cp949_zip_names(tmp_path: Path) -> None:
    zip_path = tmp_path / "bundle.zip"
    zip_path.write_bytes(_bundle_bytes(tmp_path, shapes_n=2, records_n=2))
    records, book, prj = load_bundle(zip_path)
    assert len(records) == 2
    assert records[0].attrs["DGM_NM"] == "구역0"
    assert records[0].rings == (tuple(SQUARE),)
    assert book.sclas["BZ103"].startswith("정비사업")
    assert "Korea_2000" in prj


def test_load_bundle_count_mismatch_raises_shp_error(tmp_path: Path) -> None:
    zip_path = tmp_path / "bad.zip"
    zip_path.write_bytes(_bundle_bytes(tmp_path, shapes_n=3, records_n=2))
    with pytest.raises(ShpError):
        load_bundle(zip_path)


def test_zip_helper_really_stores_cp949_bytes() -> None:
    """테스트 도우미가 만든 ZIP 의 이름 바이트가 cp949 인지 확인한다(검사 도구 자체의 검사)."""
    data = make_zip_cp949({"구역.txt": b"x"})
    raw = zipfile.ZipFile(io.BytesIO(data)).infolist()[0].filename
    assert raw.encode("cp437").decode("cp949") == "구역.txt"


def test_module_exports_expected_api() -> None:
    for name in ("read_dbf", "read_shp", "read_codebook", "load_bundle", "Record", "CodeBook", "ShpError"):
        assert hasattr(shp, name)
