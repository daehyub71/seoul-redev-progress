"""서울시 시보(도시계획 열람공고 · 결정고시) 글을 모아 정비 고시를 단서로 만드는 모듈.

news.seoul.go.kr/citybuild 의 주간 글
(「서울시 및 자치구 도시계획 관련 주요 열람공고 및 결정고시(N월 M주)」)에서
「[발행처 종류 제번호호] 제목」 줄을 읽고, 정비 사업 고시를 단계(stage)로 분류한다.
이 결과는 단서다. 단계 값은 팩트체크를 거쳐 세션에서 손으로 반영한다.
구역 맞춤은 추측하지 않는다 — pipeline.items.resolve_zone 의 규칙(후보가 하나일 때만)을 그대로 쓴다.
"""

from __future__ import annotations

import datetime
import hashlib
import html as html_lib
import json
import re
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from xml.etree import ElementTree

from pipeline.fetch import ssl_context
from pipeline.items import resolve_zone, zone_core
from pipeline.trades import TradesError, load_key, mask
from pipeline.zones import dump_json

FEED_URL: Final[str] = "https://news.seoul.go.kr/citybuild/feed"
TITLE_RE: Final[re.Pattern[str]] = re.compile(
    r"도시계획 관련 주요 열람공고 및 결정고시\((\d{1,2})월 (\d)주\)"
)
USER_AGENT: Final[str] = "seoul-redev-progress/0.1 (+public data map)"
REQUEST_INTERVAL_S: Final[float] = 1.0
TIMEOUT_S: Final[int] = 30

# 구 · 시 고시공고 API(서울 열린데이터광장, 인증키 SEOUL_OPENAPI_KEY). 시보에 빠진 고시를 보탠다.
# 은평(EminwonPblanc) · 송파(SpNtfc) · 광진(RSS)은 2021~2025년 갱신이 멈춰 쓰지 않는다(2026-12-05 실측).
GOSI_API_BASE: Final[str] = "http://openapi.seoul.go.kr:8088"
API_PAGE_SIZE: Final[int] = 1000
API_MAX_PAGES: Final[int] = 5
API_LOOKBACK_DAYS: Final[int] = 21
API_CACHE_DIR: Final[Path] = Path.home() / ".cache" / "seoul-redev-progress" / "gosi_api"
GAZETTE_LABEL: Final[str] = "서울시 시보"
CITY_ISSUER: Final[str] = "서울특별시"


@dataclass(frozen=True)
class ApiSource:
    """고시공고 API 한 종류의 필드 대응표.

    Attributes:
        service: 서비스 이름(요청 주소의 한 부분).
        label: 출처 표시 이름.
        issuer: 발행처(구 이름 또는 서울특별시).
        title_field: 제목 필드.
        body_field: 본문 필드(분류에 쓰지 않는다, 2026-12-05 제목만 분류).
        date_field: 날짜 필드.
        date_format: 날짜 형식(strptime 꼴).
        id_field: 글 번호 필드. None 이면 제목 · 날짜 · 주소로 해시를 만든다.
        link_field: 글 주소 필드. None 이면 주소를 비워 둔다(BOARD_ID 로 주소를 만드는 규칙은 아직 없다).
    """

    service: str
    label: str
    issuer: str
    title_field: str
    body_field: str
    date_field: str
    date_format: str
    id_field: str | None
    link_field: str | None


API_SOURCES: Final[tuple[ApiSource, ...]] = (
    ApiSource(
        service="tvvWcmBoardB0277New",
        label="서울시 고시공고",
        issuer=CITY_ISSUER,
        title_field="TITLE",
        body_field="CONTENTS",
        date_field="CREATE_DATE",
        date_format="%Y-%m-%d",
        id_field="BOARD_ID",
        link_field=None,
    ),
    ApiSource(
        service="GwanakGosiList",
        label="관악구 고시",
        issuer="관악구",
        title_field="TITLE",
        body_field="CONTENT",
        date_field="WRITEDAY",
        date_format="%Y%m%d%H%M%S",
        id_field="SEQ",
        link_field="EXPANDED_URL",
    ),
    ApiSource(
        service="NowonNewsGosiList",
        label="노원구 고시",
        issuer="노원구",
        title_field="TITLE",
        body_field="DESCRIPTION",
        date_field="PUBDATE",
        date_format="%Y-%m-%d",
        id_field=None,
        link_field="LINK",
    ),
)

