"""표준 라이브러리만으로 xlsx 한 시트를 읽는 모듈.

zipfile 과 xml.etree 를 쓴다. 시트 파일 경로는 워크북의 rels 를 따라 찾는다.
"""

from __future__ import annotations

import datetime
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

NS_MAIN: Final = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_REL: Final = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
NS_PKG_REL: Final = "{http://schemas.openxmlformats.org/package/2006/relationships}"
EXCEL_EPOCH: Final = datetime.date(1899, 12, 30)
_REF_RE: Final = re.compile(r"^([A-Z]+)(\d+)$")
_RANGE_RE: Final = re.compile(r"^([A-Z]+)(\d+):([A-Z]+)(\d+)$")


class XlsxError(ValueError):
    """xlsx 파일을 읽을 수 없을 때 던지는 오류."""


@dataclass(frozen=True)
class Sheet:
    """읽어 들인 시트 한 장.

    Attributes:
        name: 시트 이름.
        cells: (행, 열) 1부터 센 좌표 -> 값. 빈 칸은 들어 있지 않다.
        merges: 병합 범위 (r1, c1, r2, c2) 목록.
        max_row: 가장 큰 행 번호(셀과 병합 범위 기준).
        max_col: 가장 큰 열 번호(셀과 병합 범위 기준).
    """

    name: str
    cells: dict[tuple[int, int], str | float]
    merges: tuple[tuple[int, int, int, int], ...]
    max_row: int
    max_col: int

    def get(self, row: int, col: int) -> str | float | None:
        """셀 값을 돌려준다. 빈 칸이면 None.

        Args:
            row: 행 번호(1부터).
            col: 열 번호(1부터).

        Returns:
            셀 값 또는 None.
        """
        return self.cells.get((row, col))

    def text(self, row: int, col: int) -> str:
        """셀 값을 앞뒤 공백을 뗀 문자열로 돌려준다. 정수형 숫자는 소수점 없이 쓴다.

        Args:
            row: 행 번호(1부터).
            col: 열 번호(1부터).

        Returns:
            문자열. 빈 칸이면 "".
        """
        value = self.cells.get((row, col))
        if value is None:
            return ""
        if isinstance(value, float):
            if value.is_integer():
                return str(int(value))
            return str(value).strip()
        return value.strip()


def col_index(letters: str) -> int:
    """엑셀 열 문자를 1부터 세는 열 번호로 바꾼다.

    Args:
        letters: 열 문자 (예: "A", "AB").

    Returns:
        열 번호 (예: "A" -> 1, "AB" -> 28).
    """
    number = 0
    for ch in letters.upper():
        number = number * 26 + (ord(ch) - ord("A") + 1)
    return number


def _parse_ref(ref: str) -> tuple[int, int]:
    """셀 주소를 (행, 열)로 바꾼다."""
    match = _REF_RE.match(ref)
    if match is None:
        raise XlsxError(f"잘못된 셀 주소: {ref!r}")
    return int(match.group(2)), col_index(match.group(1))


def _parse_range(ref: str) -> tuple[int, int, int, int]:
    """병합 범위 'E1:F3' 를 (r1, c1, r2, c2) 로 바꾼다."""
    match = _RANGE_RE.match(ref)
    if match is None:
        raise XlsxError(f"잘못된 병합 범위: {ref!r}")
    c1, r1, c2, r2 = (
        col_index(match.group(1)),
        int(match.group(2)),
        col_index(match.group(3)),
        int(match.group(4)),
    )
    return r1, c1, r2, c2


def _read_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    """sharedStrings.xml 을 읽는다. 후리가나(rPh) 안의 글자는 뺀다. 파일이 없으면 빈 목록."""
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = _parse_xml(zf, "xl/sharedStrings.xml")
    result: list[str] = []
    for si in root.iter(f"{NS_MAIN}si"):
        pieces: list[str] = []
        _collect_text(si, pieces)
        result.append("".join(pieces))
    return result


def _collect_text(node: ET.Element, pieces: list[str]) -> None:
    """<si> 아래의 <t> 글자를 모으되 <rPh> 는 건너뛴다."""
    for child in node:
        if child.tag == f"{NS_MAIN}rPh":
            continue
        if child.tag == f"{NS_MAIN}t":
            pieces.append(child.text or "")
        else:
            _collect_text(child, pieces)


def _parse_xml(zf: zipfile.ZipFile, part: str) -> ET.Element:
    """zip 안의 XML 부품을 파싱한다. 없거나 깨졌으면 XlsxError."""
    try:
        data = zf.read(part)
    except KeyError as exc:
        raise XlsxError(f"xlsx 에 {part} 가 없다") from exc
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise XlsxError(f"{part} 를 해석할 수 없다: {exc}") from exc


