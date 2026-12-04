"""테스트용 작은 엑셀(xlsx) 생성기. 원본 자료를 저장소에 넣지 않으려고 테스트가 zipfile 로 직접 만든다."""

from __future__ import annotations

import re
import struct
import zipfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from xml.sax.saxutils import escape

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
WORKSHEET_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
SHARED_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"

_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")


def _col_letters(index: int) -> str:
    """1부터 세는 열 번호를 엑셀 열 문자로 바꾼다 (1 -> A, 28 -> AB)."""
    letters = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        letters = chr(ord("A") + rem) + letters
    return letters


def _parse_ref(ref: str) -> tuple[int, int]:
    """셀 주소 'AB12' 를 (행, 열) 로 바꾼다."""
    match = _REF_RE.match(ref)
    if match is None:
        raise ValueError(f"잘못된 셀 주소: {ref}")
    letters, row = match.group(1), int(match.group(2))
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch) - ord("A") + 1)
    return row, col


def sheet_xml(
    cells: Mapping[str, str | float],
    merges: Sequence[str],
    shared: list[str],
    *,
    inline: bool = False,
) -> str:
    """셀 맵으로 시트 XML 을 만든다. 문자열은 sharedStrings 목록(shared)에 쌓는다.

    Args:
        cells: 셀 주소 -> 값.
        merges: 병합 범위 목록 (예: "E1:F3").
        shared: 공유 문자열을 쌓을 목록.
        inline: True 면 문자열을 inlineStr 로 쓴다.

    Returns:
        워크시트 XML 문자열.
    """
    by_row: dict[int, list[tuple[int, str, str | float]]] = defaultdict(list)
    for ref, value in cells.items():
        row, col = _parse_ref(ref)
        by_row[row].append((col, ref, value))

    rows_xml: list[str] = []
    for row in sorted(by_row):
        parts: list[str] = []
        for _col, ref, value in sorted(by_row[row]):
            if isinstance(value, str):
                if inline:
                    parts.append(
                        f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'
                    )
                else:
                    shared.append(value)
                    parts.append(f'<c r="{ref}" t="s"><v>{len(shared) - 1}</v></c>')
            else:
                parts.append(f'<c r="{ref}"><v>{float(value)!r}</v></c>')
        rows_xml.append(f'<row r="{row}">{"".join(parts)}</row>')

    merge_xml = ""
    if merges:
        items = "".join(f'<mergeCell ref="{m}"/>' for m in merges)
        merge_xml = f'<mergeCells count="{len(merges)}">{items}</mergeCells>'
    return (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<worksheet xmlns="{MAIN_NS}" xmlns:r="{REL_NS}">'
        f"<sheetData>{''.join(rows_xml)}</sheetData>{merge_xml}</worksheet>"
    )


def shared_strings_xml(items: Sequence[str]) -> str:
    """문자열 목록을 sharedStrings XML 로 만든다."""
    body = "".join(f'<si><t xml:space="preserve">{escape(s)}</t></si>' for s in items)
    return (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="{MAIN_NS}" count="{len(items)}" uniqueCount="{len(items)}">{body}</sst>'
    )