RELATED_TERMS: Final[tuple[str, ...]] = (
    "재개발",
    "재건축",
    "정비구역",
    "정비계획",
    "재정비촉진",
    "모아타운",
    "소규모주택정비 관리계획",
)
EXCLUDED_TERMS: Final[tuple[str, ...]] = ("가로주택", "소규모재건축", "자율주택", "공공주택 복합", "리모델링")
# 단계 순서: 여러 개가 걸리면 뒤 단계 하나를 쓴다.
STAGE_ORDER: Final[tuple[str, ...]] = (
    "designated",
    "committee",
    "association",
    "project",
    "disposal",
    "construction",
    "completed",
    "notified",
)
STAGE_PATTERNS: Final[dict[str, re.Pattern[str]]] = {
    "designated": re.compile(r"정비구역 ?지정|정비계획 결정 및 정비구역"),
    "committee": re.compile(r"추진위원회"),
    "association": re.compile(r"조합설립"),
    "project": re.compile(r"사업시행계획(\(변경\))?인가"),
    "disposal": re.compile(r"관리처분계획(\(변경\))?인가"),
    "construction": re.compile(r"착공"),
    "completed": re.compile(r"준공인가"),
}
# 사업 이름 부분의 끝: 이 말들이 처음 나오는 곳 앞까지가 구역 이름이다.
NAME_CUT_TERMS: Final[tuple[str, ...]] = (
    "재개발",
    "재건축",
    "주택정비형",
    "도시정비형",
    "정비사업",
    "재정비촉진구역",
    "아파트",
)
_NAME_CUT_RE: Final[re.Pattern[str]] = re.compile("|".join(re.escape(t) for t in NAME_CUT_TERMS))

_HEAD_RE: Final[re.Pattern[str]] = re.compile(
    r"^\[(?P<issuer>[^\[\]]+?) (?P<kind>고시|공고) 제(?P<number>\d{4}-\d+)호\]\s*(?P<rest>.*)$"
)
_SECTION_RE: Final[re.Pattern[str]] = re.compile(r"^(?:\d{1,2}월 \d주 )?(?:시보|구보)$")
_SCRIPT_RE: Final[re.Pattern[str]] = re.compile(r"<(script|style)\b.*?</\1>", re.IGNORECASE | re.DOTALL)
_BREAK_RE: Final[re.Pattern[str]] = re.compile(r"<br\s*/?>|</p>|</li>|</div>|</h\d>", re.IGNORECASE)
_TAG_RE: Final[re.Pattern[str]] = re.compile(r"<[^>]+>")
_DATE_RE: Final[re.Pattern[str]] = re.compile(r"(\d{4}-\d{2}-\d{2})")
_CONTENT_START_RE: Final[re.Pattern[str]] = re.compile(r"id=['\"]post_content['\"]")


@dataclass(frozen=True)
class Post:
    """시보 글 한 건(피드 항목)."""

    title: str
    url: str
    published: str
    week: str


@dataclass(frozen=True)
class Notice:
    """시보 본문의 고시 · 공고 한 줄."""

    issuer: str
    kind: str
    number: str
    title: str
    section: str
    post_url: str


def parse_feed(xml_text: str) -> list[Post]:
    """RSS 피드에서 시보 글만 골라 낸다.

    Args:
        xml_text: 피드 XML 본문.

    Returns:
        제목이 시보 형식인 글 목록(피드 순서).
    """
    root = ElementTree.fromstring(xml_text)
    posts: list[Post] = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        match = TITLE_RE.search(title)
        if match is None:
            continue
        url = (item.findtext("link") or "").strip()
        date_match = _DATE_RE.search((item.findtext("pubDate") or "").strip())
        published = date_match.group(1) if date_match else ""
        week = f"{match.group(1)}월 {match.group(2)}주"
        posts.append(Post(title=title, url=url, published=published, week=week))
    return posts


def _body_lines(page_html: str) -> list[str]:
    """본문 영역의 텍스트 줄. 스크립트 · 태그를 지우고 줄바꿈은 살린다."""
    start = _CONTENT_START_RE.search(page_html)
    text = page_html[start.start() :] if start else page_html
    text = _SCRIPT_RE.sub("", text)
    text = _BREAK_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    return html_lib.unescape(text).split("\n")


