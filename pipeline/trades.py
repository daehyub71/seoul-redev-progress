"""서울시 부동산 실거래가(OA-21275)를 구역별 요약으로 바꾸는 모듈.

오픈API 행을 받아 캐시(`~/.cache/seoul-redev-progress/trades`)에 연도 · 구별로 둔다.
지번을 주소 색인으로 좌표로 바꿔 구역 도형 안에 든 거래만 센다.
결과(data/trades_index.json · data/trades/{zone_id}.json)에는 구역별 요약과 지번 목록만 들어가며,
건물명 · 동 · 호는 넣지 않는다(F25, D23 · D24).
"""

from __future__ import annotations

import argparse
import datetime
import importlib
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from pipeline.boundary import contains
from pipeline.fetch import DEFAULT_CACHE
from pipeline.match import SGG_CODES, dong_variants
from pipeline.zones import parse_lot

ROOT: Final[Path] = Path(__file__).resolve().parent.parent
SERVICE: Final[str] = "tbLnOpendataRtmsV"
PAGE: Final[int] = 1000
PERIOD_MONTHS: Final[int] = 24
# 장기 기간(개월): 24개월 밖에 추가로 색인에 싣는다(36 · 60 · 120 = 3년 · 5년 · 10년).
LONGER_PERIODS: Final[tuple[int, ...]] = (36, 60, 120)
# 구역 파일이 기준(ZONE_LIMIT_BYTES)을 넘으면 최근 이만큼의 연 단위로 행을 줄여 본다(10 → 7 → 5 → 3년).
TRUNCATE_YEARS: Final[tuple[int, ...]] = (10, 7, 5, 3)
PYEONG_M2: Final[float] = 3.3058
MIN_BAND_N: Final[int] = 5
BANDS: Final[tuple[str, ...]] = ("new10", "mid11_30", "old31", "detached")
CACHE_DIR: Final[Path] = DEFAULT_CACHE.parent / "trades"
KEY_ENV: Final[str] = "SEOUL_OPENAPI_KEY"
SOURCE_NAME: Final[str] = "서울 열린데이터광장 OA-21275"
MOLIT_SOURCE_NAME: Final[str] = "국토교통부 실거래가 오픈API(2006~2023년)"
# 서울시 자료는 이 날짜부터 쓴다(SPEC D22). 그 전은 국토부 자료를 쓴다.
OVERLAP_START: Final[str] = "2024-01-01"
REQUEST_INTERVAL_S: Final[float] = 0.3
CURRENT_YEAR_TTL_DAYS: Final[int] = 6
PREVIOUS_YEAR_TTL_DAYS: Final[int] = 31
INDEX_NAME: Final[str] = "trades_index.json"
LEGACY_NAME: Final[str] = "trades.json"
ZONE_DIR_NAME: Final[str] = "trades"
REPORT_NAME: Final[str] = "trades_report.json"
ZONES_NAME: Final[str] = "zones.json"
GEOJSON_NAME: Final[str] = "zones.geojson"
# 소규모 정비 구역(build 가 만든다). 있으면 대형 구역과 합쳐 실거래를 붙인다.
SMALL_ZONES_NAME: Final[str] = "small_zones.json"
SMALL_GEOJSON_NAME: Final[str] = "small_zones.geojson"
SIZE_LIMIT_BYTES: Final[int] = 1_500_000
ZONE_LIMIT_BYTES: Final[int] = 300_000
DEFAULT_ENV_FILE: Final[Path] = ROOT / ".env.local"
DEFAULT_OUT: Final[Path] = ROOT / "data"
# 격자 칸 크기(도). 도형 bbox 를 칸에 나눠 담아 점 하나가 가까운 도형만 본다.
_GRID: Final[float] = 0.005

Transport = Callable[[str], str]
Sleep = Callable[[float], None]
# 출력 글을 토큰으로 나누는 기준(건물명 검사용).
_TOKEN_SPLIT: Final[re.Pattern[str]] = re.compile(r'[\s\-.,()/"{}\[\]:]+')
# (법정동 10자리 코드, 산 여부, 본번, 부번) → (lng, lat) 또는 None
LotGeocode = Callable[[str, bool, int, int], tuple[float, float] | None]


class TradesError(RuntimeError):
    """실거래 받기 · 읽기 실패. 메시지에 인증키를 넣지 않는다."""


@dataclass(frozen=True)
class Trade:
    """실거래 한 건(개인 식별 칸은 뺀 값).

    Attributes:
        date: 계약일 YYYY-MM-DD.
        use: 건물 용도(BLDG_USG).
        amount: 거래 금액(만원).
        area: 건물 면적(㎡). 없으면 None.
        floor: 층. 없으면 None.
        right: 권리 구분(RGHT_SE).
        code: 법정동 코드 10자리(시군구 5 + 읍면동 5).
        san: 산 여부(LOTNO_SE == "2").
        bon: 본번.
        bu: 부번.
        cancelled: 해제 거래 여부.
        lot_kind: 지번구분 원래 값(LOTNO_SE). "1" · "2" 밖이면 좌표를 만들지 않는다.
        land: 대지권면적(㎡). 없으면 None.
        built: 준공(건축) 연도. 없거나 0 이면 None.
        dong: 법정동 이름(지번 글에만 쓴다).
        source: 자료 출처 이름("seoul" · 나중에 "molit").
    """

    date: str
    use: str
    amount: int
    area: float | None
    floor: int | None
    right: str
    code: str
    san: bool
    bon: int
    bu: int
    cancelled: bool
    lot_kind: str
    land: float | None = None
    built: int | None = None
    dong: str = ""
    source: str = "seoul"


@dataclass(frozen=True)
class SyncReport:
    """캐시 갱신 결과. 항목은 "연도_구코드" 형식이다.

    Attributes:
        fetched: 새로 받은 항목.
        cached: 캐시를 그대로 쓴 항목.
        stale: 받기가 실패해 이전 캐시를 쓴 항목.
        failed: 받기가 실패하고 캐시도 없는 항목.
    """

    fetched: list[str]
    cached: list[str]
    stale: list[str]
    failed: list[str]


@dataclass(frozen=True)
class MolitInput:
    """국토부 캐시에서 만든 거래(2006~2023년). build_document 에 넘긴다.

    Attributes:
        trades: 읽은 거래(지번 없는 단독/다가구 · 연립 포함).
        failures: 버린 행의 사유별 건수.
        no_lot: 좌표를 만들 수 없는 지번 사유별 건수(보고서용).
        fetched_through: 캐시 중 가장 늦게 받은 날짜.
        names: 건물명(aptNm · mhouseNm) 집합. 출력 누출 검사에만 쓴다.
    """

    trades: list[Trade]
    failures: dict[str, int]
    no_lot: dict[str, int]
    fetched_through: str | None
    names: frozenset[str] = frozenset()


class _ParseError(ValueError):
    """행을 읽지 못한 사유(이유 문자열)."""


# ---------- 키 ----------


def mask(text: str, key: str) -> str:
    """텍스트에서 인증키를 가린다.

    Args:
        text: 원문.
        key: 인증키. 비어 있으면 그대로 돌려준다.

    Returns:
        키가 *** 로 바뀐 문자열.
    """
    return text.replace(key, "***") if key else text


