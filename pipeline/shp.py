"""표준 라이브러리만으로 서울플랜+ 경계 자료(SHP·DBF·코드정의표 xlsx·prj)를 읽는 모듈.

자료는 zip 한 개로 받는다. zip 안 파일 이름은 cp949 바이트인 경우가 많아 cp437 → cp949 로 되살린다.
DBF 문자열은 파일 단위로 인코딩을 정한다(모든 칸이 UTF-8 로 풀리면 UTF-8, 아니면 cp949).
"""

from __future__ import annotations

import re
import struct
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pipeline.xlsx import Sheet, read_sheet

Ring = list[tuple[float, float]]  # (x, y)

_SHP_FILE_CODE: Final = 9994
_SHP_HEADER_LEN: Final = 100
_SHP_POLYGON: Final = 5
_SHP_NULL: Final = 0
_CODE_RE: Final = re.compile(r"^(BZ|PP)\d+$")


class ShpError(ValueError):
    """경계 자료 파일 구조가 맞지 않을 때 던지는 오류."""


@dataclass(frozen=True)
class Record:
    """DBF 한 행과 그 도형의 고리 목록.

    Attributes:
        attrs: DBF 값(앞뒤 공백을 뗀 문자열).
        rings: 도형 고리들(EPSG:5174, (x, y)). 빈 도형이면 ().
    """

    attrs: dict[str, str]
    rings: tuple[tuple[tuple[float, float], ...], ...]


@dataclass(frozen=True)
class CodeBook:
    """코드정의표 세 가지 표.

    Attributes:
        sclas: SCLAS 코드 -> "대분류/중분류/소분류" 이름.
        lclas: LCLAS 코드 -> 대분류 이름.
        propel: PROPEL_CD -> "사업구분/중분류/단계명".
    """

    sclas: dict[str, str]
    lclas: dict[str, str]
    propel: dict[str, str]


def _decode_dbf_text(raw_rows: list[list[bytes]]) -> str:
    """파일 단위로 인코딩을 고른다. 모든 칸이 UTF-8 로 풀리면 utf-8, 아니면 cp949."""
    for row in raw_rows:
        for raw in row:
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError:
                return "cp949"
    return "utf-8"


def _dbf_rows(data: bytes) -> list[tuple[bool, dict[str, str]]]:
    """DBF 를 (삭제 여부, 필드 dict) 목록으로 읽는다. 삭제 레코드도 순서를 지키며 남긴다.

    Args:
        data: DBF 바이트.

    Returns:
        레코드별 (삭제 여부, 필드 dict).

    Raises:
        ShpError: 헤더나 레코드 길이가 맞지 않을 때.
    """
    if len(data) < 33:
        raise ShpError("DBF 가 너무 짧다")
    count = struct.unpack_from("<I", data, 4)[0]
    header_len, rec_len = struct.unpack_from("<HH", data, 8)
    fields: list[tuple[str, int]] = []
    pos = 32
    while True:
        if pos >= len(data):
            raise ShpError("DBF 필드 머리글이 끝나지 않았다")
        if data[pos] == 0x0D:
            break
        if pos + 32 > len(data):
            raise ShpError("DBF 필드 머리글이 잘렸다")
        name = data[pos : pos + 11].split(b"\0")[0].decode("ascii", errors="replace")
        fields.append((name, data[pos + 16]))
        pos += 32
    if header_len + count * rec_len > len(data):
        raise ShpError("DBF 레코드가 파일 길이를 넘는다")
    raw_rows: list[list[bytes]] = []
    flags: list[bool] = []
    for i in range(count):
        base = header_len + i * rec_len
        rec = data[base : base + rec_len]
        flags.append(rec[:1] == b"*")
        cursor = 1
        row: list[bytes] = []
        for _name, length in fields:
            row.append(rec[cursor : cursor + length])
            cursor += length
        raw_rows.append(row)
    enc = _decode_dbf_text(raw_rows)
    names = [name for name, _ in fields]
    out: list[tuple[bool, dict[str, str]]] = []
    for deleted, row in zip(flags, raw_rows, strict=True):
        attrs = {nm: raw.decode(enc, errors="replace").strip() for nm, raw in zip(names, row, strict=True)}
        out.append((deleted, attrs))
    return out


