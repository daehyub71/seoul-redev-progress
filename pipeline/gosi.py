"""서울시 시보(도시계획 열람공고 · 결정고시) 글을 모아 정비 고시를 단서로 만드는 모듈.

news.seoul.go.kr/citybuild 의 주간 글
(「서울시 및 자치구 도시계획 관련 주요 열람공고 및 결정고시(N월 M주)」)에서
「[발행처 종류 제번호호] 제목」 줄을 읽고, 정비 사업 고시를 단계(stage)로 분류한다.
이 결과는 단서다. 단계 값은 팩트체크를 거쳐 세션에서 손으로 반영한다.
구역 맞춤은 추측하지 않는다 — pipeline.items.resolve_zone 의 규칙(후보가 하나일 때만)을 그대로 쓴다.
"""

from __future__ import annotations

import datetime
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
from pipeline.zones import dump_json

FEED_URL: Final[str] = "https://news.seoul.go.kr/citybuild/feed"
TITLE_RE: Final[re.Pattern[str]] = re.compile(
    r"도시계획 관련 주요 열람공고 및 결정고시\((\d{1,2})월 (\d)주\)"
)
USER_AGENT: Final[str] = "seoul-redev-progress/0.1 (+public data map)"
REQUEST_INTERVAL_S: Final[float] = 1.0
TIMEOUT_S: Final[int] = 30

# 구 고시공고 API(공공데이터포털, 인증키 필요). 키 받은 뒤 T3-8b 에서 채운다.
DISTRICT_APIS: Final[dict[str, str]] = {}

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


def load_gosi_notices(research_dir: Path) -> list[dict[str, Any]]:
    """모든 gosi-*.json 의 고시를 합친다(같은 발행처·종류·번호는 나중 파일이 이긴다).

    Args:
        research_dir: 연구 폴더.

    Returns:
        고시 사전 목록(category · stage · zone_id 포함).
    """
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for path in sorted(research_dir.glob("gosi-*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for notice in doc.get("notices", []):
            merged[(notice["issuer"], notice["kind"], notice["number"])] = notice
    return list(merged.values())


def collect_gosi(
    today: datetime.date,
    research_dir: Path,
    zones: Sequence[Mapping[str, Any]],
    fetch: Callable[[str], str],
    days: int = 10,
) -> Path | None:
    """피드에서 새 시보 글을 받아 관련 고시를 research/gosi-YYYY-MM-DD.json 으로 저장한다.

    Args:
        today: 기준일.
        research_dir: 연구 폴더.
        zones: 구역 문서 목록.
        fetch: 주소 → 본문 텍스트(실제 실행은 http_get, 테스트는 가짜).
        days: 기준일 앞 며칠 안의 글만 볼지.

    Returns:
        저장한 파일 경로. 새 글이 없으면 None.
    """
    posts = parse_feed(fetch(FEED_URL))
    seen = _seen_post_urls(research_dir)
    start = today - datetime.timedelta(days=days)
    new_posts = [
        p
        for p in posts
        if p.url not in seen and p.published and start <= datetime.date.fromisoformat(p.published) <= today
    ]
    if not new_posts:
        return None

    notices_out: list[dict[str, Any]] = []
    for post in new_posts:
        for notice in parse_post(fetch(post.url), post.url):
            category, stage, is_change = classify(notice.title, notice.kind)
            if category == "unrelated":
                continue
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
                }
            )

    doc: dict[str, Any] = {
        "as_of": today.isoformat(),
        "source": FEED_URL,
        "posts": [
            {"title": p.title, "url": p.url, "published": p.published, "week": p.week} for p in new_posts
        ],
        "notices": notices_out,
    }
    research_dir.mkdir(parents=True, exist_ok=True)
    path = research_dir / f"gosi-{today.isoformat()}.json"
    path.write_text(dump_json(doc), encoding="utf-8")
    return path