def load_key(env_file: Path = DEFAULT_ENV_FILE) -> str:
    """인증키를 읽는다. 환경 변수가 있으면 그것을 먼저 쓴다.

    Args:
        env_file: 키가 든 .env 형식 파일.

    Returns:
        인증키.

    Raises:
        TradesError: 환경 변수와 파일 어디에도 키가 없을 때.
    """
    value = os.environ.get(KEY_ENV, "").strip()
    if not value and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, sep, raw = line.partition("=")
            if sep and name.strip() == KEY_ENV:
                value = raw.strip().strip("'\"").strip()
                break
    if not value:
        raise TradesError(f"{KEY_ENV} 가 없다")
    return value


# ---------- 받기 ----------


def _request_url(key: str, year: int, cgg: str, start: int) -> str:
    """오픈API 요청 주소 한 페이지."""
    end = start + PAGE - 1
    return f"http://openapi.seoul.go.kr:8088/{key}/json/{SERVICE}/{start}/{end}/{year}/{cgg}"


def _parse_body(body: str) -> tuple[str, list[dict[str, Any]], int]:
    """응답 본문을 (결과 코드, 행 목록, 전체 건수)로 바꾼다.

    Raises:
        TradesError: JSON 이 아니거나 결과 코드가 정상(INFO-000 · INFO-200)이 아닐 때.
    """
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        match = re.search(r"<CODE>([^<]+)</CODE>", body)
        code = match.group(1).strip() if match else "알 수 없음"
        raise TradesError(f"응답이 JSON 이 아니다(코드 {code})") from None
    if not isinstance(data, dict):
        raise TradesError("응답 형식이 다르다")
    section = data.get(SERVICE)
    if not isinstance(section, dict):
        section = {}
    result = section.get("RESULT") or data.get("RESULT") or {}
    code = str(result.get("CODE", "")) if isinstance(result, dict) else ""
    message = str(result.get("MESSAGE", "")) if isinstance(result, dict) else ""
    if code == "INFO-200":
        return code, [], 0
    if code != "INFO-000":
        raise TradesError(f"오픈API 오류 {code} {message}".strip())
    rows = section.get("row") or []
    total = int(section.get("list_total_count") or 0)
    return code, [r for r in rows if isinstance(r, dict)], total


def fetch_year_gu(
    key: str,
    year: int,
    cgg: str,
    transport: Transport,
    sleep: Sleep = time.sleep,
) -> list[dict[str, Any]]:
    """한 해 · 한 구의 실거래 행을 전부 받는다(페이지 넘김).

    Args:
        key: 인증키. 오류 메시지에서 가린다.
        year: 계약 연도(RCPT_YR).
        cgg: 시군구 코드 5자리.
        transport: 주소를 받아 본문 문자열을 돌려주는 함수.
        sleep: 요청 사이 대기 함수(테스트에서 바꾼다).

    Returns:
        원본 행(dict) 목록. 자료가 없으면 빈 목록.

    Raises:
        TradesError: 인증 · 서버 · 형식 오류(인증키는 가려진다).
    """
    rows: list[dict[str, Any]] = []
    start = 1
    while True:
        if start > 1:
            sleep(REQUEST_INTERVAL_S)
        try:
            body = transport(_request_url(key, year, cgg, start))
        except TradesError as exc:
            raise TradesError(mask(str(exc), key)) from None
        except Exception as exc:  # 네트워크 오류 메시지에 주소(키)가 섞일 수 있다
            raise TradesError(mask(f"받기 실패: {exc}", key)) from None
        try:
            code, page, total = _parse_body(body)
        except TradesError as exc:
            raise TradesError(mask(str(exc), key)) from None
        if code == "INFO-200":
            break
        rows.extend(page)
        if not page or len(page) < PAGE or len(rows) >= total:
            break
        start += PAGE
    return rows


def _write_cache(path: Path, fetched: str, rows: list[dict[str, Any]]) -> None:
    """캐시 파일을 쓴다(임시 파일 → 이름 바꾸기)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"fetched": fetched, "rows": rows}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _read_cache_file(path: Path) -> tuple[str, list[dict[str, Any]]] | None:
    """캐시 파일을 읽는다. 없거나 깨졌으면 None."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return str(data["fetched"]), list(data["rows"])
    except (ValueError, KeyError, TypeError):
        return None


def _needs_fetch(year: int, fetched: str, today: datetime.date) -> bool:
    """캐시를 다시 받을지 정한다.

    API 에 "바뀐 것만" 묻는 방법이 없어 (접수연도, 구) 파일 단위로 다시 받는다. 새 신고는 올해 파일에
    쌓이므로 올해는 6일마다, 해제 신고는 이미 있는 행에 뒤늦게 붙으므로 지난해는 31일마다 받는다.
    그보다 오래된 해는 다시 받지 않는다.
    """
    age = (today - datetime.date.fromisoformat(fetched)).days
    if year >= today.year:
        return age > CURRENT_YEAR_TTL_DAYS
    if year == today.year - 1:
        return age > PREVIOUS_YEAR_TTL_DAYS
    return False


def sync(
    key: str,
    years: Sequence[int],
    cggs: Sequence[str],
    transport: Transport,
    today: datetime.date,
    cache_dir: Path,
    sleep: Sleep = time.sleep,
) -> SyncReport:
    """연도 · 구별 캐시를 필요한 만큼 채운다.

    받기가 실패하면 이전 캐시를 쓰고 보고서에 적는다. 이전 캐시도 없으면 실패 목록에 든다.

    Args:
        key: 인증키.
        years: 받을 연도 목록.
        cggs: 시군구 코드 목록.
        transport: 주소 → 본문 함수.
        today: 기준 날짜.
        cache_dir: 캐시 폴더.
        sleep: 요청 사이 대기 함수.

    Returns:
        갱신 결과 보고서.
    """
    fetched: list[str] = []
    cached: list[str] = []
    stale: list[str] = []
    failed: list[str] = []
    for year in years:
        for cgg in cggs:
            name = f"{year}_{cgg}"
            path = cache_dir / f"{name}.json"
            previous = _read_cache_file(path)
            if previous is not None and not _needs_fetch(year, previous[0], today):
                cached.append(name)
                continue
            try:
                rows = fetch_year_gu(key, year, cgg, transport, sleep=sleep)
            except TradesError:
                if previous is not None:
                    stale.append(name)
                else:
                    failed.append(name)
                continue
            _write_cache(path, today.isoformat(), rows)
            fetched.append(name)
    return SyncReport(fetched=fetched, cached=cached, stale=stale, failed=failed)


def read_cache(cache_dir: Path, years: Sequence[int], cggs: Sequence[str]) -> list[dict[str, Any]]:
    """캐시에 있는 원본 행을 모두 모은다(없는 파일은 건너뛴다).

    Args:
        cache_dir: 캐시 폴더.
        years: 연도 목록.
        cggs: 시군구 코드 목록.

    Returns:
        원본 행 목록.
    """
    rows: list[dict[str, Any]] = []
    for year in years:
        for cgg in cggs:
            loaded = _read_cache_file(cache_dir / f"{year}_{cgg}.json")
            if loaded is not None:
                rows.extend(loaded[1])
    return rows