def write_package(
    path: Path,
    sheet_parts: Sequence[tuple[str, str, str]],
    shared_xml: str | None = None,
) -> None:
    """시트 부품으로 xlsx(zip) 패키지를 쓴다.

    Args:
        path: 저장할 파일 경로.
        sheet_parts: (시트 이름, 부품 경로 예 "xl/worksheets/sheet9.xml", 시트 XML) 목록. 순서가 시트 순서다.
        shared_xml: sharedStrings XML. None 이면 파일을 넣지 않는다.
    """
    sheets_xml = "".join(
        f'<sheet name="{escape(name)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
        for i, (name, _part, _xml) in enumerate(sheet_parts)
    )
    workbook = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{MAIN_NS}" xmlns:r="{REL_NS}"><sheets>{sheets_xml}</sheets></workbook>'
    )
    rel_items = [
        f'<Relationship Id="rId{i + 1}" Type="{WORKSHEET_REL}" Target="{part.removeprefix("xl/")}"/>'
        for i, (_name, part, _xml) in enumerate(sheet_parts)
    ]
    if shared_xml is not None:
        rel_items.append(f'<Relationship Id="rIdS" Type="{SHARED_REL}" Target="sharedStrings.xml"/>')
    rels = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_REL_NS}">{"".join(rel_items)}</Relationships>'
    )
    root_rels = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_REL_NS}">'
        f'<Relationship Id="rId1" Type="{OFFICE_REL}" Target="xl/workbook.xml"/>'
        f"</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", rels)
        for _name, part, xml in sheet_parts:
            zf.writestr(part, xml)
        if shared_xml is not None:
            zf.writestr("xl/sharedStrings.xml", shared_xml)


def make_xlsx(
    path: Path,
    sheet_name: str,
    cells: Mapping[str, str | float],
    merges: Sequence[str],
    *,
    part: str = "xl/worksheets/sheet7.xml",
    with_shared_strings: bool = True,
) -> Path:
    """시트 하나짜리 xlsx 를 만든다.

    Args:
        path: 저장할 파일 경로.
        sheet_name: 시트 이름.
        cells: 셀 주소 -> 값 (문자열 또는 숫자).
        merges: 병합 범위 목록.
        part: 시트 XML 의 zip 내부 경로. 일부러 sheet1.xml 이 아닌 이름을 쓸 수 있다.
        with_shared_strings: False 면 문자열을 inlineStr 로 쓰고 sharedStrings 를 넣지 않는다.

    Returns:
        만든 파일 경로.
    """
    shared: list[str] = []
    xml = sheet_xml(cells, merges, shared, inline=not with_shared_strings)
    shared_xml = shared_strings_xml(shared) if with_shared_strings else None
    write_package(path, [(sheet_name, part, xml)], shared_xml)
    return path


# ---------------------------------------------------------------- 정비사업 추진현황 모양의 시트
ZONE_SHEET_NAME: str = "`26.6월말 기준_재개발, 재건축 추진현황"
ZONE_MERGES: tuple[str, ...] = ("E1:F3", "G1:I3", "L1:W2", "L3:M3", "Q3:R3", "S3:T3", "U3:V3")
ZONE_COLUMNS: dict[str, str] = {
    "code": "A",
    "seq": "B",
    "gu": "C",
    "zone": "D",
    "lot": "E",
    "road": "F",
    "public": "G",
    "promo": "H",
    "biz": "I",
    "stage": "J",
    "existing": "K",
    "zone_first": "L",
    "zone_last": "M",
    "committee": "N",
    "association": "O",
    "design_review": "P",
    "project_first": "Q",
    "project_last": "R",
    "disposal_first": "S",
    "disposal_last": "T",
    "move_start": "U",
    "move_end": "V",
    "construction": "W",
    "hh_total": "X",
    "hh_sale": "Y",
    "hh_rent": "Z",
}
_ZONE_HEADERS: dict[str, str] = {
    "A1": "CODE",
    "B1": "순번",
    "C1": "자치구",
    "D1": "구역명",
    "E1": "위치",
    "G1": "사업방법",
    "J1": "사업추진단계",
    "K1": "기존 가구수(멸실량)",
    "L1": "추진단계",
    "X1": "공급형태별 건립세대수 (공급량)",
    "L3": "구역지정\n(아파트 지구는 정비계획 수립)",
    "N3": "추진위원회",
    "O3": "조합설립인가\n(사업시행자 지정일)",
    "P3": "건축심의",
    "Q3": "사업시행인가",
    "S3": "관리처분\n계획인가",
    "U3": "이주",
    "W3": "착공",
    "E4": "위치1(지번주소)",
    "F4": "위치2(도로명주소)",
    "G4": "공공/민간",
    "H4": "일반/재촉지구",
    "I4": "사업유형",
    "L4": "최초",
    "M4": "변경(최종)",
    "Q4": "최초",
    "R4": "변경(최종)",
    "S4": "최초",
    "T4": "변경(최종)",
    "U4": "이주시작일",
    "V4": "이주종료일",
    "X2": "총합계",
    "Y2": "분양",
    "Z2": "임대",
}


