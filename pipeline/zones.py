"""서울시 정비사업 추진현황 엑셀(시트 한 장)을 구역 목록으로 바꾸는 모듈.

열은 위치(문자)가 아니라 머리글 문자열로 찾는다. 병합된 상위 머리글 아래의 하위 머리글은
상위 머리글의 병합 범위 안에서 찾는다.
"""

from __future__ import annotations

import argparse
import calendar
import datetime
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

from pipeline.fetch import DEFAULT_CACHE, VERSIONS_FILE
from pipeline.xlsx import Sheet, excel_date, read_sheet

STAGES: Final = (
    "designated",
    "committee",
    "association",
    "design_review",
    "project",
    "disposal",
    "construction",
)
STAGE_LABELS: Final = {
    "구역지정": "designated",
    "추진위": "committee",
    "조합설립": "association",
    "건축심의": "design_review",
    "사업시행": "project",
    "관리처분": "disposal",
    "착공": "construction",
}
BIZ_KINDS: Final = {
    "주택정비형 재개발": "redev",
    "도시정비형 재개발": "redev",
    "공동주택재건축": "rebuild",
    "아파트지구재건축": "rebuild",
    "단독주택재건축": "rebuild",
}
DATE_KEYS: Final = (
    "zone_first",
    "zone_last",
    "committee",
    "association",
    "design_review",
    "project_first",
    "project_last",
    "disposal_first",
    "disposal_last",
    "move_start",
    "move_end",
    "construction",
)

# 날짜 허용 범위. 계약은 1990 이었으나 실제 자료(2026.06)에 1973~1983 구역지정일이 28건 있어 1960 으로 낮춤.
DATE_MIN: Final = datetime.date(1960, 1, 1)
DATE_MAX: Final = datetime.date(2100, 1, 1)
DATA_FIRST_ROW: Final = 5
# 날짜 칸에서 "없음"을 뜻하는 자리표시 문자열
_PLACEHOLDERS: Final = frozenset({"-", "–", "—", "―"})

# 머리글 문자열(공백 제거 후) -> 열 이름. 1~4행 어디에 있어도 된다.
_SIMPLE_HEADERS: Final = {
    "code": "CODE",
    "seq": "순번",
    "gu": "자치구",
    "zone": "구역명",
    "lot": "위치1(지번주소)",
    "road": "위치2(도로명주소)",
    "public": "공공/민간",
    "promo": "일반/재촉지구",
    "biz": "사업유형",
    "stage": "사업추진단계",
    "existing": "기존가구수(멸실량)",
    "hh_total": "총합계",
    "hh_sale": "분양",
    "hh_rent": "임대",
}
# 날짜 열: (상위 머리글 접두어, 하위 머리글 또는 None). 하위가 None 이면 상위 머리글의 첫 열이다.
_DATE_HEADERS: Final[dict[str, tuple[str, str | None]]] = {
    "zone_first": ("구역지정", "최초"),
    "zone_last": ("구역지정", "변경(최종)"),
    "committee": ("추진위", None),
    "association": ("조합설립", None),
    "design_review": ("건축심의", None),
    "project_first": ("사업시행", "최초"),
    "project_last": ("사업시행", "변경(최종)"),
    "disposal_first": ("관리처분", "최초"),
    "disposal_last": ("관리처분", "변경(최종)"),
    "move_start": ("이주", "이주시작일"),
    "move_end": ("이주", "이주종료일"),
    "construction": ("착공", None),
}
_DATE_PARENT_ROW: Final = 3
_DATE_SUB_ROW: Final = 4
_HEADER_ROWS: Final = (1, 2, 3, 4)
_LOT_GU_PREFIX: Final = re.compile(r"^[가-힣]+구\s+")
_LOT_RE: Final = re.compile(
    r"^(?P<dong>[가-힣]+(?:\d*(?:동|가|로))+)\s*(?P<san>산)?\s*(?P<bon>\d+)(?:\s*-\s*(?P<bu>\d+))?"
)
_AS_OF_RE: Final = re.compile(r"(\d{2})\.(\d{1,2})월말")


@dataclass(frozen=True)
class Lot:
    """지번 한 개. 예: 수송동 146-12 -> Lot("수송동", False, 146, 12)."""

    dong: str
    san: bool
    bon: int
    bu: int


@dataclass(frozen=True)
class Zone:
    """정비구역 한 곳. 날짜는 ISO 문자열이며 값이 있는 것만 dates 에 든다."""

    code: int
    seq: int
    sgg: str
    name: str
    lot_text: str
    road_text: str
    public: bool
    promo: bool
    biz_type: str
    kind: str
    stage: str
    dates: dict[str, str]
    existing_households: int | None
    households: int | None
    households_sale: int | None
    households_rental: int | None