def cache_fetched_through(cache_dir: Path, years: Sequence[int], cggs: Sequence[str]) -> str | None:
    """캐시 파일 중 가장 늦게 받은 날짜(YYYY-MM-DD). 파일이 없으면 None."""
    dates = [
        loaded[0]
        for year in years
        for cgg in cggs
        if (loaded := _read_cache_file(cache_dir / f"{year}_{cgg}.json")) is not None
    ]
    return max(dates) if dates else None


# ---------- 행 읽기 ----------


def _text(row: Mapping[str, Any], key: str) -> str:
    """칸을 문자열로 읽는다(없으면 빈 문자열)."""
    value = row.get(key)
    return "" if value is None else str(value).strip()


def _number(row: Mapping[str, Any], key: str) -> float | None:
    """숫자 칸을 읽는다. 빈 값은 None, 읽지 못하면 _ParseError."""
    value = row.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise _ParseError("숫자") from None



def _positive_or_none(value: float | None) -> float | None:
    """0 이하 면적(아파트의 대지지분 0 등)은 값이 없는 것으로 본다."""
    return value if value is not None and value > 0 else None

def _optional_number(row: Mapping[str, Any], key: str) -> float | None:
    """숫자 칸을 읽되, 읽지 못하면 None(없는 칸을 이유로 행을 버리지 않는다)."""
    try:
        return _number(row, key)
    except _ParseError:
        return None


def _date_iso(text: str) -> str:
    """YYYYMMDD 를 YYYY-MM-DD 로. 형식이 다르면 _ParseError."""
    if not re.fullmatch(r"\d{8}", text):
        raise _ParseError("날짜")
    try:
        return datetime.date(int(text[:4]), int(text[4:6]), int(text[6:])).isoformat()
    except ValueError:
        raise _ParseError("날짜") from None


def _parse(row: Mapping[str, Any]) -> tuple[Trade | None, str]:
    """행 하나를 읽는다. 실패하면 (None, 이유)."""
    try:
        date = _date_iso(_text(row, "CTRT_DAY"))
        amount_value = _number(row, "THING_AMT")
        if amount_value is None or amount_value <= 0:
            raise _ParseError("금액")
        use = _text(row, "BLDG_USG")
        if not use:
            raise _ParseError("용도")
        cgg = _text(row, "CGG_CD")
        stdg = _text(row, "STDG_CD")
        if not (re.fullmatch(r"\d{5}", cgg) and re.fullmatch(r"\d{5}", stdg)):
            raise _ParseError("법정동")
        mno = _text(row, "MNO")
        bu_text = _text(row, "SNO")
        # 서울시 단독/다가구는 지번이 비어 온다. 좌표는 없지만 동 참고값에는 쓰므로 버리지 않는다.
        unlotted = use == "단독다가구" and not mno
        if not unlotted and not mno.isdigit():
            raise _ParseError("지번")
        if bu_text and not bu_text.isdigit():
            raise _ParseError("지번")
        area = _number(row, "ARCH_AREA")
        floor_value = _number(row, "FLR")
        floor = None if floor_value is None else int(round(floor_value))
        lot_kind = "" if unlotted else _text(row, "LOTNO_SE")
        built_value = _optional_number(row, "ARCH_YR")
        trade = Trade(
            date=date,
            use=use,
            amount=int(round(amount_value)),
            area=area,
            floor=floor,
            right=_text(row, "RGHT_SE"),
            code=cgg + stdg,
            san=lot_kind == "2",
            bon=0 if unlotted else int(mno),
            bu=int(bu_text) if bu_text and not unlotted else 0,
            cancelled=bool(_text(row, "RTRCN_DAY")),
            lot_kind=lot_kind,
            land=_positive_or_none(_optional_number(row, "LAND_AREA")),
            built=None if not built_value else int(round(built_value)),
            dong=_text(row, "STDG_NM"),
            source="seoul",
        )
    except _ParseError as exc:
        return None, str(exc)
    return trade, ""


def parse_row(row: Mapping[str, Any]) -> Trade | None:
    """실거래 행 하나를 Trade 로 읽는다.

    Args:
        row: 오픈API 원본 행.

    Returns:
        Trade, 또는 필수 칸이 없거나 형식이 이상하면 None.
    """
    return _parse(row)[0]


def parse_rows(rows: Sequence[Mapping[str, Any]]) -> tuple[list[Trade], dict[str, int]]:
    """여러 행을 읽고 실패 이유별 건수를 센다.

    Args:
        rows: 원본 행 목록.

    Returns:
        (읽은 거래 목록, {이유: 건수}).
    """
    trades: list[Trade] = []
    failures: Counter[str] = Counter()
    for row in rows:
        trade, reason = _parse(row)
        if trade is None:
            failures[reason] += 1
        else:
            trades.append(trade)
    return trades, dict(sorted(failures.items()))


# ---------- 구역 도형 ----------


@dataclass(frozen=True)
class _Shape:
    """구역 도형 한 덩어리(고리 목록 + bbox)."""

    zone_id: str
    rings: tuple[tuple[tuple[float, float], ...], ...]
    bbox: tuple[float, float, float, float]


class _ZoneIndex:
    """도형을 격자 칸에 나눠 담은 찾기 색인."""

    def __init__(self, zones_geojson: Mapping[str, Any]) -> None:
        self._cells: dict[tuple[int, int], list[_Shape]] = {}
        for feature in zones_geojson.get("features", []):
            zone_id = str(feature["properties"]["id"])
            geom = feature["geometry"]
            if geom["type"] == "Polygon":
                polys = [geom["coordinates"]]
            elif geom["type"] == "MultiPolygon":
                polys = list(geom["coordinates"])
            else:
                continue
            for poly in polys:
                rings = tuple(tuple((float(x), float(y)) for x, y in ring) for ring in poly)
                shape = _Shape(zone_id, rings, _bbox(rings))
                self._add(shape)

    def _add(self, shape: _Shape) -> None:
        """도형 bbox 가 걸치는 격자 칸마다 넣는다."""
        min_x, min_y, max_x, max_y = shape.bbox
        for cx in range(math.floor(min_x / _GRID), math.floor(max_x / _GRID) + 1):
            for cy in range(math.floor(min_y / _GRID), math.floor(max_y / _GRID) + 1):
                self._cells.setdefault((cx, cy), []).append(shape)

    def zones_at(self, lng: float, lat: float) -> list[str]:
        """점이 드는 구역 id 목록(정렬, 중복 없음)."""
        found: set[str] = set()
        for shape in self._cells.get((math.floor(lng / _GRID), math.floor(lat / _GRID)), []):
            min_x, min_y, max_x, max_y = shape.bbox
            if not (min_x <= lng <= max_x and min_y <= lat <= max_y):
                continue
            if contains(shape.rings, lng, lat):
                found.add(shape.zone_id)
        return sorted(found)


def _bbox(rings: Sequence[Sequence[tuple[float, float]]]) -> tuple[float, float, float, float]:
    """고리들의 경계 상자."""
    xs = [x for ring in rings for x, _ in ring]
    ys = [y for ring in rings for _, y in ring]
    return min(xs), min(ys), max(xs), max(ys)