def read_dbf(data: bytes) -> list[dict[str, str]]:
    """dBase DBF 를 읽는다. 삭제 표시(`*`) 레코드는 건너뛴다.

    Args:
        data: DBF 바이트.

    Returns:
        살아 있는 레코드의 필드 dict 목록.

    Raises:
        ShpError: 파일 구조가 맞지 않을 때.
    """
    return [attrs for deleted, attrs in _dbf_rows(data) if not deleted]


def read_shp(data: bytes) -> list[tuple[tuple[tuple[float, float], ...], ...]]:
    """SHP(Polygon type 5, 빈 도형 type 0)를 읽어 도형별 고리 목록을 준다.

    Args:
        data: SHP 바이트.

    Returns:
        레코드 순서대로 도형별 고리 튜플. 빈 도형은 ().

    Raises:
        ShpError: 파일 코드·길이·도형 형식·부분(part) 인덱스가 맞지 않을 때.
    """
    if len(data) < _SHP_HEADER_LEN or struct.unpack_from(">i", data, 0)[0] != _SHP_FILE_CODE:
        raise ShpError("SHP 헤더가 아니다")
    shapes: list[tuple[tuple[tuple[float, float], ...], ...]] = []
    off = _SHP_HEADER_LEN
    while off < len(data):
        if off + 8 > len(data):
            raise ShpError("SHP 레코드 머리글이 잘렸다")
        _rec_no, clen = struct.unpack_from(">ii", data, off)
        start = off + 8
        end = start + clen * 2
        if clen < 2 or end > len(data):
            raise ShpError(f"SHP 레코드 길이가 맞지 않다 (offset {off})")
        stype = struct.unpack_from("<i", data, start)[0]
        if stype == _SHP_NULL:
            shapes.append(())
        elif stype == _SHP_POLYGON:
            shapes.append(_read_polygon(data, start, end))
        else:
            raise ShpError(f"지원하지 않는 도형 형식: {stype}")
        off = end
    return shapes


def _read_polygon(data: bytes, start: int, end: int) -> tuple[tuple[tuple[float, float], ...], ...]:
    """Polygon 레코드 내용(형식 번호 다음)을 고리 튜플로 바꾼다.

    Args:
        data: SHP 바이트 전체.
        start: 레코드 내용 시작 오프셋(형식 번호 위치).
        end: 레코드 내용 끝 오프셋.

    Returns:
        고리 튜플.

    Raises:
        ShpError: 부분 인덱스나 점 개수가 레코드 길이와 맞지 않을 때.
    """
    if end - start < 44:
        raise ShpError("Polygon 레코드가 너무 짧다")
    num_parts, num_points = struct.unpack_from("<ii", data, start + 36)
    if num_parts < 0 or num_points < 0 or start + 44 + 4 * num_parts + 16 * num_points > end:
        raise ShpError("Polygon 부분·점 개수가 레코드 길이와 맞지 않다")
    parts = list(struct.unpack_from(f"<{num_parts}i", data, start + 44))
    pts_off = start + 44 + 4 * num_parts
    flat = struct.unpack_from(f"<{2 * num_points}d", data, pts_off)
    points = list(zip(flat[0::2], flat[1::2], strict=True))
    if parts and (parts[0] != 0 or any(b < a for a, b in zip(parts, parts[1:], strict=False))):
        raise ShpError("Polygon 부분 시작 인덱스가 올바르지 않다")
    if parts and parts[-1] >= num_points:
        raise ShpError("Polygon 부분 인덱스가 점 개수를 넘는다")
    bounds = parts + [num_points]
    return tuple(tuple(points[a:b]) for a, b in zip(bounds[:-1], bounds[1:], strict=True))


# ---------------------------------------------------------------- 코드정의표


def _norm(text: str) -> str:
    """머리글 비교용: 공백을 모두 뗀다."""
    return "".join(text.split())


def _find_header(sheet: Sheet, label: str) -> int:
    """1행에서 머리글 문자열(공백 무시)이 있는 열 번호를 찾는다."""
    target = _norm(label)
    for col in range(1, sheet.max_col + 1):
        if _norm(sheet.text(1, col)) == target:
            return col
    raise ShpError(f"코드정의표에 머리글이 없다: {label}")


def _clean(text: str) -> str:
    """줄바꿈·연속 공백을 한 칸으로 줄인다."""
    return " ".join(text.split())