def _move_ref(ref: str, swap_ab: bool, shift: int) -> str:
    """셀 주소를 열 교환·이동 규칙에 따라 옮긴다."""
    row, col = _parse_ref(ref)
    if swap_ab:
        col = {1: 2, 2: 1}.get(col, col)
    return f"{_col_letters(col + shift)}{row}"


def make_zone_xlsx(
    path: Path,
    rows: Sequence[Mapping[str, str | float | None]],
    *,
    omit_headers: Sequence[str] = (),
    swap_ab: bool = False,
    shift: int = 0,
    sheet_name: str = ZONE_SHEET_NAME,
    extra_headers: Mapping[str, str] | None = None,
    extra_merges: Sequence[str] = (),
) -> Path:
    """실제 추진현황 엑셀과 같은 모양(머리글 4행, 자료 5행부터)의 시트를 만든다.

    extra_headers(주소 -> 글자)와 extra_merges(예: "AB3:AC3")는 모호한 머리글을 시험할 때 덧붙인다.

    Args:
        path: 저장할 파일 경로.
        rows: 자료 행 목록. 각 행은 열 이름(ZONE_COLUMNS 의 키) -> 값. None 이나 빠진 키는 빈 칸.
            빈 dict 는 빈 행이다.
        omit_headers: 지울 머리글 셀 주소 (예: "K1").
        swap_ab: True 면 A열과 B열의 내용을 맞바꾼다(머리글과 자료 모두).
        shift: 모든 열을 이 칸 수만큼 오른쪽으로 민다.
        sheet_name: 시트 이름.

    Returns:
        만든 파일 경로.
    """
    cells: dict[str, str | float] = {}
    for ref, text in _ZONE_HEADERS.items():
        if ref not in omit_headers:
            cells[ref] = text
    cells.update(extra_headers or {})
    for index, row in enumerate(rows):
        row_no = 5 + index
        for key, value in row.items():
            if value is None:
                continue
            cells[f"{ZONE_COLUMNS[key]}{row_no}"] = value

    moved = {_move_ref(ref, swap_ab, shift): value for ref, value in cells.items()}
    merges: list[str] = []
    for merge in (*ZONE_MERGES, *extra_merges):
        first, second = merge.split(":")
        merges.append(f"{_move_ref(first, swap_ab, shift)}:{_move_ref(second, swap_ab, shift)}")

    shared: list[str] = []
    xml = sheet_xml(moved, merges, shared)
    write_package(path, [(sheet_name, "xl/worksheets/sheet1.xml", xml)], shared_strings_xml(shared))
    return path


# ---------------------------------------------------------------- SHP / DBF / ZIP (T2)

DbfField = tuple[str, str, int, int]  # (이름, 종류 C/N/D/F, 길이, 소수점 자리)