# ---------- 행 도움 함수 ----------


def lot_text(t: Trade) -> str:
    """지번 글(예: 「사당동 1033-7」, 산이면 「사당동 산 12-3」)을 만든다.

    Args:
        t: 거래.

    Returns:
        법정동 이름과 지번을 합친 글.
    """
    number = f"산 {t.bon}" if t.san else str(t.bon)
    if t.bu:
        number = f"{number}-{t.bu}"
    return f"{t.dong} {number}".strip()


def ppp(t: Trade) -> int | None:
    """대지지분 평당가(만원/평). 대지면적이 없거나 0 이하이면 None.

    Args:
        t: 거래.

    Returns:
        반올림한 평당가, 또는 None.
    """
    if t.land is None or t.land <= 0:
        return None
    return round(t.amount / (t.land / PYEONG_M2))


def age_band(t: Trade) -> str | None:
    """연령대 구분. 연립다세대는 계약 연도 - 준공 연도로 나눈다.

    Args:
        t: 거래.

    Returns:
        new10 · mid11_30 · old31(연립다세대), detached(단독다가구), 그 밖이나 준공 연도가 없으면 None.
    """
    if t.use == "단독다가구":
        return "detached"
    if t.use != "연립다세대" or t.built is None:
        return None
    age = int(t.date[:4]) - t.built
    if age <= 10:
        return "new10"
    if age <= 30:
        return "mid11_30"
    return "old31"


# ---------- 요약 ----------


@dataclass(frozen=True)
class _Placed:
    """구역 안에 든 거래와 그 좌표(lng, lat)."""

    trade: Trade
    lng: float
    lat: float


