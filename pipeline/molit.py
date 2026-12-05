"""국토교통부 실거래가 오픈API(2006~2023년)를 받아 서울시 실거래 행 꼴로 바꾸는 모듈.

아파트 · 연립다세대 · 단독/다가구 세 API 를 구 × 계약 연월 단위로 받아
`~/.cache/seoul-redev-progress/molit/{kind}/{gu}_{YYYYMM}.json.gz` 에 둔다(item 사전만, 인증키 · 주소 없음).
2024년 이후는 서울시 자료(OA-21275)를 쓰므로 여기서 받지 않는다(SPEC D22).
단독/다가구 지번은 국토부가 가려 두므로(D26) 지번 없이 동 참고값으로만 쓴다.
건물명(aptNm · mhouseNm)은 Trade 에 넣지 않는다.
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from pipeline.fetch import DEFAULT_CACHE, ssl_context
from pipeline.match import SGG_CODES
from pipeline.trades import MolitInput, Trade

ROOT: Final[Path] = Path(__file__).resolve().parent.parent
CACHE_DIR: Final[Path] = DEFAULT_CACHE.parent / "molit"
DEFAULT_ENV_FILE: Final[Path] = ROOT / ".env.local"
KEY_ENV: Final[str] = "DATA_GO_KR_KEY"
FIRST_YM: Final[str] = "200601"
LAST_YM: Final[str] = "202312"
PAGE: Final[int] = 1000
CALL_INTERVAL_S: Final[float] = 0.1
DEFAULT_MAX_CALLS: Final[int] = 9000
_BASE: Final[str] = "https://apis.data.go.kr/1613000"
# 종류 → (요청 주소, Trade.use)
KINDS: Final[dict[str, tuple[str, str]]] = {
    "apt": (f"{_BASE}/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev", "아파트"),
    "rh": (f"{_BASE}/RTMSDataSvcRHTrade2/getRTMSDataSvcRHTrade2", "연립다세대"),
    "sh": (f"{_BASE}/RTMSDataSvcSHTrade/getRTMSDataSvcSHTrade", "단독다가구"),
}
_RE_JIBUN: Final[re.Pattern[str]] = re.compile(r"(산\s*)?(\d+)(?:-(\d+))?")
_RE_CODE: Final[re.Pattern[str]] = re.compile(r"\d{10}")

Transport = Callable[[str], str]
Sleep = Callable[[float], None]
# (지번 구분 "1" 대지 · "2" 산, 본번, 부번)
Lot = tuple[str, int, int]


class MolitError(RuntimeError):
    """국토부 받기 · 읽기 실패. 메시지에 인증키를 넣지 않는다."""


class MolitQuotaError(MolitError):
    """호출 한도 초과(결과 코드 22 또는 HTTP 429)."""


class _Budget(MolitError):
    """이번 실행의 호출 예산을 다 씀(받던 달은 캐시에 넣지 않는다)."""


class _Skip(ValueError):
    """행을 버리는 사유(이유 문자열)."""


@dataclass(frozen=True)
class SyncReport:
    """국토부 캐시 갱신 결과(종류별).

    Attributes:
        calls: 요청 횟수(쪽 단위).
        fetched: 새로 받은 달 · 구 파일 수.
        cached: 캐시가 있어 건너뛴 파일 수.
        rows: 새로 받은 item 수.
        stopped: 멈춘 사유(없으면 빈 문자열).
    """

    calls: dict[str, int]
    fetched: dict[str, int]
    cached: dict[str, int]
    rows: dict[str, int]
    stopped: dict[str, str]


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
    """공공데이터포털 인증키를 읽는다. 환경 변수가 있으면 그것을 먼저 쓴다.

    Args:
        env_file: 키가 든 .env 형식 파일.

    Returns:
        인증키.

    Raises:
        MolitError: 환경 변수와 파일 어디에도 키가 없을 때.
    """
    value = os.environ.get(KEY_ENV, "").strip()
    if not value and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, sep, raw = line.partition("=")
            if sep and name.strip() == KEY_ENV:
                value = raw.strip().strip("'\"").strip()
                break
    if not value:
        raise MolitError(f"{KEY_ENV} 가 없다")
    return value


# ---------- 받기 ----------


def _request_url(endpoint: str, key: str, gu: str, ym: str, page: int) -> str:
    """요청 주소 한 쪽."""
    query = urllib.parse.urlencode(
        {"serviceKey": key, "LAWD_CD": gu, "DEAL_YMD": ym, "pageNo": page, "numOfRows": PAGE}
    )
    return f"{endpoint}?{query}"


def parse_body(body: str) -> tuple[list[dict[str, str]], int]:
    """XML 응답을 (item 목록, 전체 건수)로 바꾼다.

    Args:
        body: 응답 본문(XML 문자열).

    Returns:
        (item 사전 목록, totalCount). 자료 없음(03)이면 ([], 0).

    Raises:
        MolitQuotaError: 호출 한도 초과(결과 코드 22).
        MolitError: XML 이 아니거나 그 밖의 결과 코드 오류.
    """
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise MolitError("응답이 XML 이 아니다") from None
    code = (root.findtext("header/resultCode") or "").strip()
    message = (root.findtext("header/resultMsg") or "").strip()
    if code == "03":
        return [], 0
    if code == "22" or "LIMITED_NUMBER" in message:
        raise MolitQuotaError(f"호출 한도 초과 {code} {message}".strip())
    if code != "000":
        raise MolitError(f"오픈API 오류 {code} {message}".strip())
    total = int((root.findtext("body/totalCount") or "0").strip() or 0)
    items = [{child.tag: child.text or "" for child in item} for item in root.findall("body/items/item")]
    return items, total


def fetch_month(
    kind: str, gu: str, ym: str, key: str, http_get: Transport
) -> list[dict[str, str]]:
    """한 종류 · 구 · 계약 연월의 item 을 쪽 나눔으로 전부 받는다.

    Args:
        kind: apt · rh · sh.
        gu: 시군구 코드 5자리(LAWD_CD).
        ym: 계약 연월 YYYYMM(DEAL_YMD).
        key: 인증키. 오류 메시지에서 가린다.
        http_get: 주소 → 본문 문자열 함수.

    Returns:
        item 사전 목록.

    Raises:
        MolitQuotaError: 호출 한도 초과(HTTP 429 포함).
        MolitError: 그 밖의 받기 · 형식 오류(인증키는 가려진다).
    """
    endpoint = KINDS[kind][0]
    rows: list[dict[str, str]] = []
    page = 1
    while True:
        try:
            body = http_get(_request_url(endpoint, key, gu, ym, page))
        except MolitError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                raise MolitQuotaError("HTTP 429 호출 한도 초과") from None
            raise MolitError(f"받기 실패 HTTP {exc.code}") from None
        except Exception as exc:  # 네트워크 오류 메시지에 주소(키)가 섞일 수 있다
            raise MolitError(mask(f"받기 실패: {exc}", key)) from None
        items, total = parse_body(body)
        rows.extend(items)
        if len(items) < PAGE or len(rows) >= total:
            break
        page += 1
    return rows


# ---------- 캐시 ----------


def cache_path(cache_dir: Path, kind: str, gu: str, ym: str) -> Path:
    """캐시 파일 경로(gzip, `{gu}_{YYYYMM}.json.gz`)."""
    return cache_dir / kind / f"{gu}_{ym}.json.gz"


def _write_cache(path: Path, fetched: str, rows: Sequence[dict[str, str]]) -> None:
    """gzip 캐시를 쓴다(mtime 0 으로 바이트 재현, 임시 파일 → 이름 바꾸기)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"fetched": fetched, "rows": list(rows)}, ensure_ascii=False, sort_keys=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(gzip.compress(payload.encode("utf-8"), mtime=0))
    tmp.replace(path)


