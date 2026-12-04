"""pipeline.gosi 테스트: 피드 · 시보 본문 파싱 · 분류 · 구역 맞춤 · 수집 파일.

고정 응답(tests/fixtures)으로만 돌린다. 네트워크는 쓰지 않는다(가짜 fetch 사용).
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

from pipeline.gosi import (
    FEED_URL,
    TITLE_RE,
    Notice,
    Post,
    classify,
    collect_gosi,
    notice_zone,
    parse_feed,
    parse_post,
)

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).resolve().parent.parent
TODAY = datetime.date(2026, 12, 4)
POST_3 = "https://news.seoul.go.kr/citybuild/archives/544265"
POST_4 = "https://news.seoul.go.kr/citybuild/archives/544477"


def _read(name: str) -> str:
    """고정 응답 파일 읽기."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def _zones() -> list[dict[str, Any]]:
    """실제 data/zones.json 의 구역 목록."""
    doc = json.loads((ROOT / "data" / "zones.json").read_text(encoding="utf-8"))
    return list(doc["zones"])


def _notice(issuer: str, number: str, title: str) -> Notice:
    """테스트용 고시 한 건."""
    return Notice(
        issuer=issuer,
        kind="고시",
        number=number,
        title=title,
        section="11월 3주 시보",
        post_url=POST_3,
    )


def test_gosi_title_regex_matches_sibo_titles() -> None:
    assert TITLE_RE.search("서울시 및 자치구 도시계획 관련 주요 열람공고 및 결정고시(11월 4주)")
    assert TITLE_RE.search("주택 공지") is None


def test_gosi_parse_feed_keeps_only_sibo_posts() -> None:
    posts = parse_feed(_read("citybuild_feed.xml"))
    assert posts, "시보 글이 하나도 없다"
    assert all(isinstance(p, Post) for p in posts)
    weeks = {p.week for p in posts}
    assert "11월 4주" in weeks
    assert "11월 3주" in weeks
    for post in posts:
        assert TITLE_RE.search(post.title)
        assert post.url.startswith("https://news.seoul.go.kr/citybuild/archives/")
        assert len(post.published) == 10
        assert post.published[4] == "-" and post.published[7] == "-"
    # 시보가 아닌 항목(공인중개사 교부 안내 등)은 빠진다
    assert all("공인중개사" not in p.title for p in posts)


def test_gosi_parse_post_3rd_week_finds_three_notices() -> None:
    notices = parse_post(_read("sibo_544265.html"), POST_3)
    by_key = {(n.issuer, n.number): n for n in notices}

    gilum = by_key[("성북구", "2026-164")]
    assert gilum.issuer == "성북구"
    assert gilum.kind == "고시"
    assert gilum.title == "길음5재정비촉진구역 주택재개발사업 사업시행계획인가 고시"
    assert gilum.post_url == POST_3

    bulgwang = by_key[("서울특별시", "2026-644")]
    assert bulgwang.issuer == "서울특별시"
    assert bulgwang.title.startswith("불광미성아파트 재건축사업 정비구역 지정")
    assert "[" not in bulgwang.title

    daelim = by_key[("서울특별시", "2026-648")]
    assert daelim.issuer == "서울특별시"
    assert daelim.title.startswith("대림역세권(대림동 805-20번지 일대)")
    assert daelim.title.endswith("정비계획 결정 및 지형도면 고시")
    assert "[" not in daelim.title


def test_gosi_parse_post_section_and_unique_keys() -> None:
    notices = parse_post(_read("sibo_544477.html"), POST_4)
    keys = [(n.issuer, n.kind, n.number) for n in notices]
    assert len(keys) == len(set(keys)), "같은 (발행처, 종류, 번호)는 한 번만 남아야 한다"
    assert notices, "고시가 하나도 없다"
    sections = {n.section for n in notices}
    assert "11월 4주 구보" in sections
    assert "11월 4주 시보" in sections