class HeaderError(ValueError):
    """필요한 머리글을 엑셀에서 찾지 못했을 때 던지는 오류."""


def _squash(text: str) -> str:
    """공백·줄바꿈을 모두 지운다. 머리글·값 비교에 쓴다."""
    return re.sub(r"\s+", "", text)


def _row_error(row: int, message: str) -> ValueError:
    """행 번호를 붙인 ValueError 를 만든다."""
    return ValueError(f"{row}행: {message}")


def _merge_rects(sheet: Sheet) -> dict[tuple[int, int], tuple[int, int, int, int]]:
    """병합에 속한 각 칸이 자기 병합 범위(r1, c1, r2, c2)를 찾을 수 있게 표를 만든다."""
    rects: dict[tuple[int, int], tuple[int, int, int, int]] = {}
    for r1, c1, r2, c2 in sheet.merges:
        for row in range(r1, r2 + 1):
            for col in range(c1, c2 + 1):
                rects[(row, col)] = (r1, c1, r2, c2)
    return rects


def _header_text(
    sheet: Sheet, rects: Mapping[tuple[int, int], tuple[int, int, int, int]], row: int, col: int
) -> str:
    """머리글 칸의 글자(공백 제거)를 돌려준다. 병합된 칸이면 병합 맨 왼쪽 칸의 글자를 쓴다."""
    rect = rects.get((row, col))
    if rect is None:
        return _squash(sheet.text(row, col))
    return _squash(sheet.text(rect[0], rect[1]))


def _find_simple(
    sheet: Sheet, rects: Mapping[tuple[int, int], tuple[int, int, int, int]], label: str
) -> int | None:
    """1~4행에서 머리글 문자열이 같은 열을 찾는다.

    Raises:
        HeaderError: 같은 머리글이 서로 다른 열에 두 번 이상 있는 경우(어느 열인지 모호하다).
    """
    target = _squash(label)
    found: set[int] = set()
    for row in _HEADER_ROWS:
        for col in range(1, sheet.max_col + 1):
            if _header_text(sheet, rects, row, col) == target:
                # 병합된 머리글은 병합의 맨 왼쪽 열 하나로 센다
                rect = rects.get((row, col))
                found.add(rect[1] if rect is not None else col)
    if len(found) > 1:
        raise HeaderError(f"머리글 '{label}' 이 여러 열에 있다: {sorted(found)}")
    return min(found) if found else None


def _find_date(
    sheet: Sheet, rects: Mapping[tuple[int, int], tuple[int, int, int, int]], key: str
) -> int | None:
    """날짜 열을 찾는다. 상위 머리글(3행)의 병합 범위 안에서 하위 머리글(4행)을 찾는다.

    Raises:
        HeaderError: 상위 머리글이 여러 곳에 있거나, 하위 머리글이 없어야 할 열이 여러 열로 나뉜 경우.
    """
    parent, sub = _DATE_HEADERS[key]
    spans: set[tuple[int, int]] = set()
    for col in range(1, sheet.max_col + 1):
        if _header_text(sheet, rects, _DATE_PARENT_ROW, col).startswith(parent):
            rect = rects.get((_DATE_PARENT_ROW, col))
            spans.add((rect[1], rect[3]) if rect is not None else (col, col))
    if not spans:
        return None
    if len(spans) > 1:
        raise HeaderError(f"날짜 머리글 '{parent}' 이 여러 곳에 있다: {sorted(spans)}")
    span_start, span_end = spans.pop()
    if sub is None:
        # 하위 머리글 없이 한 열이어야 한다 — 여러 열로 나뉘었으면 어느 열인지 모호하다
        if span_end != span_start:
            raise HeaderError(f"날짜 머리글 '{parent}' 이 {span_end - span_start + 1}개 열로 나뉘었다")
        return span_start
    for sub_col in range(span_start, span_end + 1):
        if _header_text(sheet, rects, _DATE_SUB_ROW, sub_col) == _squash(sub):
            return sub_col
    return None


def _resolve_columns(sheet: Sheet) -> dict[str, int]:
    """모든 필요한 열 번호를 머리글로 찾는다.

    Raises:
        HeaderError: 머리글을 하나라도 찾지 못한 경우.
    """
    rects = _merge_rects(sheet)
    columns: dict[str, int] = {}
    missing: list[str] = []
    for key, label in _SIMPLE_HEADERS.items():
        found = _find_simple(sheet, rects, label)
        if found is None:
            missing.append(label)
        else:
            columns[key] = found
    for key, (parent, sub) in _DATE_HEADERS.items():
        found = _find_date(sheet, rects, key)
        if found is None:
            missing.append(f"{parent}/{sub}" if sub else parent)
        else:
            columns[key] = found
    if missing:
        raise HeaderError(f"머리글을 찾을 수 없다: {', '.join(missing)}")
    return columns