def _read_cache_file(path: Path) -> tuple[str, list[dict[str, str]]] | None:
    """캐시 파일을 읽는다. 없거나 깨졌으면 None."""
    if not path.is_file():
        return None
    try:
        data = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
        return str(data["fetched"]), list(data["rows"])
    except (OSError, ValueError, KeyError, TypeError, EOFError):
        return None


def _iter_files(cache_dir: Path, kind: str) -> Iterator[tuple[str, list[dict[str, str]]]]:
    """종류별 캐시 파일을 이름순으로 하나씩 읽는다(받은 날짜, 행 목록)."""
    folder = cache_dir / kind
    if not folder.is_dir():
        return
    for path in sorted(folder.glob("*.json.gz")):
        loaded = _read_cache_file(path)
        if loaded is not None:
            yield loaded


# ---------- 동기화 ----------


def month_range(start_ym: str, end_ym: str) -> list[str]:
    """시작~끝 달(포함) 목록. 범위 밖이면 ValueError."""
    for ym in (start_ym, end_ym):
        if not re.fullmatch(r"\d{6}", ym) or not FIRST_YM <= ym <= LAST_YM:
            raise ValueError(f"기간은 {FIRST_YM}~{LAST_YM} 안이어야 한다: {ym}")
    if start_ym > end_ym:
        raise ValueError("시작 달이 끝 달보다 늦다")
    months: list[str] = []
    index = int(start_ym[:4]) * 12 + int(start_ym[4:]) - 1
    last = int(end_ym[:4]) * 12 + int(end_ym[4:]) - 1
    while index <= last:
        months.append(f"{index // 12:04d}{index % 12 + 1:02d}")
        index += 1
    return months