def parse_post(page_html: str, post_url: str) -> list[Notice]:
    """시보 본문에서 고시 · 공고 줄을 읽는다.

    「[발행처 종류 제번호호] 제목」 으로 시작하는 줄마다 한 건을 만들고, 다음 「[」 머리나 소제목 앞까지를
    제목으로 삼는다. 같은 (발행처, 종류, 번호)는 처음 것만 남긴다.

    Args:
        page_html: 시보 글 HTML.
        post_url: 글 주소(고시에 붙여 둔다).

    Returns:
        고시 · 공고 목록(본문 순서).
    """
    entries: list[dict[str, Any]] = []
    section = ""
    current: dict[str, Any] | None = None
    for raw in _body_lines(page_html):
        line = " ".join(raw.split())
        if not line:
            continue
        if _SECTION_RE.match(line):
            section = line
            current = None
            continue
        head = _HEAD_RE.match(line)
        if head is not None:
            current = {
                "issuer": head.group("issuer"),
                "kind": head.group("kind"),
                "number": head.group("number"),
                "parts": [head.group("rest")],
                "section": section,
            }
            entries.append(current)
            continue
        if current is not None:
            current["parts"].append(line)

    notices: list[Notice] = []
    seen: set[tuple[str, str, str]] = set()
    for entry in entries:
        key = (entry["issuer"], entry["kind"], entry["number"])
        if key in seen:
            continue
        seen.add(key)
        title = " ".join(p for p in entry["parts"] if p).strip()
        notices.append(
            Notice(
                issuer=entry["issuer"],
                kind=entry["kind"],
                number=entry["number"],
                title=title,
                section=entry["section"],
                post_url=post_url,
            )
        )
    return notices


def classify(title: str, kind: str) -> tuple[str, str | None, bool]:
    """고시 · 공고 제목을 분류한다.

    Args:
        title: 제목(사업 이름 포함).
        kind: 「고시」 또는 「공고」.

    Returns:
        (category, stage, is_change). category 는 unrelated · decision(고시) · notice(공고).
        stage 는 고시에만 붙고, 해당 없으면 None.
    """
    is_change = "(변경)" in title or "변경인가" in title or "경미한" in title
    excluded = any(term in title for term in EXCLUDED_TERMS)
    related = any(term in title for term in RELATED_TERMS)
    if excluded or not related:
        return "unrelated", None, is_change
    if kind != "고시":
        return "notice", None, is_change

    found = [name for name in STAGE_ORDER if name in STAGE_PATTERNS and STAGE_PATTERNS[name].search(title)]
    if "모아타운" in title and "관리계획" in title:
        found.append("notified")
    stage = max(found, key=STAGE_ORDER.index) if found else None
    return "decision", stage, is_change


def notice_zone(notice: Notice, zones: Sequence[Mapping[str, Any]]) -> str | None:
    """고시 제목의 사업 이름으로 구역 id 를 맞춘다. 못 정하면 None.

    구 발행이면 발행처 이름을 자치구로 쓴다. 서울특별시 발행이면 같은 이름 구역이 하나의 자치구에만 있을 때만
    그 자치구로 맞춘다(추측하지 않는다).

    Args:
        notice: 고시 한 건.
        zones: 구역 문서 목록.

    Returns:
        구역 id 또는 None.
    """
    cut = _NAME_CUT_RE.search(notice.title)
    if cut is None:
        return None
    name = notice.title[: cut.start()].strip()
    core = zone_core(name)
    if not name or not core:
        return None
    if notice.issuer != "서울특별시":
        return resolve_zone(name, notice.issuer, zones)
    sggs = {z.get("sgg") for z in zones if zone_core(str(z.get("name") or "")) == core}
    if len(sggs) != 1:
        return None
    return resolve_zone(name, next(iter(sggs)), zones)


def http_get(url: str) -> str:
    """주소를 받아 텍스트로 돌려준다. 요청 전에 1초를 쉰다(공공 사이트 예의).

    Args:
        url: 받을 주소.

    Returns:
        응답 본문(UTF-8, 해석 못 하는 글자는 대체).
    """
    time.sleep(REQUEST_INTERVAL_S)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S, context=ssl_context()) as response:
        raw: bytes = response.read()
    return raw.decode("utf-8", errors="replace")


