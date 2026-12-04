"""서울시 부동산 실거래가(OA-21275)를 구역별 요약으로 바꾸는 모듈.

오픈API 행을 받아 캐시(`~/.cache/seoul-redev-progress/trades`)에 연도 · 구별로 둔다.
지번을 주소 색인으로 좌표로 바꿔 구역 도형 안에 든 거래만 센다.
결과(data/trades.json)에는 구역별 집계만 들어가며, 지번 · 건물명 · 법정동은 넣지 않는다.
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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from pipeline.boundary import contains
from pipeline.fetch import DEFAULT_CACHE
from pipeline.match import SGG_CODES
from pipeline.zones import dump_json

ROOT: Final[Path] = Path(__file__).resolve().parent.parent
SERVICE: Final[str] = "tbLnOpendataRtmsV"
PAGE: Final[int] = 1000
PERIOD_MONTHS: Final[int] = 24
RECENT_N: Final[int] = 10
CACHE_DIR: Final[Path] = DEFAULT_CACHE.parent / "trades"
KEY_ENV: Final[str] = "SEOUL_OPENAPI_KEY"
SOURCE_NAME: Final[str] = "서울 열린데이터광장 OA-21275"
REQUEST_INTERVAL_S: Final[float] = 0.3
CURRENT_YEAR_TTL_DAYS: Final[int] = 6
PREVIOUS_YEAR_TTL_DAYS: Final[int] = 31
TRADES_NAME: Final[str] = "trades.json"
REPORT_NAME: Final[str] = "trades_report.json"
ZONES_NAME: Final[str] = "zones.json"
GEOJSON_NAME: Final[str] = "zones.geojson"
SIZE_LIMIT_BYTES: Final[int] = 1_500_000
DEFAULT_ENV_FILE: Final[Path] = ROOT / ".env.local"
DEFAULT_OUT: Final[Path] = ROOT / "data"
# 격자 칸 크기(도). 도형 bbox 를 칸에 나눠 담아 점 하나가 가까운 도형만 본다.
_GRID: Final[float] = 0.005
# 문서에 들어가면 안 되는 원본 칸 이름(검사용).
_FORBIDDEN_TOKENS: Final[tuple[str, ...]] = ("BLDG_NM", "MNO", "SNO", "STDG_NM", "CGG_NM", "CTRT_DAY")

Transport = Callable[[str], str]
Sleep = Callable[[float], None]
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
        if not mno.isdigit():
            raise _ParseError("지번")
        bu_text = _text(row, "SNO")
        if bu_text and not bu_text.isdigit():
            raise _ParseError("지번")
        area = _number(row, "ARCH_AREA")
        floor_value = _number(row, "FLR")
        floor = None if floor_value is None else int(round(floor_value))
        lot_kind = _text(row, "LOTNO_SE")
        trade = Trade(
            date=date,
            use=use,
            amount=int(round(amount_value)),
            area=area,
            floor=floor,
            right=_text(row, "RGHT_SE"),
            code=cgg + stdg,
            san=lot_kind == "2",
            bon=int(mno),
            bu=int(bu_text) if bu_text else 0,
            cancelled=bool(_text(row, "RTRCN_DAY")),
            lot_kind=lot_kind,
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


# ---------- 요약 ----------


def _median_int(values: Sequence[float]) -> int:
    """중앙값을 정수(반올림)로."""
    return int(round(statistics.median(values)))


def _zone_doc(trades: Sequence[Trade]) -> dict[str, Any]:
    """구역 하나의 요약 문서(지번 · 건물명 · 법정동 없음)."""
    by_use: dict[str, dict[str, Any]] = {}
    for use in sorted({t.use for t in trades}):
        group = [t for t in trades if t.use == use]
        per_m2 = [t.amount / t.area for t in group if t.area is not None and t.area > 0]
        by_use[use] = {
            "count": len(group),
            "median_amount": _median_int([t.amount for t in group]),
            "median_per_m2": round(statistics.median(per_m2), 1) if per_m2 else None,
        }
    months: dict[str, list[Trade]] = {}
    for t in trades:
        months.setdefault(t.date[:7], []).append(t)
    monthly = [
        {"ym": ym, "count": len(group), "median_amount": _median_int([t.amount for t in group])}
        for ym, group in sorted(months.items())
    ]
    newest = sorted(trades, key=lambda t: (t.date, t.amount, t.use), reverse=True)[:RECENT_N]
    recent = [
        {
            "date": t.date,
            "use": t.use,
            "area": t.area,
            "floor": t.floor,
            "amount": t.amount,
            "right": t.right,
        }
        for t in newest
    ]
    return {"count": len(trades), "by_use": by_use, "monthly": monthly, "recent": recent}


def summarize(
    trades: Sequence[Trade],
    zones_geojson: Mapping[str, Any],
    geocode: LotGeocode,
    end: datetime.date | None = None,
    parse_failures: Mapping[str, int] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """거래 목록을 구역별 요약 문서와 보고서로 바꾼다.

    Args:
        trades: 읽은 거래 목록.
        zones_geojson: zones.geojson 문서(Feature · properties.id · Polygon/MultiPolygon).
        geocode: (법정동 코드, 산, 본번, 부번) → (lng, lat) 함수.
        end: 기간 끝 날짜. None 이면 해제 아닌 거래의 가장 늦은 계약일.
        parse_failures: 읽기 실패 이유별 건수(보고서에 더한다).

    Returns:
        (trades 문서, 보고서).
    """
    failures = dict(parse_failures or {})
    live = [t for t in trades if not t.cancelled]
    cancelled_count = len(trades) - len(live)
    if end is None and live:
        end = max(datetime.date.fromisoformat(t.date) for t in live)
    if end is None:
        start: datetime.date | None = None
    else:
        months_back = end.year * 12 + end.month - 1 - (PERIOD_MONTHS - 1)
        start = datetime.date(months_back // 12, months_back % 12 + 1, 1)

    report: dict[str, Any] = {
        "rows": len(trades) + sum(failures.values()),
        "parse_fail": failures,
        "cancelled": cancelled_count,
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
    by_zone: dict[str, list[Trade]] = {}
    use_counts: Counter[str] = Counter()

    for t in live:
        day = datetime.date.fromisoformat(t.date)
        if start is None or end is None or not (start <= day <= end):
            report["out_of_period"] += 1
            continue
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
            by_zone.setdefault(zid, []).append(t)
        use_counts[t.use] += 1

    report["geocode_fail"] = dict(sorted(geocode_fail.items()))
    report["by_use"] = dict(sorted(use_counts.items()))
    zone_docs = {zid: _zone_doc(group) for zid, group in sorted(by_zone.items())}
    report["zones"] = len(zone_docs)
    report["period"] = {
        "from": start.isoformat() if start else None,
        "to": end.isoformat() if end else None,
    }
    doc: dict[str, Any] = {
        "period": report["period"],
        "source": SOURCE_NAME,
        "unit": "만원",
        "count": len(zone_docs),
        "zones": zone_docs,
    }
    return doc, report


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


def build_document(
    rows: Sequence[dict[str, Any]],
    zones_geojson: Mapping[str, Any],
    geocode: LotGeocode,
    month: str | None,
) -> tuple[str, dict[str, Any]]:
    """원본 행으로 trades 문서 텍스트와 보고서를 만든다.

    Args:
        rows: 원본 행 목록.
        zones_geojson: zones.geojson 문서.
        geocode: 지오코더.
        month: 색인 기준 달.

    Returns:
        (trades.json 텍스트, 보고서).
    """
    trades, failures = parse_rows(rows)
    doc, report = summarize(trades, zones_geojson, geocode, parse_failures=failures)
    report["geocoder_month"] = month
    return dump_json(doc), report


def _check(text: str, report: Mapping[str, Any], out_dir: Path, rows: Sequence[dict[str, Any]]) -> list[str]:
    """--check 항목을 검사한다. 실패 설명 목록(빈 목록이면 통과)."""
    failures: list[str] = []
    path = out_dir / TRADES_NAME
    if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
        failures.append(f"{TRADES_NAME} 재현 안 됨(파일 없음 또는 내용 다름)")
    zones_doc = json.loads((out_dir / ZONES_NAME).read_text(encoding="utf-8"))
    ids = {z["id"] for z in zones_doc["zones"]}
    doc = json.loads(text)
    for zid in doc["zones"]:
        if zid not in ids:
            failures.append(f"구역 id 가 zones.json 에 없음: {zid}")
    for token in _FORBIDDEN_TOKENS:
        if token in text:
            failures.append(f"문서에 원본 칸 이름이 있음: {token}")
    names = {_text(r, "STDG_NM") for r in rows} - {""}
    for name in sorted(names):
        if name in text:
            failures.append("문서에 법정동 이름이 있음")
            break
    if len(text.encode("utf-8")) > SIZE_LIMIT_BYTES:
        failures.append(f"크기 초과: {len(text.encode('utf-8'))} > {SIZE_LIMIT_BYTES}")
    if report.get("zones") != len(doc["zones"]):
        failures.append("보고서 구역 수가 문서와 다름")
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
    parser.add_argument("--check", action="store_true", help="캐시로 만든 결과와 data/trades.json 비교")
    parser.add_argument("--cache", type=Path, default=CACHE_DIR, help="캐시 폴더")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="출력 폴더")
    args = parser.parse_args(argv)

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

    zones_geojson = json.loads((args.out / GEOJSON_NAME).read_text(encoding="utf-8"))
    rows = read_cache(args.cache, years, cggs)
    text, report = build_document(rows, zones_geojson, geocode, month)

    if args.check:
        failures = _check(text, report, args.out, rows)
        if failures:
            print(f"[trades] 검사 실패 {len(failures)}건")
            for line in failures:
                print(f"  - {line}")
            return 1
        print(f"[trades] 검사 통과 · 구역 {report['zones']} · 기간 안 거래 {report['inside']}")
        return 0

    out_path = args.out / TRADES_NAME
    if not out_path.is_file() or out_path.read_text(encoding="utf-8") != text:
        out_path.write_text(text, encoding="utf-8")
        state = "갱신"
    else:
        state = "내용 같음"
    (args.out / REPORT_NAME).write_text(dump_json(report), encoding="utf-8")
    print(
        f"[trades] 실거래 {report['rows']}건 · 기간 안 {report['inside']} · "
        f"구역 {report['zones']} · 좌표 실패 {sum(report['geocode_fail'].values())} · {state}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