def sync(
    kinds: Sequence[str],
    gus: Sequence[str],
    start_ym: str,
    end_ym: str,
    key: str,
    http_get: Transport,
    today: datetime.date | None = None,
    cache_dir: Path = CACHE_DIR,
    sleep: Sleep = time.sleep,
    max_calls: int = DEFAULT_MAX_CALLS,
) -> SyncReport:
    """종류 · 달 · 구 순서로 빠진 캐시만 채운다. 있는 캐시는 다시 받지 않는다.

    종류마다 호출 예산(max_calls)을 따로 센다. 예산을 다 쓰거나 한도 오류가 나면 그 종류는 멈추고
    다음 종류로 넘어간다(한도는 API 별로 정해진다). 다음 실행은 캐시가 끊긴 곳부터 이어진다.

    Args:
        kinds: apt · rh · sh 목록.
        gus: 시군구 코드 목록.
        start_ym: 시작 달 YYYYMM.
        end_ym: 끝 달 YYYYMM.
        key: 인증키.
        http_get: 주소 → 본문 함수.
        today: 받은 날짜로 적을 날짜. None 이면 오늘.
        cache_dir: 캐시 폴더.
        sleep: 호출 사이 대기 함수(테스트에서 바꾼다).
        max_calls: 종류별 호출 예산.

    Returns:
        종류별 보고서.
    """
    months = month_range(start_ym, end_ym)
    stamp = (today or datetime.date.today()).isoformat()
    calls: dict[str, int] = {}
    fetched: dict[str, int] = {}
    cached: dict[str, int] = {}
    rows_total: dict[str, int] = {}
    stopped: dict[str, str] = {}
    for kind in kinds:
        used = [0]
        calls[kind] = 0
        fetched[kind] = cached[kind] = rows_total[kind] = 0

        def counted(url: str, used: list[int] = used) -> str:
            if used[0] >= max_calls:
                raise _Budget(f"호출 예산 {max_calls} 도달")
            sleep(CALL_INTERVAL_S)
            used[0] += 1
            return http_get(url)

        stopped[kind] = ""
        for ym in months:
            if stopped[kind]:
                break
            for gu in gus:
                path = cache_path(cache_dir, kind, gu, ym)
                if _read_cache_file(path) is not None:
                    cached[kind] += 1
                    continue
                try:
                    rows = fetch_month(kind, gu, ym, key, counted)
                except _Budget as exc:
                    stopped[kind] = str(exc)
                    break
                except MolitQuotaError as exc:
                    stopped[kind] = f"한도: {exc}"
                    break
                except MolitError as exc:
                    stopped[kind] = str(exc)
                    break
                _write_cache(path, stamp, rows)
                fetched[kind] += 1
                rows_total[kind] += len(rows)
        calls[kind] = used[0]
    return SyncReport(calls=calls, fetched=fetched, cached=cached, rows=rows_total, stopped=stopped)