def _seen_post_urls(research_dir: Path) -> set[str]:
    """이전 gosi-*.json 에 적힌 글 주소 모음."""
    seen: set[str] = set()
    for path in sorted(research_dir.glob("gosi-*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for post in doc.get("posts", []):
            seen.add(str(post["url"]))
    return seen


_WEEK_RE: Final[re.Pattern[str]] = re.compile(r"(\d{1,2})월 (\d)주")


def gazette_thursday(week: str, published: str) -> str | None:
    """시보 글 제목의 「N월 M주」를 그 달의 M번째 목요일(시보 발행일)로 바꾼다.

    글 날짜(발행일)는 보통 다음 주라서 쓰지 않는다. 연도는 글 날짜의 연도를 쓰되, 12월 시보를 1월에 받은
    경우처럼 달이 멀면 한 해 옮긴다.

    Args:
        week: 「N월 M주」 문자열(Post.week).
        published: 글 날짜 ISO(YYYY-MM-DD). 없으면 None.

    Returns:
        목요일 ISO 날짜, 해석할 수 없으면 None.
    """
    match = _WEEK_RE.search(week)
    if match is None or len(published) < 7 or not published[:4].isdigit():
        return None
    month, nth = int(match.group(1)), int(match.group(2))
    pub_year, pub_month = int(published[:4]), int(published[5:7])
    year = pub_year
    if month - pub_month > 6:
        year -= 1
    elif pub_month - month > 6:
        year += 1
    if not 1 <= month <= 12 or nth < 1:
        return None
    first = datetime.date(year, month, 1)
    thursday = first + datetime.timedelta(days=(3 - first.weekday()) % 7 + 7 * (nth - 1))
    if thursday.month != month:
        return None
    return thursday.isoformat()


def load_gosi_notices(research_dir: Path) -> list[dict[str, Any]]:
    """모든 gosi-*.json 의 고시를 합친다(같은 발행처·종류·번호·정규 제목은 나중 파일이 이긴다).

    서울시는 같은 번호를 다른 고시에 다시 쓰기도 해서(제2026-653호) 제목까지 키에 넣는다.

    Args:
        research_dir: 연구 폴더.

    Returns:
        고시 사전 목록(category · stage · zone_id 포함).
    """
    merged: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for path in sorted(research_dir.glob("gosi-*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for notice in doc.get("notices", []):
            key = (notice["issuer"], notice["kind"], notice["number"], _norm_title(str(notice["title"])))
            merged[key] = notice
    return list(merged.values())


class ApiError(Exception):
    """고시공고 API 한 종류를 받지 못했을 때의 오류(인증키는 가린 메시지)."""


@dataclass(frozen=True)
class ApiNotice:
    """고시공고 API 글 한 건(분류 뒤, 본문은 버린 상태).

    Attributes:
        source: 출처 표시 이름.
        issuer: 발행처.
        kind: 「고시」 또는 「공고」(제목으로 추정).
        number: 발행처 안에서 안정적인 식별자(서비스:글번호 또는 해시).
        title: 제목.
        date: 글 날짜.
        url: 글 주소(없으면 빈 문자열).
        category: unrelated 를 뺀 decision · notice.
        stage: 고시 단계 또는 None.
        is_change: 변경 고시 여부.
    """

    source: str
    issuer: str
    kind: str
    number: str
    title: str
    date: datetime.date
    url: str
    category: str
    stage: str | None
    is_change: bool


def _norm_title(title: str) -> str:
    """중복 비교용 제목: 공백 · 괄호 · 따옴표 · 문장부호를 지우고 소문자로."""
    return re.sub(r"[\s\[\]()「」『』'\"·,.~]", "", title).lower()


def _row_date(value: object, date_format: str) -> datetime.date | None:
    """행의 날짜 값을 날짜로. 해석 못 하면 None."""
    width = len(datetime.datetime(2000, 1, 1).strftime(date_format))
    text = str(value or "").strip()[:width]
    try:
        return datetime.datetime.strptime(text, date_format).date()
    except ValueError:
        return None


def _api_classify(title: str, kind: str) -> tuple[str, str | None, bool]:
    """API 글 분류. 제목만 본다 — 본문의 말로는 관련을 판단하지 않는다(잡음 방지, 2026-12-05).

    제목이 classify 규칙에 걸리면 그 결과를 쓰고, 걸리지 않으면 제목에 정비 말이 있을 때만 관련으로 본다.

    Args:
        title: 제목.
        kind: 「고시」 또는 「공고」.

    Returns:
        (category, stage, is_change). 관련 없으면 category 가 unrelated.
    """
    category, stage, is_change = classify(title, kind)
    if category != "unrelated":
        return category, stage, is_change
    if any(term in title for term in EXCLUDED_TERMS):
        return "unrelated", None, is_change
    if not any(term in title for term in RELATED_TERMS):
        return "unrelated", None, is_change
    return ("decision" if kind == "고시" else "notice"), None, is_change


def _row_to_notice(source: ApiSource, row: Mapping[str, Any]) -> ApiNotice | None:
    """API 행 한 건을 고시로. 날짜가 없거나 정비와 무관하면 None.

    Args:
        source: 출처 대응표.
        row: API 행.

    Returns:
        고시 글 또는 None.
    """
    title = " ".join(str(row.get(source.title_field) or "").split())
    day = _row_date(row.get(source.date_field), source.date_format)
    if not title or day is None:
        return None
    kind = "고시" if "고시" in title else "공고"
    category, stage, is_change = _api_classify(title, kind)
    if category == "unrelated":
        return None
    url = str(row.get(source.link_field) or "").strip() if source.link_field else ""
    ident = str(row.get(source.id_field) or "").strip() if source.id_field else ""
    if not ident:
        ident = hashlib.sha1(f"{title}|{day.isoformat()}|{url}".encode()).hexdigest()[:12]
    return ApiNotice(
        source=source.label,
        issuer=source.issuer,
        kind=kind,
        number=f"{source.service}:{ident}",
        title=title,
        date=day,
        url=url,
        category=category,
        stage=stage,
        is_change=is_change,
    )


def _page_rows(service: str, doc: object) -> tuple[int, list[dict[str, Any]]]:
    """응답 한 쪽에서 전체 건수와 행. 결과 코드가 INFO-000 · INFO-200 이 아니면 ApiError.

    Args:
        service: 서비스 이름.
        doc: JSON 으로 읽은 응답.

    Returns:
        (list_total_count, 행 목록).

    Raises:
        ApiError: 결과 코드 오류 또는 형식이 다를 때.
    """
    if not isinstance(doc, dict):
        raise ApiError(f"{service}: 응답 형식이 아니다")
    block = doc.get(service)
    result = block.get("RESULT") if isinstance(block, dict) else doc.get("RESULT")
    if not isinstance(result, dict):
        raise ApiError(f"{service}: 결과 코드가 없다")
    code = str(result.get("CODE", ""))
    if code == "INFO-200":
        return 0, []
    if code != "INFO-000" or not isinstance(block, dict):
        raise ApiError(f"{service}: {code} {result.get('MESSAGE', '')}".rstrip())
    try:
        total = int(block.get("list_total_count") or 0)
    except (TypeError, ValueError) as exc:
        raise ApiError(f"{service}: 전체 건수를 읽지 못했다") from exc
    rows = [r for r in (block.get("row") or []) if isinstance(r, dict)]
    return total, rows


def _fetch_pages(
    source: ApiSource, key: str, since: datetime.date, http_get: Callable[[str], str]
) -> list[Any]:
    """새 글부터 쪽을 넘기며 받는다. 기간 밖 글이 나오거나 전체를 다 받으면, 또는 5쪽이면 멈춘다."""
    pages: list[Any] = []
    for index in range(API_MAX_PAGES):
        start = index * API_PAGE_SIZE + 1
        end = start + API_PAGE_SIZE - 1
        url = f"{GOSI_API_BASE}/{key}/json/{source.service}/{start}/{end}/"
        try:
            text = http_get(url)
        except (OSError, ValueError) as exc:
            raise ApiError(f"{source.label}: 요청 실패 {exc}") from exc
        try:
            doc: Any = json.loads(text)
        except ValueError as exc:
            raise ApiError(f"{source.service}: 응답을 해석하지 못했다") from exc
        pages.append(doc)
        total, rows = _page_rows(source.service, doc)
        if not rows or end >= total:
            break
        dates = [_row_date(r.get(source.date_field), source.date_format) for r in rows]
        oldest = min((d for d in dates if d is not None), default=None)
        if oldest is not None and oldest < since:
            break
    return pages


def _cached_pages(
    source: ApiSource,
    key: str,
    since: datetime.date,
    http_get: Callable[[str], str],
    day: datetime.date,
    cache_dir: Path,
) -> list[Any]:
    """같은 날 받은 응답이 있으면 그것을 쓰고, 없으면 받아서 저장한다(응답 본문만, 주소 · 키는 없음)."""
    path = cache_dir / f"{source.service}_{day:%Y%m%d}.json"
    if path.is_file():
        try:
            return list(json.loads(path.read_text(encoding="utf-8"))["pages"])
        except (ValueError, KeyError, TypeError):
            pass
    pages = _fetch_pages(source, key, since, http_get)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pages": pages}, ensure_ascii=False), encoding="utf-8")
    return pages


def fetch_api_notices(
    source: ApiSource,
    key: str,
    since: datetime.date,
    http_get: Callable[[str], str],
    *,
    today: datetime.date | None = None,
    cache_dir: Path = API_CACHE_DIR,
) -> list[ApiNotice]:
    """고시공고 API 한 종류에서 기간 안의 정비 관련 고시를 받는다.

    Args:
        source: 출처 대응표.
        key: 인증키(오류 메시지에서는 가린다).
        since: 이 날짜 이후 글만 남긴다.
        http_get: 주소 → 본문 함수(테스트에서는 가짜).
        today: 받은 날짜(캐시 이름). None 이면 오늘.
        cache_dir: 응답 캐시 폴더.

    Returns:
        ApiNotice 목록(새 글 순서).

    Raises:
        ApiError: 요청 · 결과 코드 · 형식 오류(키는 가린다).
    """
    day = today or datetime.date.today()
    try:
        pages = _cached_pages(source, key, since, http_get, day, cache_dir)
        notices: list[ApiNotice] = []
        for doc in pages:
            _, rows = _page_rows(source.service, doc)
            for row in rows:
                row_day = _row_date(row.get(source.date_field), source.date_format)
                if row_day is None or row_day < since:
                    continue
                notice = _row_to_notice(source, row)
                if notice is not None:
                    notices.append(notice)
    except ApiError as exc:
        raise ApiError(mask(str(exc), key)) from None
    return notices


def _load_api_key(api_key: str | None) -> str:
    """인증키. 인자가 None 이면 환경 변수 · .env.local 에서 읽고, 없으면 빈 문자열."""
    if api_key is not None:
        return api_key
    try:
        return load_key()
    except TradesError:
        return ""


def _read_doc(path: Path) -> dict[str, Any]:
    """하루치 gosi 파일을 읽는다. 없으면 빈 사전."""
    if not path.is_file():
        return {}
    doc: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return doc


def _known_api_state(research_dir: Path) -> tuple[set[tuple[str, str, str]], set[tuple[str, str]]]:
    """이전 gosi 파일의 (발행처, 종류, 번호) 와 (정규 제목, 날짜) 모음."""
    keys: set[tuple[str, str, str]] = set()
    titles: set[tuple[str, str]] = set()
    for path in sorted(research_dir.glob("gosi-*.json")):
        for notice in _read_doc(path).get("notices", []):
            keys.add((notice["issuer"], notice["kind"], notice["number"]))
            if notice.get("date"):
                titles.add((_norm_title(notice["title"]), notice["date"]))
    return keys, titles


def collect_gosi(
    today: datetime.date,
    research_dir: Path,
    zones: Sequence[Mapping[str, Any]],
    fetch: Callable[[str], str],
    days: int = 10,
    *,
    use_api: bool = True,
    api_key: str | None = None,
    api_get: Callable[[str], str] | None = None,
    api_cache_dir: Path = API_CACHE_DIR,
) -> Path | None:
    """피드에서 새 시보 글과 구 고시공고 API 글을 받아 research/gosi-YYYY-MM-DD.json 으로 저장한다.

    시보 글은 새 글만 본다. API 는 최근 21일을 받되, 이미 저장된 고시와 시보 고시(제목 · 날짜가 같은 것)는
    버린다. API 한 종류가 실패해도 나머지는 계속 받고, 실패는 `errors` 에 적는다.

    Args:
        today: 기준일.
        research_dir: 연구 폴더.
        zones: 구역 문서 목록.
        fetch: 주소 → 본문 텍스트(실제 실행은 http_get, 테스트는 가짜).
        days: 기준일 앞 며칠 안의 시보 글만 볼지.
        use_api: 구 고시공고 API 를 쓸지.
        api_key: 인증키. None 이면 환경 변수 · .env.local 에서 읽는다.
        api_get: API 주소 → 본문 함수. None 이면 http_get.
        api_cache_dir: API 응답 캐시 폴더(같은 날 다시 실행하면 API 를 부르지 않는다).

    Returns:
        저장한 파일 경로. 새 글 · 새 고시 · 오류가 없으면 None.
    """
    posts = parse_feed(fetch(FEED_URL))
    seen = _seen_post_urls(research_dir)
    start = today - datetime.timedelta(days=days)
    new_posts = [
        p
        for p in posts
        if p.url not in seen and p.published and start <= datetime.date.fromisoformat(p.published) <= today
    ]
    path = research_dir / f"gosi-{today.isoformat()}.json"
    prior = _read_doc(path)
    known_keys, known_titles = _known_api_state(research_dir)

    notices_out: list[dict[str, Any]] = []
    gazette_titles: set[tuple[str, str]] = set()
    for post in new_posts:
        lead_date = gazette_thursday(post.week, post.published) or post.published
        for notice in parse_post(fetch(post.url), post.url):
            category, stage, is_change = classify(notice.title, notice.kind)
            if category == "unrelated":
                continue
            # 구 API 는 글 날짜(발행일)로, 소식 쪽은 시보 목요일로 적을 수 있어 둘 다 중복 키로 쓴다.
            gazette_titles.add((_norm_title(notice.title), lead_date))
            gazette_titles.add((_norm_title(notice.title), post.published))
            notices_out.append(
                {
                    "issuer": notice.issuer,
                    "kind": notice.kind,
                    "number": notice.number,
                    "title": notice.title,
                    "section": notice.section,
                    "post_url": notice.post_url,
                    "category": category,
                    "stage": stage,
                    "is_change": is_change,
                    "zone_id": notice_zone(notice, zones),
                    "source": GAZETTE_LABEL,
                    "date": lead_date,
                    "posted": post.published,
                    "gazette_date": lead_date,
                }
            )

    errors: list[dict[str, str]] = []
    api_added = 0
    if use_api:
        key = _load_api_key(api_key)
        since = today - datetime.timedelta(days=API_LOOKBACK_DAYS)
        if not key:
            errors.append(
                {"source": "인증키", "error": "SEOUL_OPENAPI_KEY 가 없어 구 고시공고 API 를 건너뛴다"}
            )
        else:
            getter = api_get or http_get
            seen_titles = gazette_titles | known_titles
            for source in API_SOURCES:
                try:
                    items = fetch_api_notices(
                        source, key, since, getter, today=today, cache_dir=api_cache_dir
                    )
                except ApiError as exc:
                    errors.append({"source": source.label, "error": str(exc)})
                    continue
                for item in items:
                    title_key = (_norm_title(item.title), item.date.isoformat())
                    if title_key in seen_titles or (item.issuer, item.kind, item.number) in known_keys:
                        continue
                    seen_titles.add(title_key)
                    known_keys.add((item.issuer, item.kind, item.number))
                    shaped = Notice(
                        issuer=item.issuer,
                        kind=item.kind,
                        number=item.number,
                        title=item.title,
                        section="",
                        post_url=item.url,
                    )
                    notices_out.append(
                        {
                            "issuer": item.issuer,
                            "kind": item.kind,
                            "number": item.number,
                            "title": item.title,
                            "section": "",
                            "post_url": item.url,
                            "category": item.category,
                            "stage": item.stage,
                            "is_change": item.is_change,
                            "zone_id": notice_zone(shaped, zones),
                            "source": item.source,
                            "date": item.date.isoformat(),
                        }
                    )
                    api_added += 1

    if not new_posts and api_added == 0 and not errors:
        return None

    posts_out: list[dict[str, Any]] = list(prior.get("posts", []))
    known_urls = {str(p["url"]) for p in posts_out}
    for post in new_posts:
        if post.url not in known_urls:
            posts_out.append(
                {"title": post.title, "url": post.url, "published": post.published, "week": post.week}
            )
    doc: dict[str, Any] = {
        "as_of": today.isoformat(),
        "source": FEED_URL,
        "api_sources": [s.label for s in API_SOURCES] if use_api else [],
        "posts": posts_out,
        "notices": list(prior.get("notices", [])) + notices_out,
        "errors": errors,
    }
    research_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_json(doc), encoding="utf-8")
    return path