def _sheet_entries(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    """워크북 순서대로 (시트 이름, zip 내부 시트 경로) 목록을 돌려준다."""
    workbook = _parse_xml(zf, "xl/workbook.xml")
    rels = _parse_xml(zf, "xl/_rels/workbook.xml.rels")
    targets: dict[str, str] = {}
    for rel in rels.iter(f"{NS_PKG_REL}Relationship"):
        rel_id = rel.get("Id")
        target = rel.get("Target")
        if rel_id is None or target is None:
            continue
        if target.startswith("/"):
            targets[rel_id] = target.lstrip("/")
        else:
            targets[rel_id] = posixpath.normpath(posixpath.join("xl", target))

    entries: list[tuple[str, str]] = []
    sheets = workbook.find(f"{NS_MAIN}sheets")
    if sheets is None:
        raise XlsxError("workbook.xml 에 시트 목록이 없다")
    for sheet in sheets.findall(f"{NS_MAIN}sheet"):
        name = sheet.get("name", "")
        rel_id = sheet.get(f"{NS_REL}id")
        if rel_id is None or rel_id not in targets:
            raise XlsxError(f"시트 {name!r} 의 관계 정보를 찾을 수 없다")
        entries.append((name, targets[rel_id]))
    return entries


def _cell_value(cell: ET.Element, shared: list[str]) -> str | float | None:
    """<c> 요소 하나의 값을 읽는다. 빈 칸이면 None."""
    cell_type = cell.get("t", "n")
    if cell_type == "inlineStr":
        is_node = cell.find(f"{NS_MAIN}is")
        if is_node is None:
            return None
        pieces: list[str] = []
        _collect_text(is_node, pieces)
        text = "".join(pieces)
        return text if text else None

    value_node = cell.find(f"{NS_MAIN}v")
    raw = value_node.text if value_node is not None else None
    if raw is None or raw == "":
        return None
    if cell_type == "s":
        index = int(raw)
        if index < 0 or index >= len(shared):
            raise XlsxError(f"공유 문자열 번호가 범위를 벗어났다: {index}")
        text = shared[index]
        return text if text != "" else None
    if cell_type in ("str", "e"):
        return raw if raw != "" else None
    if cell_type == "b":
        return "TRUE" if raw.strip() in ("1", "true") else "FALSE"
    try:
        return float(raw)
    except ValueError as exc:
        raise XlsxError(f"숫자로 읽을 수 없는 셀 값: {raw!r}") from exc


def _read_sheet_part(zf: zipfile.ZipFile, part: str, name: str, shared: list[str]) -> Sheet:
    """시트 부품 하나를 Sheet 로 만든다."""
    root = _parse_xml(zf, part)
    cells: dict[tuple[int, int], str | float] = {}
    max_row = 0
    max_col = 0
    sheet_data = root.find(f"{NS_MAIN}sheetData")
    if sheet_data is not None:
        for row_node in sheet_data.findall(f"{NS_MAIN}row"):
            for cell in row_node.findall(f"{NS_MAIN}c"):
                ref = cell.get("r")
                if ref is None:
                    continue
                row, col = _parse_ref(ref)
                max_row = max(max_row, row)
                max_col = max(max_col, col)
                value = _cell_value(cell, shared)
                if value is not None:
                    cells[(row, col)] = value

    merges: list[tuple[int, int, int, int]] = []
    merge_node = root.find(f"{NS_MAIN}mergeCells")
    if merge_node is not None:
        for merge in merge_node.findall(f"{NS_MAIN}mergeCell"):
            ref = merge.get("ref")
            if ref is None:
                continue
            r1, c1, r2, c2 = _parse_range(ref)
            merges.append((r1, c1, r2, c2))
            max_row = max(max_row, r2)
            max_col = max(max_col, c2)

    return Sheet(
        name=name,
        cells=cells,
        merges=tuple(merges),
        max_row=max_row,
        max_col=max_col,
    )


def read_sheet(path: Path, index: int = 0) -> Sheet:
    """xlsx 파일의 시트 하나를 읽는다.

    Args:
        path: xlsx 파일 경로.
        index: 읽을 시트 번호(워크북 순서, 0부터).

    Returns:
        읽은 Sheet.

    Raises:
        XlsxError: zip 이 아니거나, 필요한 부품이 없거나, 시트 번호가 범위를 벗어난 경우.
    """
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise XlsxError(f"xlsx(zip)을 열 수 없다: {path}") from exc
    with zf:
        entries = _sheet_entries(zf)
        if not 0 <= index < len(entries):
            raise XlsxError(f"시트 번호 {index} 가 범위를 벗어났다 (시트 {len(entries)}장)")
        name, part = entries[index]
        shared = _read_shared_strings(zf)
        return _read_sheet_part(zf, part, name, shared)


def excel_date(serial: float) -> datetime.date:
    """엑셀 날짜 일련번호를 날짜로 바꾼다 (1900 날짜 체계, 기준 1899-12-30).

    Args:
        serial: 엑셀 일련번호.

    Returns:
        해당 날짜.
    """
    return EXCEL_EPOCH + datetime.timedelta(days=int(serial))