# ---------- 행 읽기 · 정규화 ----------


def _text(row: Mapping[str, Any], key: str) -> str:
    """칸을 문자열로 읽는다(없으면 빈 문자열, 앞뒤 공백 제거)."""
    value = row.get(key)
    return "" if value is None else str(value).strip()


def _date(row: Mapping[str, Any]) -> str:
    """dealYear · dealMonth · dealDay 를 YYYY-MM-DD 로."""
    try:
        day = datetime.date(
            int(_text(row, "dealYear")), int(_text(row, "dealMonth")), int(_text(row, "dealDay"))
        )
    except ValueError:
        raise _Skip("날짜") from None
    return day.isoformat()


def _amount(row: Mapping[str, Any]) -> int:
    """dealAmount("30,000" 만원)를 정수로."""
    text = _text(row, "dealAmount").replace(",", "")
    if not text.isdigit() or int(text) <= 0:
        raise _Skip("금액")
    return int(text)


def _float_or_none(row: Mapping[str, Any], key: str) -> float | None:
    """면적 칸. 없거나 0 이하이면 None."""
    try:
        value = float(_text(row, key))
    except ValueError:
        return None
    return value if value > 0 else None


def _int_or_none(row: Mapping[str, Any], key: str) -> int | None:
    """정수 칸. 없으면 None."""
    try:
        return int(float(_text(row, key)))
    except ValueError:
        return None


def _built(row: Mapping[str, Any]) -> int | None:
    """건축(준공) 연도. 없거나 0 이면 None."""
    value = _int_or_none(row, "buildYear")
    return value if value else None


def _jibun_lot(text: str) -> Lot | str:
    """연립다세대 지번 글(「392-9」「392」「산 12-3」)을 지번으로. 못 읽으면 사유 문자열."""
    if not text:
        return "지번 없음"
    if "*" in text:
        return "지번 가림"
    match = _RE_JIBUN.fullmatch(text)
    if match is None:
        return "지번 형식"
    return ("2" if match.group(1) else "1", int(match.group(2)), int(match.group(3) or 0))


def _apt_lot(row: Mapping[str, Any]) -> Lot | str:
    """아파트 지번 칸(landCd · bonbun · bubun)을 지번으로."""
    kind = _text(row, "landCd")
    if kind not in ("1", "2"):
        return "지번구분 없음"
    bon = _text(row, "bonbun")
    if not bon.isdigit():
        return "지번 없음"
    bu = _text(row, "bubun")
    return (kind, int(bon), int(bu) if bu.isdigit() else 0)


def _dong_code(table: Mapping[tuple[str, str], str | None], gu: str, dong: str) -> str:
    """(구 코드, 동 이름) → 법정동 코드 10자리. 없거나 모호하면 _Skip."""
    code = table.get((gu, dong))
    if not code:
        raise _Skip("동 코드 없음")
    return code