def test_gosi_classify_project_designated_and_notice() -> None:
    assert classify("길음5재정비촉진구역 주택재개발사업 사업시행계획인가 고시", "고시") == (
        "decision",
        "project",
        False,
    )
    assert classify(
        "불광미성아파트 재건축사업 정비구역 지정 및 정비계획 결정, 지구단위계획구역 지정 고시", "고시"
    ) == (
        "decision",
        "designated",
        False,
    )
    assert classify(
        "대림역세권 도시정비형 재개발사업 정비구역 지정 및 정비계획 결정 및 지형도면 고시", "고시"
    ) == (
        "decision",
        "designated",
        False,
    )
    assert classify("길음5재정비촉진구역 정비계획 열람 공고", "공고") == ("notice", None, False)


def test_gosi_classify_unrelated_for_excluded_types() -> None:
    category, stage, is_change = classify(
        "고척동 241-157번지 일원 가로주택정비사업 조합설립인가 및 지형도면 고시", "고시"
    )
    assert category == "unrelated"
    assert stage is None
    assert classify("개포우성5차 소규모재건축사업 조합설립인가 및 지형도면 고시", "고시")[0] == "unrelated"
    assert classify("주택건설사업 사업계획(변경) 승인 고시", "고시")[0] == "unrelated"


def test_gosi_classify_change_flag() -> None:
    assert classify("마포 성도서광 재개발사업 사업시행계획(변경)인가 고시", "고시") == (
        "decision",
        "project",
        True,
    )
    assert classify("은마아파트 재건축사업 정비계획 결정(경미한 변경) 및 지형도면 고시", "고시")[2] is True


def test_gosi_notice_zone_resolves_known_zones() -> None:
    zones = _zones()
    assert (
        notice_zone(
            _notice("성북구", "2026-164", "길음5재정비촉진구역 주택재개발사업 사업시행계획인가 고시"), zones
        )
        == "x1258"
    )
    assert (
        notice_zone(
            _notice(
                "서울특별시", "2026-644", "불광미성아파트 재건축사업 정비구역 지정 및 정비계획 결정 고시"
            ),
            zones,
        )
        == "b11000UQ120PS202407010944"
    )
    assert (
        notice_zone(
            _notice(
                "서울특별시",
                "2026-648",
                "대림역세권(대림동 805-20번지 일대) 장기전세주택 도시정비형 재개발사업 정비구역 지정 고시",
            ),
            zones,
        )
        is None
    )


def test_gosi_collect_writes_file_then_none_when_no_new_posts(tmp_path: Path) -> None:
    feed = _read("citybuild_feed.xml")
    pages = {POST_3: _read("sibo_544265.html"), POST_4: _read("sibo_544477.html")}
    calls: list[str] = []

    def fake_fetch(url: str) -> str:
        calls.append(url)
        if url == FEED_URL:
            return feed
        return pages[url]

    research = tmp_path / "research"
    path = collect_gosi(TODAY, research, _zones(), fake_fetch, days=10)
    assert path == research / "gosi-2026-12-04.json"
    assert path is not None and path.is_file()

    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["as_of"] == "2026-12-04"
    assert doc["source"] == FEED_URL
    assert doc["posts"], "글 목록이 비었다"
    assert doc["notices"], "관련 고시가 비었다"
    assert all(n["category"] != "unrelated" for n in doc["notices"])
    sample = next(n for n in doc["notices"] if n["number"] == "2026-164" and n["issuer"] == "성북구")
    assert sample["stage"] == "project"
    assert sample["zone_id"] == "x1258"

    # 두 번째 실행: 이미 적힌 글만 있으므로 새 글이 없다
    calls.clear()
    assert collect_gosi(TODAY, research, _zones(), fake_fetch, days=10) is None
    assert FEED_URL in calls
    assert POST_3 not in calls and POST_4 not in calls


def test_gosi_report_counts_for_both_sibo(capsys: Any) -> None:
    """두 시보의 관련 고시 수와 단계별 수를 출력한다(검증은 ≥1 정도만)."""
    total = 0
    for label, name, post in (
        ("11월 3주", "sibo_544265.html", POST_3),
        ("11월 4주", "sibo_544477.html", POST_4),
    ):
        notices = parse_post(_read(name), post)
        counts: dict[str, int] = {}
        for n in notices:
            category, stage, _ = classify(n.title, n.kind)
            if category == "unrelated":
                continue
            key = f"{category}/{stage}"
            counts[key] = counts.get(key, 0) + 1
            total += 1
        print(f"{label}: {counts}")
    assert total >= 1