def parse_as_of(sheet_name: str) -> datetime.date:
    """시트 이름에서 기준일(월말)을 읽는다. 예: "`26.6월말 기준_..." -> 2026-06-30.

    Args:
        sheet_name: 시트 이름.

    Returns:
        해당 월의 마지막 날.

    Raises:
        ValueError: 기준일을 읽을 수 없는 경우.
    """
    match = _AS_OF_RE.search(sheet_name)
    if match is None:
        raise ValueError(f"시트 이름에서 기준일을 읽을 수 없다: {sheet_name!r}")
    year = 2000 + int(match.group(1))
    month = int(match.group(2))
    if not 1 <= month <= 12:
        raise ValueError(f"잘못된 월: {sheet_name!r}")
    return datetime.date(year, month, calendar.monthrange(year, month)[1])


def parse_lot(text: str) -> Lot | None:
    """지번 문자열을 Lot 으로 바꾼다. 앞에 자치구 이름이 붙어 있으면 건너뛴다.

    Args:
        text: 지번 주소 (예: "수송동146-12", "홍제동 산1-5 일대").

    Returns:
        Lot 또는 읽을 수 없으면 None.
    """
    stripped = _LOT_GU_PREFIX.sub("", text.strip(), count=1)
    match = _LOT_RE.match(stripped)
    if match is None:
        return None
    return Lot(
        dong=match.group("dong"),
        san=match.group("san") is not None,
        bon=int(match.group("bon")),
        bu=int(match.group("bu")) if match.group("bu") else 0,
    )


def _text_value(sheet: Sheet, row: int, col: int) -> str:
    """셀 글자를 가져온다. 안쪽 공백은 한 칸으로 줄인다."""
    return " ".join(sheet.text(row, col).split())


def _required_int(sheet: Sheet, row: int, col: int, label: str) -> int:
    """정수가 필요한 칸을 읽는다. 값이 없거나 정수가 아니면 ValueError."""
    value = sheet.get(row, col)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    raise _row_error(row, f"{label} 값이 정수가 아니다: {value!r}")


def _optional_int(sheet: Sheet, row: int, col: int, label: str) -> int | None:
    """비어 있을 수 있는 세대수 칸을 읽는다. 빈 칸은 None, 0 은 0."""
    value = sheet.get(row, col)
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().replace(",", "").isdigit():
        return int(value.strip().replace(",", ""))
    raise _row_error(row, f"{label} 값이 숫자가 아니다: {value!r}")


def _date_value(sheet: Sheet, row: int, col: int, label: str) -> str | None:
    """날짜 칸을 ISO 문자열로 바꾼다. 빈 칸이나 자리표시(-)는 None."""
    value = sheet.get(row, col)
    if value is None:
        return None
    if isinstance(value, str):
        if value.strip() in _PLACEHOLDERS:
            return None
        raise _row_error(row, f"{label} 날짜 칸이 엑셀 날짜 숫자가 아니다: {value!r}")
    date = excel_date(value)
    if not DATE_MIN <= date <= DATE_MAX:
        raise _row_error(row, f"{label} 날짜가 허용 범위(1960~2100) 밖이다: {date.isoformat()}")
    return date.isoformat()


def _parse_row(
    sheet: Sheet, row: int, cols: Mapping[str, int], biz_kinds: Mapping[str, str], stages: Mapping[str, str]
) -> Zone:
    """자료 한 행을 Zone 으로 만든다."""
    public_text = _squash(sheet.text(row, cols["public"]))
    if public_text not in ("공공", "민간"):
        raise _row_error(row, f"공공/민간 값이 표에 없다: {sheet.text(row, cols['public'])!r}")
    promo_text = _squash(sheet.text(row, cols["promo"]))
    if promo_text not in ("재촉", "일반"):
        raise _row_error(row, f"일반/재촉지구 값이 표에 없다: {sheet.text(row, cols['promo'])!r}")
    biz_text = _text_value(sheet, row, cols["biz"])
    kind = biz_kinds.get(_squash(biz_text))
    if kind is None:
        raise _row_error(row, f"사업유형 값이 표에 없다: {biz_text!r}")
    stage_text = _squash(sheet.text(row, cols["stage"]))
    stage = stages.get(stage_text)
    if stage is None:
        raise _row_error(row, f"사업추진단계 값이 표에 없다: {sheet.text(row, cols['stage'])!r}")

    dates: dict[str, str] = {}
    for key in DATE_KEYS:
        iso = _date_value(sheet, row, cols[key], key)
        if iso is not None:
            dates[key] = iso

    return Zone(
        code=_required_int(sheet, row, cols["code"], "CODE"),
        seq=_required_int(sheet, row, cols["seq"], "순번"),
        sgg=sheet.text(row, cols["gu"]),
        name=sheet.text(row, cols["zone"]),
        lot_text=sheet.text(row, cols["lot"]),
        road_text=sheet.text(row, cols["road"]),
        public=public_text == "공공",
        promo=promo_text == "재촉",
        biz_type=biz_text,
        kind=kind,
        stage=stage,
        dates=dates,
        existing_households=_optional_int(sheet, row, cols["existing"], "기존 가구수"),
        households=_optional_int(sheet, row, cols["hh_total"], "총합계"),
        households_sale=_optional_int(sheet, row, cols["hh_sale"], "분양"),
        households_rental=_optional_int(sheet, row, cols["hh_rent"], "임대"),
    )