def _make(
    row: Mapping[str, Any],
    *,
    use: str,
    code: str,
    lot: Lot | None,
    dong: str,
    area: float | None,
    land: float | None,
    floor: int | None,
) -> Trade:
    """공통 칸으로 Trade 를 만든다. lot 이 None 이면 좌표 없는 거래(lot_kind 빈 값)."""
    lot_kind, bon, bu = lot if lot is not None else ("", 0, 0)
    return Trade(
        date=_date(row),
        use=use,
        amount=_amount(row),
        area=area,
        floor=floor,
        right="",
        code=code,
        san=lot_kind == "2",
        bon=bon,
        bu=bu,
        cancelled=bool(_text(row, "cdealType")),
        lot_kind=lot_kind,
        land=land,
        built=_built(row),
        dong=dong,
        source="molit",
    )


def _normalize(
    kind: str,
    row: Mapping[str, Any],
    table: Mapping[tuple[str, str], str | None],
    no_lot: Counter[str],
) -> Trade:
    """종류별 item 하나를 Trade 로 바꾼다. 좌표 없는 사유는 no_lot 에 센다.

    Raises:
        _Skip: 행을 버려야 할 때(날짜 · 금액 · 법정동 코드 없음).
    """
    gu = _text(row, "sggCd")
    dong = _text(row, "umdNm")
    if kind == "apt":
        code = gu + _text(row, "umdCd")
        if not _RE_CODE.fullmatch(code):
            raise _Skip("법정동")
        apt_lot = _apt_lot(row)
        if isinstance(apt_lot, str):
            no_lot[apt_lot] += 1
        return _make(
            row,
            use=KINDS[kind][1],
            code=code,
            lot=None if isinstance(apt_lot, str) else apt_lot,
            dong=dong,
            area=_float_or_none(row, "excluUseAr"),
            land=None,
            floor=_int_or_none(row, "floor"),
        )
    code = _dong_code(table, gu, dong)
    if kind == "rh":
        rh_lot = _jibun_lot(_text(row, "jibun"))
        if isinstance(rh_lot, str):
            no_lot[rh_lot] += 1
        return _make(
            row,
            use=KINDS[kind][1],
            code=code,
            lot=None if isinstance(rh_lot, str) else rh_lot,
            dong=dong,
            area=_float_or_none(row, "excluUseAr"),
            land=_float_or_none(row, "landAr"),
            floor=_int_or_none(row, "floor"),
        )
    # 단독/다가구: 지번이 가려져 있어 좌표를 만들지 않는다(D26). 대지면적을 동 참고값에 쓴다.
    no_lot["지번 가림" if "*" in _text(row, "jibun") else "지번 없음"] += 1
    return _make(
        row,
        use=KINDS[kind][1],
        code=code,
        lot=None,
        dong=dong,
        area=_float_or_none(row, "totalFloorAr"),
        land=_float_or_none(row, "plottageAr"),
        floor=None,
    )


def dong_table(
    seoul_rows: Iterable[Mapping[str, Any]], apt_rows: Iterable[Mapping[str, Any]]
) -> dict[tuple[str, str], str | None]:
    """(구 코드, 동 이름) → 법정동 코드 표. 서울시 행과 국토부 아파트 행에서 만든다.

    같은 (구, 동 이름)에 코드가 둘 이상이면 모호한 것으로 None 을 넣어 행을 버리게 한다.

    Args:
        seoul_rows: 서울시 원본 행(CGG_CD · STDG_CD · STDG_NM).
        apt_rows: 국토부 아파트 item(sggCd · umdCd · umdNm).

    Returns:
        {(구 코드 5자리, 동 이름): 법정동 코드 10자리 또는 None(모호)}.
    """
    table: dict[tuple[str, str], str | None] = {}

    def add(gu: str, name: str, code: str) -> None:
        if not (name and _RE_CODE.fullmatch(code)):
            return
        key = (gu, name)
        if key not in table:
            table[key] = code
        elif table[key] != code:
            table[key] = None

    for row in seoul_rows:
        gu = _text(row, "CGG_CD")
        add(gu, _text(row, "STDG_NM"), gu + _text(row, "STDG_CD"))
    for row in apt_rows:
        gu = _text(row, "sggCd")
        add(gu, _text(row, "umdNm"), gu + _text(row, "umdCd"))
    return table


