"""소식 · 영상 후보를 구역에 붙여 items.json 항목과 빌드 보고서를 만드는 모듈.

소식은 Codex 웹 검색이 낸 마크다운 표(research/news-*.md)에서, 영상은 ego lite 검색 결과
(research/youtube-*.json)에서 읽는다. 둘 다 「단서」라서 화면의 판정은 팩트체크 기록(verify)에서 온다.
구역 맞춤은 추측하지 않는다 — 후보가 정확히 하나일 때만 구역 id 를 준다.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from pipeline.match import norm_name
from pipeline.verify import Record
from pipeline.zones import STAGES

ALLOWED_HOST_SUFFIXES: Final[tuple[str, ...]] = (
    "go.kr",
    "korea.kr",
    "or.kr",
    "kr.or.kr",
    "yna.co.kr",
    "yonhapnewstv.co.kr",
    "newsis.com",
    "news1.kr",
    "kbs.co.kr",
    "imbc.com",
    "sbs.co.kr",
    "jtbc.co.kr",
    "ytn.co.kr",
    "mbn.co.kr",
    "chosun.com",
    "joongang.co.kr",
    "donga.com",
    "hani.co.kr",
    "khan.co.kr",
    "hankookilbo.com",
    "kmib.co.kr",
    "seoul.co.kr",
    "munhwa.com",
    "segye.com",
    "mk.co.kr",
    "hankyung.com",
    "sedaily.com",
    "edaily.co.kr",
    "mt.co.kr",
    "mtn.co.kr",
    "fnnews.com",
    "heraldcorp.com",
    "asiae.co.kr",
    "ajunews.com",
    "etnews.com",
    "newspim.com",
    "dnews.co.kr",
    "kyeonggi.com",
    "kyeongin.com",
    "kgnews.co.kr",
    "joongboo.com",
    "incheonilbo.com",
    "kihoilbo.co.kr",
    "mygoyang.com",
    "tf.co.kr",
    "skbroadband.com",
    "nocutnews.co.kr",
    "ohmynews.com",
    "pressian.com",
    "dailyguard.co.kr",
    "railnews.co.kr",
    "redaily.co.kr",
)


_DEFAULT_PORTS: Final[dict[str, int]] = {"http": 80, "https": 443}
NEWS_HEADER: Final[tuple[str, ...]] = (
    "구역명",
    "자치구",
    "사업 유형",
    "주장된 단계 변화",
    "변화 날짜",
    "세대수·층수",
    "발행처",
    "기사 날짜",
    "URL",
)
NEWS_PRIMARY_HEADER_PREFIX: Final[str] = "1차 출처"
NEWS_COLUMNS: Final[int] = 10
MAX_REJECTED_SAMPLES: Final[int] = 30
UNFOUND: Final[str] = "못 찾음"
_SEPARATOR_CELL_RE: Final[re.Pattern[str]] = re.compile(r"^:?-{2,}:?$")
_BOLD_RE: Final[re.Pattern[str]] = re.compile(r"\*\*(.*?)\*\*")
_MD_LINK_RE: Final[re.Pattern[str]] = re.compile(r"\[[^\]]*\]\((https?://[^)\s]+)\)")
_BARE_URL_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s)\]|]+")
_PAREN_RE: Final[re.Pattern[str]] = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_SUFFIX_WORDS: Final[tuple[str, ...]] = ("재정비촉진", "아파트", "재건축", "재개발")
_DAY_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}")
_DONG_RE: Final[re.Pattern[str]] = re.compile(r"\s*([가-힣]+동)")
_PAREN_LOT_RE: Final[re.Pattern[str]] = re.compile(r"\(([^)]*)\)")
KIND_ALIAS: Final[dict[str, str]] = {
    "redev": "재개발",
    "rebuild": "재건축",
    "sintong": "신속통합기획",
    "moatown": "모아타운",
}
_VERDICT_RANK: Final[dict[str, int]] = {"confirmed": 2, "conflict": 1, "pending": 0}
# 주장 문구 → 단계. 「조합설립추진위원회」 안의 「조합설립」은 조합설립 단계가 아니다.
_CLAIM_STAGE_PATTERNS: Final[dict[str, re.Pattern[str]]] = {
    "designated": re.compile(r"구역\s*지정"),
    "committee": re.compile(r"추진위원회"),
    "association": re.compile(r"조합설립(?!추진)"),
    "design_review": re.compile(r"건축심의"),
    "project": re.compile(r"사업시행(계획)?인가"),
    "disposal": re.compile(r"관리처분"),
    "construction": re.compile(r"착공"),
    "completed": re.compile(r"준공"),
}
_CLAIM_ORDER: Final[tuple[str, ...]] = (*STAGES, "completed")


@dataclass(frozen=True)
class NewsLead:
    """소식 표의 한 행.

    Attributes:
        zone_name: 구역명 칸.
        sgg: 자치구 칸.
        biz_text: 사업 유형 칸.
        claim_text: 주장된 단계 변화 칸.
        date_text: 변화 날짜 칸.
        size_text: 세대수·층수 칸.
        publisher: 발행처 칸.
        published_text: 기사 날짜 칸.
        urls: URL 칸의 주소들.
        primary_urls: 1차 출처 칸의 주소들(「못 찾음」이면 빈 튜플).
        source_file: 읽은 파일 이름.
    """

    zone_name: str
    sgg: str
    biz_text: str
    claim_text: str
    date_text: str
    size_text: str
    publisher: str
    published_text: str
    urls: tuple[str, ...]
    primary_urls: tuple[str, ...]
    source_file: str


def host_allowed(url: str) -> bool:
    """소식 · 영상 주소의 호스트가 허용 도메인인지 본다.

    http(s) 이고, 포트가 기본값(또는 없음)이고, 호스트가 허용 접미사와 같거나 그 하위일 때만 True.

    Args:
        url: 검사할 주소.

    Returns:
        허용이면 True.
    """
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in _DEFAULT_PORTS:
        return False
    if port is not None and port != _DEFAULT_PORTS[parts.scheme]:
        return False
    host = (parts.hostname or "").lower()
    if not host:
        return False
    return any(host == s or host.endswith("." + s) for s in ALLOWED_HOST_SUFFIXES)


def _clean(cell: str) -> str:
    """칸 글자에서 굵게 표시를 지우고 양끝 공백을 뗀다."""
    return _BOLD_RE.sub(r"\1", cell).strip()


def _urls_in(cell: str) -> tuple[str, ...]:
    """칸 안의 주소들. 마크다운 링크를 우선하고, 없으면 맨 주소를 본다."""
    found = _MD_LINK_RE.findall(cell)
    if not found:
        found = _BARE_URL_RE.findall(cell)
    out: list[str] = []
    for url in found:
        if url not in out:
            out.append(url)
    return tuple(out)


def _split_row(line: str) -> list[str] | None:
    """마크다운 표 한 줄을 칸 목록으로 나눈다. 표 줄이 아니면 None."""
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")) or len(stripped) < 2:
        return None
    return [c.strip() for c in stripped[1:-1].split("|")]


def _is_news_header(cells: list[str]) -> bool:
    """SPEC 이 정한 10칸 머리글인지 본다."""
    if len(cells) != NEWS_COLUMNS:
        return False
    if tuple(cells[:9]) != NEWS_HEADER:
        return False
    return cells[9].startswith(NEWS_PRIMARY_HEADER_PREFIX)


def _is_separator(cells: list[str]) -> bool:
    """마크다운 구분 줄(|---|---|)인지 본다."""
    return all(_SEPARATOR_CELL_RE.match(c) for c in cells if c)


def parse_news_markdown(text: str, source_file: str) -> list[NewsLead]:
    """소식 마크다운에서 10칸 머리글을 가진 표의 행을 읽는다.

    머리글과 구분 줄은 건너뛰고, 칸 수가 다른 줄도 건너뛴다. 같은 (구역명, 주장, 주소들) 은 한 번만 낸다.

    Args:
        text: 마크다운 본문.
        source_file: 파일 이름(보고용).

    Returns:
        읽은 행 목록(파일 순서).
    """
    leads: list[NewsLead] = []
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    in_table = False
    for line in text.splitlines():
        cells = _split_row(line)
        if cells is None:
            in_table = False
            continue
        if _is_news_header(cells):
            in_table = True
            continue
        if not in_table or _is_separator(cells) or len(cells) != NEWS_COLUMNS:
            continue
        values = [_clean(c) for c in cells]
        urls = _urls_in(cells[8])
        primary = () if values[9] == UNFOUND else _urls_in(cells[9])
        key = (values[0], values[3], urls)
        if key in seen:
            continue
        seen.add(key)
        leads.append(
            NewsLead(
                zone_name=values[0],
                sgg=values[1],
                biz_text=values[2],
                claim_text=values[3],
                date_text=values[4],
                size_text=values[5],
                publisher=values[6],
                published_text=values[7],
                urls=urls,
                primary_urls=primary,
                source_file=source_file,
            )
        )
    return leads


def zone_core(name: str) -> str:
    """구역 이름의 맞춤용 핵심. 괄호 안 내용까지 지우고 정규화한 뒤 끝의 흔한 말을 뗀다.

    예: 「홍제4구역(홍제동 267-1)」 → 「홍제4」, 「북아현4재정비촉진구역」 → 「북아현4」.

    Args:
        name: 구역 이름.

    Returns:
        핵심 문자열(없으면 빈 문자열).
    """
    text = _PAREN_RE.sub("", name)
    core = norm_name(text)
    changed = True
    while changed:
        changed = False
        for word in _SUFFIX_WORDS:
            if core.endswith(word) and len(core) > len(word):
                core = core[: -len(word)]
                changed = True
    return core


def _lot_key(text: str) -> str:
    """지번 비교용 키(정규화 후 공백 없음)."""
    return norm_name(text)


def _paren_lot(name: str) -> str:
    """이름 안 괄호의 지번(예: 「홍제3구역(홍제동 104-41)」 → 「홍제동104-41」). 없으면 빈 문자열."""
    match = _PAREN_LOT_RE.search(name)
    return _lot_key(match.group(1)) if match else ""


def resolve_zone(name: str, sgg: str | None, zones: Sequence[Mapping[str, Any]]) -> str | None:
    """소식의 구역 이름을 구역 id 로 맞춘다. 후보가 정확히 하나일 때만 id 를 준다.

    후보는 zone_core 가 같고 자치구가 같거나 구역의 자치구가 null 인 구역이다. 후보가 여럿이면
    이름 괄호 안의 지번이 구역 지번(lot_text)에 들어 있는 것이 하나일 때만 그것을 고른다.

    Args:
        name: 소식의 구역명.
        sgg: 소식의 자치구(없으면 None).
        zones: 구역 문서 목록.

    Returns:
        구역 id 또는 None.
    """
    core = zone_core(name)
    if not core:
        return None
    candidates = [
        z
        for z in zones
        if zone_core(str(z.get("name") or "")) == core and (z.get("sgg") is None or z.get("sgg") == sgg)
    ]
    if len(candidates) == 1:
        return str(candidates[0]["id"])
    lot = _paren_lot(name)
    if len(candidates) > 1 and lot:
        narrowed = [z for z in candidates if lot in _lot_key(str(z.get("lot_text") or ""))]
        if len(narrowed) == 1:
            return str(narrowed[0]["id"])
    return None


def _dong_of(zone: Mapping[str, Any]) -> str | None:
    """구역 lot_text 앞의 「○○동」. 없으면 None."""
    match = _DONG_RE.match(str(zone.get("lot_text") or ""))
    return match.group(1) if match else None


def video_zone(title: str, description: str, zones: Sequence[Mapping[str, Any]]) -> str | None:
    """영상 제목(+설명)으로 구역을 맞춘다. 맞는 구역이 정확히 하나일 때만 id 를 준다.

    제목(정규화)에 구역 핵심(2자 이상)이 들어 있고, 핵심 바로 뒤가 숫자가 아니어야 한다.
    그리고 제목+설명에 그 구역의 자치구 이름 또는 동 이름이 있어야 한다.

    Args:
        title: 영상 제목.
        description: 영상 설명(없으면 빈 문자열).
        zones: 구역 문서 목록.

    Returns:
        구역 id 또는 None.
    """
    norm_title = norm_name(title)
    text = f"{title} {description}"
    matches: list[str] = []
    for zone in zones:
        core = zone_core(str(zone.get("name") or ""))
        if len(core) < 2:
            continue
        if re.search(re.escape(core) + r"(?!\d)", norm_title) is None:
            continue
        sgg = zone.get("sgg")
        dong = _dong_of(zone)
        if (isinstance(sgg, str) and sgg and sgg in text) or (dong and dong in text):
            matches.append(str(zone["id"]))
    if len(matches) == 1:
        return matches[0]
    return None


def _claim_stage(text: str) -> str | None:
    """주장 문구가 가리키는 단계. 여러 단계가 보이면 가장 뒤의 것, 없으면 None."""
    found = [s for s in _CLAIM_ORDER if _CLAIM_STAGE_PATTERNS[s].search(text)]
    return max(found, key=_CLAIM_ORDER.index) if found else None


def _record_supports_claim(record: Record, claim: str) -> bool:
    """기록이 이 주장 문구를 뒷받침하는지 본다(구역 · 주소는 호출하는 쪽이 맞춘다).

    주장 문구의 단계가 기록의 단계와 같아야 한다. 「불일치」 줄은 보도와 공식 자료가 다르다는 주장이라
    확인 기록이 아니라 불일치 기록(conflict)으로만 뒷받침된다 — 「조합설립인가」 확인 기록이
    「조합설립인가 보도 불일치」 줄을 확인해 주지 않는다.
    """
    stage = _claim_stage(claim)
    if stage is None or record.stage != stage:
        return False
    if "불일치" in claim:
        return record.verdict == "conflict"
    return True


def _verdict_for(
    zone_id: str | None, url: str, records: Sequence[Record], claim: str | None = None
) -> tuple[str, str | None, str | None]:
    """같은 구역이고 주소를 가진 기록 중 가장 나은 판정 · 1차 출처 · 확인일.

    claim 을 주면 그 주장을 뒷받침하는 기록만 본다. 없으면 구역 · 주소만 본다(영상).
    """
    related = [
        r
        for r in records
        if zone_id is not None
        and r.zone_id == zone_id
        and url in r.lead_urls
        and (claim is None or _record_supports_claim(r, claim))
    ]
    if not related:
        return ("pending", None, None)
    best = max(related, key=lambda r: (_VERDICT_RANK.get(r.verdict, -1), r.checked_on))
    return (best.verdict, best.primary_url, best.checked_on)


def _short_day(value: str | None) -> str | None:
    """앞 10자가 YYYY-MM-DD 이면 그 날짜, 아니면 None."""
    if not value:
        return None
    match = _DAY_PREFIX_RE.match(value)
    return match.group(0) if match else None


def _item_id(zone_id: str, url: str) -> str:
    """항목 id: 구역 id 와 주소의 SHA-1 앞 12자."""
    return hashlib.sha1(f"{zone_id} {url}".encode()).hexdigest()[:12]


def _offer(
    offers: dict[str, list[tuple[int, dict[str, Any]]]], iid: str, rank: int, row: dict[str, Any]
) -> None:
    """같은 항목 id 의 후보(판정 순위, 항목)를 추가한다."""
    offers.setdefault(iid, []).append((rank, row))


def _sample(bucket: list[dict[str, Any]], row: dict[str, Any]) -> None:
    """거절 표본을 최대 MAX_REJECTED_SAMPLES 개까지 담는다."""
    if len(bucket) < MAX_REJECTED_SAMPLES:
        bucket.append(row)


def _load_videos(research_dir: Path) -> list[dict[str, Any]]:
    """youtube-*.json 의 영상을 id 기준으로 중복 없이 모은다(파일 이름순)."""
    seen: set[str] = set()
    videos: list[dict[str, Any]] = []
    for path in sorted(research_dir.glob("youtube-*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        results = doc.get("results", {}) if isinstance(doc, dict) else {}
        for query in sorted(results):
            for video in results[query].get("videos", []):
                vid = str(video.get("id", ""))
                if not vid or vid in seen:
                    continue
                seen.add(vid)
                videos.append(video)
    return videos


def build_items(
    research_dir: Path, zones: Sequence[Mapping[str, Any]], records: Sequence[Record]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """소식 · 영상 항목 문서와 빌드 보고서를 만든다.

    Args:
        research_dir: 연구 폴더(news-*.md · youtube-*.json).
        zones: 구역 문서 목록(맞춤 대상, 준공 제외 뒤의 목록).
        records: 팩트체크 기록.

    Returns:
        (items 문서 {"count", "items"}, 보고서).
    """
    zone_ids = {str(z["id"]) for z in zones}
    offers: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    samples: list[dict[str, Any]] = []
    news_leads = 0
    domain_rejected = 0
    news_zone_rejected = 0

    for path in sorted(research_dir.glob("news-*.md")):
        leads = parse_news_markdown(path.read_text(encoding="utf-8"), path.name)
        news_leads += len(leads)
        for lead in leads:
            for url in lead.urls:
                if not host_allowed(url):
                    domain_rejected += 1
                    continue
                zone_id = None
                for rec in records:
                    if url in rec.lead_urls and rec.zone_id in zone_ids:
                        zone_id = rec.zone_id
                        break
                if zone_id is None:
                    zone_id = resolve_zone(lead.zone_name, lead.sgg, zones)
                if zone_id is None:
                    news_zone_rejected += 1
                    _sample(samples, {"type": "news", "name": lead.zone_name, "sgg": lead.sgg})
                    continue
                verdict, primary, checked = _verdict_for(zone_id, url, records, lead.claim_text)
                iid = _item_id(zone_id, url)
                _offer(
                    offers,
                    iid,
                    _VERDICT_RANK.get(verdict, -1),
                    {
                        "id": iid,
                        "zone_id": zone_id,
                        "type": "news",
                        "title": f"{lead.zone_name} — {lead.claim_text}",
                        "publisher": lead.publisher,
                        "published": _short_day(lead.published_text),
                        "url": url,
                        "claim": lead.claim_text,
                        "verdict": verdict,
                        "primary_url": primary,
                        "checked_on": checked,
                    },
                )

    video_zone_rejected = 0
    videos = _load_videos(research_dir)
    for video in videos:
        title = str(video.get("title", ""))
        description = str(video.get("description", "") or "")
        zone_id = video_zone(title, description, zones)
        if zone_id is None:
            video_zone_rejected += 1
            _sample(samples, {"type": "video", "name": title, "sgg": None})
            continue
        url = f"https://www.youtube.com/watch?v={video['id']}"
        verdict, primary, checked = _verdict_for(zone_id, url, records)
        iid = _item_id(zone_id, url)
        _offer(
            offers,
            iid,
            _VERDICT_RANK.get(verdict, -1),
            {
                "id": iid,
                "zone_id": zone_id,
                "type": "video",
                "title": title,
                "publisher": video.get("channel"),
                "published": _short_day(video.get("published")),
                "url": url,
                "claim": None,
                "verdict": verdict,
                "primary_url": primary,
                "checked_on": checked,
            },
        )

    # 같은 (구역, 주소)에 여러 주장이 붙으면 확인 판정이 가장 높은 것을 고른다(같으면 먼저 적힌 것).
    items = {iid: max(options, key=lambda o: o[0])[1] for iid, options in offers.items()}
    rows = sorted(items.values(), key=lambda i: i["id"])
    rows.sort(key=lambda i: i["published"] or "", reverse=True)
    rows.sort(key=lambda i: (i["zone_id"], i["type"]))
    doc: dict[str, Any] = {"count": len(rows), "items": rows}
    news_count = sum(1 for i in rows if i["type"] == "news")
    report: dict[str, Any] = {
        "news": {
            "leads": news_leads,
            "items": news_count,
            "rejected": {"domain": domain_rejected, "zone": news_zone_rejected},
        },
        "videos": {
            "found": len(videos),
            "items": len(rows) - news_count,
            "rejected": {"zone": video_zone_rejected},
        },
        "rejected_zone_samples": samples,
    }
    return doc, report


__all__ = [
    "ALLOWED_HOST_SUFFIXES",
    "NewsLead",
    "build_items",
    "host_allowed",
    "parse_news_markdown",
    "resolve_zone",
    "video_zone",
    "zone_core",
]