def read_codebook(xlsx_path: Path) -> CodeBook:
    """코드정의표 xlsx 의 두 시트를 읽어 코드 → 이름 표를 만든다.

    세로 병합 칸은 빈 칸이므로 위 값을 이어받는다. 열은 머리글 문자열로 찾는다.

    Args:
        xlsx_path: 코드정의표 xlsx 경로.

    Returns:
        CodeBook.

    Raises:
        ShpError: 머리글을 찾지 못할 때.
    """
    s1 = read_sheet(xlsx_path, 0)
    big_c = _find_header(s1, "사업유형 대분류 한글명")
    lcode_c = _find_header(s1, "LCLAS_CL")
    mid_c = _find_header(s1, "사업유형 중분류 한글명")
    small_c = _find_header(s1, "사업유형 소분류 한글명")
    scode_c = _find_header(s1, "SCLAS_CL")
    lclas: dict[str, str] = {}
    sclas: dict[str, str] = {}
    big = mid = ""
    for row in range(2, s1.max_row + 1):
        big = _clean(s1.text(row, big_c)) or big
        mid = _clean(s1.text(row, mid_c)) or mid
        lcode = s1.text(row, lcode_c).strip()
        scode = s1.text(row, scode_c).strip()
        if _CODE_RE.match(lcode):
            lclas.setdefault(lcode, big)
        if _CODE_RE.match(scode):
            sclas[scode] = f"{big}/{mid}/{_clean(s1.text(row, small_c))}"

    s2 = read_sheet(xlsx_path, 1)
    biz_c = _find_header(s2, "사업구분")
    pmid_c = _find_header(s2, "중분류")
    pcode_c = _find_header(s2, "PROPEL_CD")
    pname_c = _find_header(s2, "추진단계코드 한글명칭")
    propel: dict[str, str] = {}
    biz = pmid = ""
    for row in range(2, s2.max_row + 1):
        biz = _clean(s2.text(row, biz_c)) or biz
        pmid = _clean(s2.text(row, pmid_c)) or pmid
        code = s2.text(row, pcode_c).strip()
        if _CODE_RE.match(code):
            propel[code] = f"{biz}/{pmid}/{_clean(s2.text(row, pname_c))}"
    return CodeBook(sclas=sclas, lclas=lclas, propel=propel)


# ---------------------------------------------------------------- 묶음 zip


def _real_name(info: zipfile.ZipInfo) -> str:
    """zip 안 이름을 실제 이름으로 되살린다(cp437 로 읽힌 cp949 바이트 → cp949)."""
    try:
        return info.filename.encode("cp437").decode("cp949")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def _find_one(names: dict[str, str], suffix: str) -> str:
    """확장자가 suffix 인 파일이 정확히 하나인지 확인하고 zip 안 이름을 준다."""
    hits = [k for k in names if k.lower().endswith(suffix)]
    if len(hits) != 1:
        raise ShpError(f"zip 안에서 {suffix} 파일이 {len(hits)}개다 (1개여야 한다)")
    return names[hits[0]]


def load_bundle(zip_path: Path) -> tuple[list[Record], CodeBook, str]:
    """경계 zip 을 읽어 레코드·코드표·prj 원문을 준다.

    Args:
        zip_path: 경계 자료 zip 경로.

    Returns:
        (레코드 목록, 코드정의표, prj 원문).

    Raises:
        ShpError: 파일이 빠졌거나 DBF·SHP 개수가 다를 때.
    """
    with zipfile.ZipFile(zip_path) as zf:
        names = {_real_name(info): info.filename for info in zf.infolist()}
        shp_data = zf.read(_find_one(names, ".shp"))
        dbf_data = zf.read(_find_one(names, ".dbf"))
        prj_text = zf.read(_find_one(names, ".prj")).decode("utf-8", errors="replace")
        xlsx_data = zf.read(_find_one(names, ".xlsx"))
    rows = _dbf_rows(dbf_data)
    shapes = read_shp(shp_data)
    if len(rows) != len(shapes):
        raise ShpError(f"DBF {len(rows)} 행과 SHP {len(shapes)} 도형이 다르다")
    with tempfile.TemporaryDirectory() as tmp:
        xlsx_path = Path(tmp) / "codebook.xlsx"
        xlsx_path.write_bytes(xlsx_data)
        book = read_codebook(xlsx_path)
    records = [
        Record(attrs=attrs, rings=rings)
        for (deleted, attrs), rings in zip(rows, shapes, strict=True)
        if not deleted
    ]
    return records, book, prj_text