def build_input(cache_dir: Path, seoul_rows: Sequence[Mapping[str, Any]]) -> MolitInput:
    """국토부 캐시 전부를 Trade 목록으로 바꾼다(trades.build_document 입력).

    Args:
        cache_dir: 국토부 캐시 폴더.
        seoul_rows: 서울시 원본 행(동 코드 표를 만든다).

    Returns:
        MolitInput(거래 · 버린 사유 · 좌표 없는 사유 · 받은 날짜 · 건물명 집합).
    """
    table = dong_table(seoul_rows, (r for _, rows in _iter_files(cache_dir, "apt") for r in rows))
    trades: list[Trade] = []
    failures: Counter[str] = Counter()
    no_lot: Counter[str] = Counter()
    names: set[str] = set()
    fetched: str | None = None
    for kind in KINDS:
        for stamp, rows in _iter_files(cache_dir, kind):
            fetched = stamp if fetched is None or stamp > fetched else fetched
            for row in rows:
                name = _text(row, "aptNm") or _text(row, "mhouseNm")
                if name:
                    names.add(name)
                try:
                    trades.append(_normalize(kind, row, table, no_lot))
                except _Skip as exc:
                    failures[str(exc)] += 1
    return MolitInput(
        trades=trades,
        failures=dict(sorted(failures.items())),
        no_lot=dict(sorted(no_lot.items())),
        fetched_through=fetched,
        names=frozenset(names),
    )


# ---------- 실행 ----------


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m pipeline.molit` 진입점(캐시 동기화).

    Args:
        argv: 명령행 인자. None 이면 sys.argv 를 쓴다.

    Returns:
        종료 코드(키 없음 · 범위 오류면 2).
    """
    parser = argparse.ArgumentParser(description="국토부 실거래 캐시 동기화(2006~2023년)")
    parser.add_argument("--kinds", default="apt,rh,sh", help="apt,rh,sh 중 쉼표 목록")
    parser.add_argument("--from", dest="start", default=FIRST_YM, help="시작 달 YYYYMM")
    parser.add_argument("--to", dest="end", default=LAST_YM, help="끝 달 YYYYMM")
    parser.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS, help="종류별 호출 예산")
    parser.add_argument("--cache", type=Path, default=CACHE_DIR, help="캐시 폴더")
    args = parser.parse_args(argv)

    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    if not kinds or any(k not in KINDS for k in kinds):
        print(f"[molit] 종류는 {', '.join(KINDS)} 중에서 고른다")
        return 2
    try:
        key = load_key()
        months_check = month_range(args.start, args.end)
    except (MolitError, ValueError) as exc:
        print(f"[molit] {exc}")
        return 2
    gus = sorted(SGG_CODES)
    report = sync(
        kinds, gus, args.start, args.end, key, _http_get, cache_dir=args.cache, max_calls=args.max_calls
    )
    print(f"[molit] 달 {len(months_check)} · 구 {len(gus)}")
    for kind in kinds:
        print(
            f"[molit] {kind}: 호출 {report.calls[kind]} · 받음 {report.fetched[kind]} · "
            f"캐시 {report.cached[kind]} · 새 행 {report.rows[kind]} · "
            f"멈춤 {report.stopped[kind] or '-'}"
        )
    return 0


def _http_get(url: str) -> str:
    """주소를 받아 본문 문자열을 돌려준다(표준 라이브러리, 인증서 검증 켬)."""
    with urllib.request.urlopen(url, timeout=30, context=ssl_context()) as resp:
        body: str = resp.read().decode("utf-8")
    return body


if __name__ == "__main__":
    sys.exit(main())