def parse_zones(sheet: Sheet) -> list[Zone]:
    """추진현황 시트의 자료(5행부터)를 Zone 목록으로 바꾼다.

    자치구와 구역명이 모두 빈 행은 건너뛴다.

    Args:
        sheet: read_sheet 로 읽은 시트.

    Returns:
        시트 순서대로 정렬된 Zone 목록.

    Raises:
        HeaderError: 필요한 머리글을 찾지 못한 경우.
        ValueError: 값이 표에 없거나 형식이 맞지 않거나 CODE 가 중복된 경우.
    """
    cols = _resolve_columns(sheet)
    biz_kinds = {_squash(k): v for k, v in BIZ_KINDS.items()}
    stages = {_squash(k): v for k, v in STAGE_LABELS.items()}
    zones: list[Zone] = []
    seen: dict[int, int] = {}
    for row in range(DATA_FIRST_ROW, sheet.max_row + 1):
        if not sheet.text(row, cols["gu"]) and not sheet.text(row, cols["zone"]):
            continue
        zone = _parse_row(sheet, row, cols, biz_kinds, stages)
        if zone.code in seen:
            raise _row_error(row, f"CODE {zone.code} 가 {seen[zone.code]}행과 중복된다")
        seen[zone.code] = row
        zones.append(zone)
    return zones


def zones_document(zones: Sequence[Zone], as_of: datetime.date, source: str) -> dict[str, Any]:
    """구역 목록을 저장할 문서(dict)로 만든다. 구역은 code 오름차순.

    Args:
        zones: 구역 목록.
        as_of: 자료 기준일.
        source: 원본 파일 이름 등 출처 표시.

    Returns:
        {"as_of", "source", "count", "zones"} 문서.
    """
    ordered = sorted(zones, key=lambda z: z.code)
    return {
        "as_of": as_of.isoformat(),
        "source": source,
        "count": len(ordered),
        "zones": [asdict(zone) for zone in ordered],
    }


def dump_json(doc: Mapping[str, Any]) -> str:
    """문서를 같은 입력이면 바이트가 같은 JSON 문자열로 바꾼다.

    Args:
        doc: JSON 으로 바꿀 문서.

    Returns:
        끝에 개행이 붙은 JSON 문자열.
    """
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=1) + "\n"


def build_zones_file(xlsx_path: Path, out_path: Path, source: str) -> int:
    """엑셀을 읽어 구역 문서를 쓴다. 내용이 같으면 파일을 다시 쓰지 않는다.

    Args:
        xlsx_path: 추진현황 엑셀 경로.
        out_path: 쓸 JSON 경로.
        source: 문서에 남길 출처(원본 파일 이름).

    Returns:
        구역 수.
    """
    sheet = read_sheet(xlsx_path)
    zones = parse_zones(sheet)
    text = dump_json(zones_document(zones, parse_as_of(sheet.name), source))
    if not out_path.is_file() or out_path.read_text(encoding="utf-8") != text:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    return len(zones)


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m pipeline.zones` — 캐시의 최신 추진현황 엑셀로 data/zones_status.json 을 만든다.

    Args:
        argv: 명령행 인자. None 이면 sys.argv 를 쓴다.

    Returns:
        종료 코드.
    """
    parser = argparse.ArgumentParser(description="추진현황 엑셀 → 구역 표")
    parser.add_argument("--xlsx", type=Path, help="엑셀 경로 (없으면 캐시 versions.json 의 status)")
    parser.add_argument("--out", type=Path, default=Path("data/zones_status.json"))
    args = parser.parse_args(argv)
    xlsx_path: Path | None = args.xlsx
    source = xlsx_path.name if xlsx_path else ""
    if xlsx_path is None:
        versions = json.loads((DEFAULT_CACHE / VERSIONS_FILE).read_text(encoding="utf-8"))
        entry = versions["status"]
        xlsx_path = DEFAULT_CACHE / str(entry["file"])
        source = str(entry["name"])
    count = build_zones_file(xlsx_path, args.out, source)
    print(f"구역 {count}개 -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