def make_dbf(
    fields: Sequence[DbfField],
    rows: Sequence[Sequence[str | int | float]],
    *,
    encoding: str = "utf-8",
    deleted: Sequence[int] = (),
) -> bytes:
    """작은 dBase III DBF 바이트를 만든다. 문자열은 encoding 으로 쓴다.

    Args:
        fields: (이름, 종류, 길이, 소수점) 목록. 종류 C 는 왼쪽 맞춤, N·F·D 는 오른쪽 맞춤.
        rows: 레코드별 값 목록(필드 순서).
        encoding: 문자열 인코딩(예: "utf-8", "cp949").
        deleted: 삭제 표시(`*`)를 달 레코드 번호(0부터).

    Returns:
        DBF 바이트.
    """
    header_len = 32 + 32 * len(fields) + 1
    rec_len = 1 + sum(length for _, _, length, _ in fields)
    out = bytearray(32)
    out[0] = 0x03
    out[4:8] = len(rows).to_bytes(4, "little")
    out[8:10] = header_len.to_bytes(2, "little")
    out[10:12] = rec_len.to_bytes(2, "little")
    for name, kind, length, dec in fields:
        desc = bytearray(32)
        desc[0 : len(name.encode("ascii"))] = name.encode("ascii")
        desc[11] = ord(kind)
        desc[16] = length
        desc[17] = dec
        out += desc
    out += b"\x0d"
    for idx, row in enumerate(rows):
        rec = bytearray(b" ")
        if idx in deleted:
            rec = bytearray(b"*")
        for (_name, kind, length, dec), value in zip(fields, row, strict=True):
            if kind == "C":
                raw = str(value).encode(encoding)
                cell = raw.ljust(length, b" ")[:length]
            else:
                text = str(value)
                if kind == "F" and dec:
                    text = f"{float(value):.{dec}f}"
                cell = text.encode("ascii").rjust(length, b" ")[:length]
            rec += cell
        out += rec
    out += b"\x1a"
    return bytes(out)


def make_shp(shapes: Sequence[Sequence[Sequence[tuple[float, float]]] | None]) -> bytes:
    """Polygon(type 5) SHP 바이트를 만든다. None 은 빈 도형(type 0).

    Args:
        shapes: 도형별 고리 목록. 고리는 (x, y) 점 목록(닫힌 고리 권장).

    Returns:
        SHP 바이트(헤더 100바이트 + 레코드).
    """
    body = bytearray()
    for idx, rings in enumerate(shapes, start=1):
        if rings is None:
            content = (0).to_bytes(4, "little")
        else:
            pts: list[tuple[float, float]] = []
            parts: list[int] = []
            for ring in rings:
                parts.append(len(pts))
                pts.extend(ring)
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            content = bytearray((5).to_bytes(4, "little"))
            content += struct.pack("<4d", min(xs), min(ys), max(xs), max(ys))
            content += struct.pack("<ii", len(parts), len(pts))
            content += struct.pack(f"<{len(parts)}i", *parts)
            content += struct.pack(f"<{2 * len(pts)}d", *[v for p in pts for v in p])
            content = bytes(content)
        body += struct.pack(">ii", idx, len(content) // 2) + content
    header = bytearray(100)
    header[0:4] = struct.pack(">i", 9994)
    header[24:28] = struct.pack(">i", (100 + len(body)) // 2)
    header[28:36] = struct.pack("<ii", 1000, 5)
    return bytes(header) + bytes(body)


def make_zip_cp949(entries: dict[str, bytes], names_cp949: bool = True) -> bytes:
    """파일 이름을 cp949 바이트로 넣은 ZIP 을 만든다(플래그 없는 옛 방식 — 이름이 cp437 로 보인다).

    파이썬 zipfile 은 비ASCII 이름을 UTF-8 로 쓰므로, 같은 길이의 ASCII 자리표시 이름을 쓴 뒤
    출력 바이트에서 cp949 이름 바이트로 바꿔 친다(길이가 같아 오프셋이 그대로다).

    Args:
        entries: 실제 이름(str) -> 내용.
        names_cp949: False 면 이름을 UTF-8 로 그대로 쓴다.

    Returns:
        ZIP 바이트.
    """
    import io

    buf = io.BytesIO()
    placeholders: dict[bytes, bytes] = {}
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx, (name, content) in enumerate(entries.items()):
            raw = name.encode("cp949") if names_cp949 else name.encode("utf-8")
            placeholder = (f"F{idx:04d}").encode("ascii").ljust(len(raw), b"_")
            placeholders[placeholder] = raw
            zf.writestr(placeholder.decode("ascii"), content)
    data = buf.getvalue()
    for placeholder, raw in placeholders.items():
        data = data.replace(placeholder, raw)
    return data