def _dump(doc: Mapping[str, Any]) -> str:
    """같은 입력이면 같은 바이트가 나오는 JSON 텍스트(끝 줄바꿈 포함)."""
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def _shift_months(end: datetime.date, back: int) -> datetime.date:
    """끝 달에서 back 달 앞 달의 1일."""
    index = end.year * 12 + end.month - 1 - back
    return datetime.date(index // 12, index % 12 + 1, 1)


def _row_key(t: Trade) -> tuple[str, int, str, str, float, int, bool]:
    """최신순 정렬 키(같은 값이면 항상 같은 순서)."""
    floor = -999 if t.floor is None else t.floor
    return (t.date, t.amount, lot_text(t), t.use, t.area or 0.0, floor, t.cancelled)


def _median_of_ppp(trades: Sequence[Trade], use: str) -> int | None:
    """용도별 대지지분 평당가 중앙값(없으면 None)."""
    values = [v for t in trades if t.use == use for v in [ppp(t)] if v is not None]
    return _median_or_none(values)


def _median_of_trades(trades: Sequence[Trade]) -> int | None:
    """거래들의 평당가 중앙값(평당가가 없는 거래는 뺀다)."""
    values = [v for t in trades for v in [ppp(t)] if v is not None]
    return _median_or_none(values)


def _detached_pool(trades: Sequence[Trade]) -> dict[str, list[Trade]]:
    """단독/다가구 거래를 법정동 코드별로 모은다(해제 제외, 대지면적 있는 것만)."""
    pool: dict[str, list[Trade]] = {}
    for t in trades:
        if t.use == "단독다가구" and not t.cancelled and ppp(t) is not None:
            pool.setdefault(t.code, []).append(t)
    return pool


def _dong_code_table(trades: Sequence[Trade]) -> dict[tuple[str, str], str]:
    """(구 이름, 법정동 이름) → 법정동 코드. 거래에서 본 코드만 쓴다(같은 이름이면 작은 코드)."""
    table: dict[tuple[str, str], str] = {}
    for t in trades:
        gu = SGG_CODES.get(t.code[:5])
        if gu is None or not t.dong:
            continue
        key = (gu, t.dong)
        if key not in table or t.code < table[key]:
            table[key] = t.code
    return table


def _zone_lot_dongs(
    zones_meta: Sequence[Mapping[str, Any]], table: Mapping[tuple[str, str], str]
) -> dict[str, tuple[str, str]]:
    """구역 id → (법정동 코드, 법정동 이름). 대표 지번(lot_text)의 동을 구 이름과 맞춘다.

    지번의 행정동 표기(신정2동)는 법정동(신정동)으로 한 번 더 찾는다.
    """
    found: dict[str, tuple[str, str]] = {}
    for meta in zones_meta:
        zid = str(meta.get("id", ""))
        gu = str(meta.get("sgg", ""))
        lot = parse_lot(str(meta.get("lot_text") or ""))
        if not zid or not gu or lot is None:
            continue
        for dong in dong_variants(lot.dong):
            code = table.get((gu, dong))
            if code is not None:
                found[zid] = (code, dong)
                break
    return found


def _fileless_ok(entry: Mapping[str, Any]) -> bool:
    """구역 파일 없이 색인에만 있어도 되는 항목(기간 안 거래 0건, 최근 거래 없음)."""
    return entry.get("count_24m") == 0 and entry.get("latest") is None


def _median_or_none(values: Sequence[float]) -> int | None:
    """중앙값을 정수로(값이 없으면 None)."""
    return int(round(statistics.median(values))) if values else None


def _period_summary(
    live: Sequence[Trade],
    pool: Sequence[Trade],
    dongs: Sequence[str],
    start: datetime.date | None,
    end: datetime.date | None,
) -> dict[str, Any]:
    """기간 하나의 건수와 대지지분 평당가 밴드(단독/다가구 칸은 법정동 pool 로 본다).

    Args:
        live: 해제 아닌 구역 안 거래.
        pool: 구역이 걸친 법정동의 단독/다가구 거래(해제 제외 · 평당가 있는 것).
        dongs: 단독/다가구 칸에 적을 법정동 이름 목록.
        start: 기간 시작일(포함). None 이면 기간 없음.
        end: 기간 끝일(포함). None 이면 기간 없음.

    Returns:
        {"count": 기간 안 거래 수, "land_ppp": 밴드별 {median, n} 또는 None}.
    """
    in_period = [t for t in live if start is not None and end is not None and start <= _day(t) <= end]
    land_ppp: dict[str, Any] = {}
    for band in BANDS:
        if band == "detached":
            continue
        values = [v for t in in_period if age_band(t) == band for v in [ppp(t)] if v is not None]
        land_ppp[band] = (
            {"median": _median_or_none(values), "n": len(values)} if len(values) >= MIN_BAND_N else None
        )
    pool_in = [t for t in pool if start is not None and end is not None and start <= _day(t) <= end]
    values = [v for t in pool_in for v in [ppp(t)] if v is not None]
    land_ppp["detached"] = (
        {"median": _median_or_none(values), "n": len(values), "scope": "dong", "dongs": list(dongs)}
        if len(values) >= MIN_BAND_N
        else None
    )
    return {"count": len(in_period), "land_ppp": land_ppp}


def _index_entry(
    items: Sequence[_Placed],
    pool: Sequence[Trade],
    dongs: Sequence[str],
    start: datetime.date | None,
    end: datetime.date | None,
) -> dict[str, Any]:
    """구역 하나의 요약(trades_index.json 항목).

    단독/다가구 칸은 구역이 걸친 법정동 전체의 거래(pool)로 본다(D26, 동 참고값).
    count_24m · land_ppp 는 24개월, periods 는 LONGER_PERIODS 개월(끝 달 기준 같은 달력 규칙).
    """
    live = [p.trade for p in items if not p.trade.cancelled]
    main = _period_summary(live, pool, dongs, start, end)
    periods: dict[str, Any] = {}
    for months in LONGER_PERIODS:
        long_start = None if end is None else _shift_months(end, months - 1)
        periods[str(months)] = _period_summary(live, pool, dongs, long_start, end)
    newest = max(live, key=lambda t: (t.date, t.amount), default=None)
    return {
        "count_24m": main["count"],
        "land_ppp": main["land_ppp"],
        "periods": periods,
        "latest": None if newest is None else {"date": newest.date, "amount": newest.amount},
    }


def _day(t: Trade) -> datetime.date:
    """계약일을 날짜로."""
    return datetime.date.fromisoformat(t.date)


def _zone_file(
    zid: str, items: Sequence[_Placed], pool: Sequence[Trade], rows_since: str | None
) -> dict[str, Any]:
    """구역별 파일 문서. rows_since 가 있으면 그 날짜 이후 행만 싣는다(월별 · 지번은 전부).

    rows_from 은 행을 줄였을 때 그 기준 날짜(창 시작 1일, YYYY-MM-DD), 줄이지 않았으면 None.

    월별 ppp_detached 는 법정동 단위 단독/다가구 거래(pool)의 달별 중앙값이다(D26).
    """
    trades = [p.trade for p in items]
    live = [p for p in items if not p.trade.cancelled]
    months = [t.date[:7] for t in trades] + [t.date[:7] for t in pool]
    first = min(months)
    last = max(months)
    first_index = int(first[:4]) * 12 + int(first[5:7]) - 1
    last_index = int(last[:4]) * 12 + int(last[5:7]) - 1
    pool_by_month: dict[str, list[Trade]] = {}
    for t in pool:
        pool_by_month.setdefault(t.date[:7], []).append(t)
    monthly: list[dict[str, Any]] = []
    for index in range(first_index, last_index + 1):
        ym = f"{index // 12:04d}-{index % 12 + 1:02d}"
        in_month = [p.trade for p in live if p.trade.date[:7] == ym]
        monthly.append(
            {
                "ym": ym,
                "n": len(in_month),
                "ppp_multi": _median_of_ppp(in_month, "연립다세대"),
                "ppp_detached": _median_of_trades(pool_by_month.get(ym, [])),
            }
        )
    ordered = sorted(items, key=lambda p: _row_key(p.trade), reverse=True)
    if rows_since is not None:
        ordered = [p for p in ordered if p.trade.date >= rows_since]
    rows = [
        {
            "date": p.trade.date,
            "use": p.trade.use,
            "built": p.trade.built,
            "lot": lot_text(p.trade),
            "floor": p.trade.floor,
            "amount": p.trade.amount,
            "area": p.trade.area,
            "land": p.trade.land,
            "ppp": ppp(p.trade),
            "cancelled": p.trade.cancelled,
        }
        for p in ordered
    ]
    best: dict[tuple[str, bool, int, int], _Placed] = {}
    for p in live:
        key = (p.trade.code, p.trade.san, p.trade.bon, p.trade.bu)
        current = best.get(key)
        if current is None or (p.trade.date, p.trade.amount) > (current.trade.date, current.trade.amount):
            best[key] = p
    lots = sorted(
        (
            {
                "lot": lot_text(p.trade),
                "lat": round(p.lat, 6),
                "lng": round(p.lng, 6),
                "last_amount": p.trade.amount,
                "last_date": p.trade.date,
            }
            for p in best.values()
        ),
        key=lambda item: (item["lot"], item["lat"], item["lng"]),
    )
    return {
        "zone_id": zid,
        "monthly": monthly,
        "detached_scope": "dong",
        "rows": rows,
        "lots": lots,
        "rows_truncated": rows_since is not None,
        "rows_from": rows_since,
    }


def summarize(
    trades: Sequence[Trade],
    zones_geojson: Mapping[str, Any],
    geocode: LotGeocode,
    end: datetime.date | None = None,
    parse_failures: Mapping[str, int] | None = None,
    fetched_through: str | None = None,
    sources: Sequence[Mapping[str, Any]] | None = None,
    zones_meta: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """거래 목록을 출력 파일 텍스트와 보고서로 바꾼다.

    해제 거래도 구역 파일 목록에 남기고(취소선 표시용), 통계(건수 · 평당가 · 최근 거래)에서만 뺀다.
    구역 안 거래가 없어도 대표 지번의 법정동 참고값이 있으면 색인 항목만 만든다(구역 파일은 없다).

    Args:
        trades: 읽은 거래 목록(해제 포함).
        zones_geojson: zones.geojson 문서(Feature · properties.id · Polygon/MultiPolygon).
        geocode: (법정동 코드, 산, 본번, 부번) → (lng, lat) 함수.
        end: 기간 끝 날짜. None 이면 해제 아닌 거래의 가장 늦은 계약일.
        parse_failures: 읽기 실패 이유별 건수(보고서에 더한다).
        fetched_through: 서울시 캐시 중 가장 늦게 받은 날짜. sources 가 없을 때 출처 표기에 쓴다.
        sources: 출처 목록({name, fetched_through}). None 이면 서울시 하나.
        zones_meta: zones.json 의 구역 목록(id · sgg · lot_text). 대표 지번의 법정동 참고값에 쓴다.

    Returns:
        ({파일 이름: 텍스트}, 보고서). 파일 이름은 trades_index.json 과 trades/{zone_id}.json.
    """
    failures = dict(parse_failures or {})
    live = [t for t in trades if not t.cancelled]
    if end is None and live:
        end = max(_day(t) for t in live)
    start = None if end is None else _shift_months(end, PERIOD_MONTHS - 1)

    report: dict[str, Any] = {
        "rows": len(trades) + sum(failures.values()),
        "parse_fail": failures,
        "cancelled": len(trades) - len(live),
        "out_of_period": 0,
        "geocode_fail": {},
        "inside": 0,
        "outside": 0,
        "multi_zone": 0,
        "by_use": {},
    }
    geocode_fail: Counter[str] = Counter()
    index = _ZoneIndex(zones_geojson)
    memo: dict[tuple[str, bool, int, int], tuple[float, float] | None] = {}
    placed: dict[str, list[_Placed]] = {}
    use_counts: Counter[str] = Counter()

    for t in trades:
        if t.lot_kind not in ("1", "2"):
            geocode_fail["지번구분"] += 1
            continue
        key = (t.code, t.san, t.bon, t.bu)
        if key not in memo:
            memo[key] = geocode(t.code, t.san, t.bon, t.bu)
        point = memo[key]
        if point is None:
            geocode_fail["색인에 없음"] += 1
            continue
        zones = index.zones_at(point[0], point[1])
        if not zones:
            report["outside"] += 1
            continue
        report["inside"] += 1
        if len(zones) > 1:
            report["multi_zone"] += 1
        for zid in zones:
            placed.setdefault(zid, []).append(_Placed(t, point[0], point[1]))
        if not t.cancelled and start is not None and end is not None and start <= _day(t) <= end:
            use_counts[t.use] += 1
        elif not t.cancelled:
            report["out_of_period"] += 1

    # 단독/다가구 동 참고값: 구역이 걸친 법정동 코드의 단독/다가구 거래 전체(D26).
    detached = _detached_pool([t for t in trades if t.use == "단독다가구"])

    lot_dongs = _zone_lot_dongs(zones_meta or [], _dong_code_table(trades))
    outputs: dict[str, str] = {}
    zone_index: dict[str, Any] = {}
    for zid in sorted(set(placed) | set(lot_dongs)):
        items = placed.get(zid, [])
        lot = lot_dongs.get(zid)
        codes = sorted({p.trade.code for p in items} | ({lot[0]} if lot else set()))
        dongs = sorted({p.trade.dong for p in items if p.trade.dong} | ({lot[1]} if lot else set()))
        pool = [t for code in codes for t in detached.get(code, [])]
        zone_index[zid] = _index_entry(items, pool, dongs, start, end)
        if not items:
            # 구역 안 거래가 없으면 구역 파일은 만들지 않는다(색인 항목만)
            continue
        text = _dump(_zone_file(zid, items, pool, None))
        if len(text.encode("utf-8")) > ZONE_LIMIT_BYTES and end is not None:
            # 10년 → 7년 → 5년 → 3년 순으로 줄여 처음 기준 이하가 되는 것을 쓴다(없으면 3년).
            for years in TRUNCATE_YEARS:
                cutoff = _shift_months(end, years * 12 - 1).isoformat()
                text = _dump(_zone_file(zid, items, pool, cutoff))
                if len(text.encode("utf-8")) <= ZONE_LIMIT_BYTES:
                    break
        outputs[f"{ZONE_DIR_NAME}/{zid}.json"] = text
    if sources is None:
        sources = [{"name": SOURCE_NAME, "fetched_through": fetched_through}]
    outputs[INDEX_NAME] = _dump(
        {
            "as_of": None if end is None else end.isoformat(),
            "sources": [dict(s) for s in sources],
            "zones": zone_index,
        }
    )

    report["geocode_fail"] = dict(sorted(geocode_fail.items()))
    report["by_use"] = dict(sorted(use_counts.items()))
    report["inside_24m"] = sum(use_counts.values())
    report["zones"] = len(zone_index)
    report["period"] = {
        "from": start.isoformat() if start else None,
        "to": end.isoformat() if end else None,
    }
    return outputs, report


# ---------- 주소 색인 · 실행 ----------


def make_lot_geocoder(index_path: Path | None = None) -> tuple[LotGeocode | None, str | None]:
    """주소 색인으로 (법정동 코드, 지번) → 좌표 함수를 만든다.

    법정동 코드 10자리(CGG_CD + STDG_CD)를 색인에 그대로 쓴다. 색인이 없으면 (None, None).

    Args:
        index_path: 색인 파일 경로. None 이면 match 모듈의 기본 경로.

    Returns:
        (지오코더, 색인 기준 달 YYYY-MM).
    """
    from pipeline.match import DEFAULT_INDEX_PATH, ONBID_DIR

    path = DEFAULT_INDEX_PATH if index_path is None else index_path
    if not path.is_file():
        return None, None
    if str(ONBID_DIR) not in sys.path:
        sys.path.insert(0, str(ONBID_DIR))
    try:
        addr_mod = importlib.import_module("feed.addr_index")
        coords_mod = importlib.import_module("feed.coords")
    except ImportError:
        return None, None
    index: Any = addr_mod.AddrIndex(path)
    to_wgs: Callable[[float, float], tuple[float, float]] = coords_mod.utmk_to_wgs84

    def geocode(code: str, san: bool, bon: int, bu: int) -> tuple[float, float] | None:
        xy = index.lot_building(code, san, bon, bu)
        if xy is None:
            return None
        return to_wgs(float(xy[0]), float(xy[1]))

    return geocode, str(index.month())


def _http_get(url: str) -> str:
    """주소를 받아 본문 문자열을 돌려준다(표준 라이브러리)."""
    with urllib.request.urlopen(url, timeout=30) as resp:
        body: str = resp.read().decode("utf-8")
    return body


# ---------- 출력 · 검사 · 실행 ----------


def build_document(
    rows: Sequence[dict[str, Any]],
    zones_geojson: Mapping[str, Any],
    geocode: LotGeocode,
    month: str | None,
    fetched_through: str | None = None,
    molit: MolitInput | None = None,
    zones_meta: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """원본 행으로 출력 파일 텍스트와 보고서를 만든다.

    서울시 행은 2024년 이후만, 국토부 거래는 2023년까지만 쓴다(겹침 없음, D22).

    Args:
        rows: 서울시 원본 행 목록.
        zones_geojson: zones.geojson 문서.
        geocode: 지오코더.
        month: 색인 기준 달.
        fetched_through: 서울시 캐시 중 가장 늦게 받은 날짜.
        molit: 국토부 캐시에서 만든 거래. None 이면 서울시만 쓴다.
        zones_meta: zones.json 의 구역 목록. 대표 지번의 법정동 참고값에 쓴다.

    Returns:
        ({파일 이름: 텍스트}, 보고서).
    """
    seoul, failures = parse_rows(rows)
    overlap = {"seoul_before_2024": sum(1 for t in seoul if t.date < OVERLAP_START)}
    trades = [t for t in seoul if t.date >= OVERLAP_START]
    sources: list[dict[str, Any]] = [{"name": SOURCE_NAME, "fetched_through": fetched_through}]
    no_lot: dict[str, int] = {}
    if molit is not None:
        molit_trades = [t for t in molit.trades if t.date < OVERLAP_START]
        overlap["molit_from_2024"] = len(molit.trades) - len(molit_trades)
        trades.extend(molit_trades)
        for reason, count in molit.failures.items():
            failures[f"국토부 {reason}"] = failures.get(f"국토부 {reason}", 0) + count
        no_lot = dict(molit.no_lot)
        sources.append({"name": MOLIT_SOURCE_NAME, "fetched_through": molit.fetched_through})
    outputs, report = summarize(
        trades,
        zones_geojson,
        geocode,
        parse_failures=failures,
        fetched_through=fetched_through,
        sources=sources,
        zones_meta=zones_meta,
    )
    report["geocoder_month"] = month
    report["overlap_dropped"] = overlap
    report["molit_no_lot"] = dict(sorted(no_lot.items()))
    report["by_source"] = dict(sorted(Counter(t.source for t in trades).items()))
    return outputs, report


def load_zone_sources(out_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """실거래 붙이기에 쓸 구역 도형 문서와 구역 목록을 읽는다.

    대형 구역(zones.*)에 소규모 정비(small_zones.*)가 있으면 features 와 목록을 뒤에 이어 붙인다.
    소규모 파일은 둘 다 있어야 쓴다.

    Args:
        out_dir: data/ 폴더.

    Returns:
        (geojson 문서, 구역 목록). 목록의 소규모 항목은 kind 가 "small" 이다.
    """
    geojson: dict[str, Any] = json.loads((out_dir / GEOJSON_NAME).read_text(encoding="utf-8"))
    meta: list[dict[str, Any]] = json.loads((out_dir / ZONES_NAME).read_text(encoding="utf-8"))["zones"]
    small_geo = out_dir / SMALL_GEOJSON_NAME
    small_meta = out_dir / SMALL_ZONES_NAME
    if small_geo.is_file() and small_meta.is_file():
        small_features = json.loads(small_geo.read_text(encoding="utf-8"))["features"]
        small_zones = json.loads(small_meta.read_text(encoding="utf-8"))["zones"]
        geojson = {**geojson, "features": [*geojson["features"], *small_features]}
        meta = [*meta, *small_zones]
    return geojson, meta


def _small_zone_ids(out_dir: Path) -> set[str]:
    """small_zones.json 의 구역 id 들(파일이 없으면 빈 집합)."""
    path = out_dir / SMALL_ZONES_NAME
    if not path.is_file():
        return set()
    return {str(z["id"]) for z in json.loads(path.read_text(encoding="utf-8"))["zones"]}


def _check(
    outputs: Mapping[str, str],
    report: Mapping[str, Any],
    out_dir: Path,
    rows: Sequence[dict[str, Any]],
    extra_names: Iterable[str] = (),
) -> list[str]:
    """--check 항목을 검사한다. 실패 설명 목록(빈 목록이면 통과).

    extra_names 는 국토부 원본의 건물명(aptNm · mhouseNm)으로, 출력에 들어가면 실패한다.
    """
    failures: list[str] = []
    for name, text in outputs.items():
        path = out_dir / name
        if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
            failures.append(f"{name} 재현 안 됨(파일 없음 또는 내용 다름)")
    zone_dir = out_dir / ZONE_DIR_NAME
    expected = {Path(name).name for name in outputs if name.startswith(f"{ZONE_DIR_NAME}/")}
    present = {p.name for p in zone_dir.glob("*.json")} if zone_dir.is_dir() else set()
    for name in sorted(present - expected):
        failures.append(f"{ZONE_DIR_NAME}/ 에 남은 파일: {name}")
    if (out_dir / LEGACY_NAME).exists():
        failures.append(f"더 이상 만들지 않는 {LEGACY_NAME} 이 남아 있음")

    zones_doc = json.loads((out_dir / ZONES_NAME).read_text(encoding="utf-8"))
    ids = {z["id"] for z in zones_doc["zones"]} | _small_zone_ids(out_dir)
    index_text = outputs[INDEX_NAME]
    index = json.loads(index_text)
    for zid, entry in index["zones"].items():
        if zid not in ids:
            failures.append(f"구역 id 가 zones.json 에 없음: {zid}")
        if f"{ZONE_DIR_NAME}/{zid}.json" not in outputs and not _fileless_ok(entry):
            failures.append(f"구역 파일이 없음: {zid}")

    all_text = "\n".join(outputs.values())
    if "BLDG_NM" in all_text:
        failures.append("출력에 원본 칸 이름 BLDG_NM 이 있음")
    trades, _ = parse_rows(rows)
    dong_names = {_text(r, "STDG_NM") for r in rows} - {""}
    lot_texts = {lot_text(t) for t in trades}
    building = ({_text(r, "BLDG_NM") for r in rows} | set(extra_names)) - {""}
    uses = {t.use for t in trades}
    # 글자 덩어리(토큰) 단위로 맞춘다. 숫자 · 하이픈만 있는 이름은 지번과 구분할 수 없고,
    # 용도 낱말(예: 오피스텔)은 건물명이 아니라 공개 분류라서 뺀다.
    tokens = {t for text in outputs.values() for t in _TOKEN_SPLIT.split(text) if t}
    leaked = []
    for name in sorted(building):
        if len(name) < 3 or name in dong_names or name in lot_texts or name in uses:
            continue
        if re.fullmatch(r"[\d\s-]+", name):
            continue
        if _TOKEN_SPLIT.search(name) is None:
            hit = name in tokens
        else:
            hit = name in all_text
        if hit:
            leaked.append(name)
    if leaked:
        failures.append(f"출력에 건물명이 있음: {len(leaked)}건")
    try:
        key = load_key()
    except TradesError:
        key = ""
    if key and key in all_text:
        failures.append("출력에 인증키가 있음")

    index_bytes = len(index_text.encode("utf-8"))
    if index_bytes > SIZE_LIMIT_BYTES:
        failures.append(f"색인 크기 초과: {index_bytes} > {SIZE_LIMIT_BYTES}")
    for name, text in outputs.items():
        size = len(text.encode("utf-8"))
        if name != INDEX_NAME and size > ZONE_LIMIT_BYTES:
            failures.append(f"구역 파일 크기 초과: {name} {size} > {ZONE_LIMIT_BYTES}")
    if report.get("zones") != len(index["zones"]):
        failures.append("보고서 구역 수가 색인과 다름")
    return failures


_ALLOWED_INDEX_KEYS: Final[frozenset[str]] = frozenset({"as_of", "sources", "zones"})
_ALLOWED_ZONE_KEYS: Final[frozenset[str]] = frozenset(
    {"zone_id", "monthly", "detached_scope", "rows", "lots", "rows_truncated", "rows_from"}
)
_ALLOWED_MONTH_KEYS: Final[frozenset[str]] = frozenset({"ym", "n", "ppp_multi", "ppp_detached"})
_ALLOWED_ROW_KEYS: Final[frozenset[str]] = frozenset(
    {"date", "use", "built", "lot", "floor", "amount", "area", "land", "ppp", "cancelled"}
)
_ALLOWED_LOT_KEYS: Final[frozenset[str]] = frozenset({"lot", "lat", "lng", "last_amount", "last_date"})


def _check_zone_doc(zid: str, name: str, doc: Mapping[str, Any]) -> list[str]:
    """구역 파일 하나의 모양 검사(칸 이름 · 행 날짜 · 줄이기 표시)."""
    problems: list[str] = []
    if set(doc) != _ALLOWED_ZONE_KEYS:
        problems.append(f"{name} 최상위 칸이 허용 목록과 다름: {sorted(set(doc) ^ _ALLOWED_ZONE_KEYS)}")
    if doc.get("zone_id") != zid:
        problems.append(f"{name} zone_id 가 파일 이름과 다름")
    for month in doc.get("monthly", []):
        if set(month) != _ALLOWED_MONTH_KEYS:
            problems.append(f"{name} 월별 칸이 허용 목록과 다름")
            break
    rows_from = doc.get("rows_from")
    if (rows_from is not None) != bool(doc.get("rows_truncated")):
        problems.append(f"{name} rows_from 과 rows_truncated 가 맞지 않음")
    for row in doc.get("rows", []):
        if not set(row) <= _ALLOWED_ROW_KEYS:
            problems.append(f"{name} 행에 허용되지 않은 칸: {sorted(set(row) - _ALLOWED_ROW_KEYS)}")
            break
        if rows_from is not None and row["date"] < rows_from:
            problems.append(f"{name} 행 날짜가 rows_from 보다 이전: {row['date']}")
            break
    for lot in doc.get("lots", []):
        if set(lot) != _ALLOWED_LOT_KEYS:
            problems.append(f"{name} 지번 칸이 허용 목록과 다름")
            break
    return problems


def _check_fast(out_dir: Path) -> list[str]:
    """이미 만들어진 출력 파일만 검사한다(캐시를 다시 읽지 않아 몇 초면 끝난다).

    검사: 색인 · 구역 파일의 짝(id), zones.json 에 있는 id, 크기 한도, 칸 이름 목록,
    행 날짜와 rows_from, 인증키 노출, 원본 칸 이름 BLDG_NM. 건물명 검사는 캐시를 읽어야 해서
    여기서는 하지 않는다(--check-full 이 한다).

    Args:
        out_dir: data/ 폴더.

    Returns:
        실패 설명 목록(빈 목록이면 통과).
    """
    failures: list[str] = []
    index_path = out_dir / INDEX_NAME
    zones_path = out_dir / ZONES_NAME
    if not index_path.is_file() or not zones_path.is_file():
        return [f"{INDEX_NAME} 또는 {ZONES_NAME} 이 없다"]
    index_text = index_path.read_text(encoding="utf-8")
    index = json.loads(index_text)
    if set(index) != _ALLOWED_INDEX_KEYS:
        failures.append(f"색인 최상위 칸이 허용 목록과 다름: {sorted(set(index) ^ _ALLOWED_INDEX_KEYS)}")
    zone_ids = {str(z["id"]) for z in json.loads(zones_path.read_text(encoding="utf-8"))["zones"]}
    zone_ids |= _small_zone_ids(out_dir)
    listed = set(index["zones"])
    for zid in sorted(listed - zone_ids):
        failures.append(f"구역 id 가 zones.json 에 없음: {zid}")
    zone_dir = out_dir / ZONE_DIR_NAME
    present = {p.stem for p in zone_dir.glob("*.json")} if zone_dir.is_dir() else set()
    for zid in sorted(listed - present):
        if not _fileless_ok(index["zones"][zid]):
            failures.append(f"구역 파일이 없음: {zid}")
    for zid in sorted(present - listed):
        failures.append(f"색인에 없는 구역 파일: {zid}")
    if len(index_text.encode("utf-8")) > SIZE_LIMIT_BYTES:
        failures.append(f"색인 크기 초과: {len(index_text.encode('utf-8'))} > {SIZE_LIMIT_BYTES}")

    key = ""
    try:
        key = load_key()
    except TradesError:
        pass
    for zid in sorted(listed & present):
        path = zone_dir / f"{zid}.json"
        raw = path.read_bytes()
        name = f"{ZONE_DIR_NAME}/{zid}.json"
        if len(raw) > ZONE_LIMIT_BYTES:
            failures.append(f"구역 파일 크기 초과: {name} {len(raw)} > {ZONE_LIMIT_BYTES}")
        text = raw.decode("utf-8")
        if "BLDG_NM" in text:
            failures.append(f"{name} 에 원본 칸 이름 BLDG_NM 이 있음")
        if key and key in text:
            failures.append(f"{name} 에 인증키가 있음")
        failures.extend(_check_zone_doc(zid, name, json.loads(text)))
    return failures


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m pipeline.trades` 진입점.

    Args:
        argv: 명령행 인자. None 이면 sys.argv 를 쓴다.

    Returns:
        종료 코드(검사 실패 · 색인 없음 · 키 없음이면 0이 아님).
    """
    today = datetime.date.today()
    default_years = ",".join(str(y) for y in (today.year - 2, today.year - 1, today.year))
    parser = argparse.ArgumentParser(description="서울 실거래 구역별 요약")
    parser.add_argument("--years", default=default_years, help="연도 목록(쉼표)")
    parser.add_argument("--offline", action="store_true", help="받지 않고 캐시만 쓴다")
    parser.add_argument("--check", action="store_true", help="data/ 출력 파일만 검사(몇 초)")
    parser.add_argument(
        "--check-full", action="store_true", help="캐시로 다시 만들어 data/ 와 비교 + 건물명 검사(10분 이상)"
    )
    parser.add_argument("--cache", type=Path, default=CACHE_DIR, help="캐시 폴더")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="출력 폴더")
    args = parser.parse_args(argv)

    if args.check:
        failures = _check_fast(args.out)
        if failures:
            print(f"[trades] 빠른 검사 실패 {len(failures)}건")
            for line in failures[:20]:
                print(f"  - {line}")
            return 1
        print("[trades] 빠른 검사 통과")
        return 0

    geocode, month = make_lot_geocoder()
    if geocode is None:
        print("[trades] 주소 색인을 못 읽음 — 실거래는 좌표 없이는 의미 없어 멈춘다")
        return 2
    years = [int(y) for y in args.years.split(",") if y.strip()]
    cggs = sorted(SGG_CODES)

    if not args.offline and not args.check:
        try:
            key = load_key()
        except TradesError as exc:
            print(f"[trades] {exc}")
            return 2
        report_sync = sync(key, years, cggs, _http_get, today, args.cache)
        print(
            f"[trades] 받음 {len(report_sync.fetched)} · 캐시 {len(report_sync.cached)} · "
            f"이전 캐시 사용 {len(report_sync.stale)} · 실패 {len(report_sync.failed)}"
        )

    from pipeline import molit

    zones_geojson, zones_meta = load_zone_sources(args.out)
    rows = read_cache(args.cache, years, cggs)
    molit_input = molit.build_input(molit.CACHE_DIR, rows)
    outputs, report = build_document(
        rows,
        zones_geojson,
        geocode,
        month,
        fetched_through=cache_fetched_through(args.cache, years, cggs),
        molit=molit_input,
        zones_meta=zones_meta,
    )

    if args.check_full:
        failures = _check(outputs, report, args.out, rows, extra_names=molit_input.names)
        if failures:
            print(f"[trades] 검사 실패 {len(failures)}건")
            for line in failures:
                print(f"  - {line}")
            return 1
        print(
            f"[trades] 전체 검사 통과 · 구역 {report['zones']} · 구역 안 {report['inside']}(전 기간) · "
            f"최근 24개월 {report['inside_24m']}"
        )
        return 0

    zone_dir = args.out / ZONE_DIR_NAME
    zone_dir.mkdir(parents=True, exist_ok=True)
    states: list[str] = []
    for name, text in outputs.items():
        path = args.out / name
        data = text.encode("utf-8")
        if not path.is_file() or path.read_bytes() != data:
            path.write_bytes(data)
            states.append(name)
    kept = {Path(name).name for name in outputs if name.startswith(f"{ZONE_DIR_NAME}/")}
    removed = 0
    for stale in zone_dir.glob("*.json"):
        if stale.name not in kept:
            stale.unlink()
            removed += 1
    legacy = args.out / LEGACY_NAME
    if legacy.exists():
        legacy.unlink()
    (args.out / REPORT_NAME).write_text(_dump(report), encoding="utf-8")
    print(
        f"[trades] 실거래 {report['rows']}건 · 구역 안 {report['inside']}(전 기간) · "
        f"최근 24개월 {report['inside_24m']} · "
        f"구역 {report['zones']} · 파일 갱신 {len(states)} · 지운 파일 {removed} · "
        f"좌표 실패 {sum(report['geocode_fail'].values())}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
