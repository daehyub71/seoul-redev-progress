"""pipeline.gosi 테스트: 피드 · 시보 본문 파싱 · 분류 · 구역 맞춤 · 수집 파일.

고정 응답(tests/fixtures)으로만 돌린다. 네트워크는 쓰지 않는다(가짜 fetch 사용).
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

from pipeline import gosi
from pipeline.gosi import (
    API_SOURCES,
    FEED_URL,
    TITLE_RE,
    ApiError,
    ApiNotice,
    Notice,
    Post,
    classify,
    collect_gosi,
    fetch_api_notices,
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
    path = collect_gosi(TODAY, research, _zones(), fake_fetch, days=10, use_api=False)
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
    assert collect_gosi(TODAY, research, _zones(), fake_fetch, days=10, use_api=False) is None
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


# ---- 구 고시공고 API 보조 자료 ------------------------------------------------

API_KEY = "TESTKEY-0123456789"
API_SINCE = datetime.date(2026, 11, 14)
CITY = "tvvWcmBoardB0277New"
GWANAK = "GwanakGosiList"
NOWON = "NowonNewsGosiList"


def _api_text(name: str) -> str:
    """고정 API 응답 파일 읽기."""
    return _read(name)


def _api_page(service: str, rows: list[dict[str, str]], total: int, code: str = "INFO-000") -> str:
    """테스트용 API 응답 한 쪽을 JSON 문자열로 만든다."""
    body: dict[str, Any] = {
        service: {
            "list_total_count": total,
            "RESULT": {"CODE": code, "MESSAGE": "테스트"},
            "row": rows,
        }
    }
    return json.dumps(body, ensure_ascii=False)


def _service_of(url: str) -> str:
    """요청 주소에서 서비스 이름을 꺼낸다."""
    return url.split("/json/", 1)[1].split("/", 1)[0]


def test_gosi_api_sources_table_has_three_current_sources() -> None:
    services = {s.service for s in API_SOURCES}
    assert services == {CITY, GWANAK, NOWON}
    # 은평 · 송파 · 광진은 2021~2025년 사이 갱신이 멈춰 쓰지 않는다
    assert "EminwonPblanc" not in services and "SpNtfc" not in services
    assert not hasattr(gosi, "DISTRICT_APIS")
    by_service = {s.service: s for s in API_SOURCES}
    assert by_service[CITY].label == "서울시 고시공고"
    assert by_service[CITY].issuer == "서울특별시"
    assert by_service[GWANAK].issuer == "관악구"
    assert by_service[NOWON].issuer == "노원구"


def test_gosi_api_fetch_city_keeps_related_rows_in_window(tmp_path: Path) -> None:
    source = next(s for s in API_SOURCES if s.service == CITY)
    calls: list[str] = []

    def fake_get(url: str) -> str:
        calls.append(url)
        return _api_text("gosi_api_city.json")

    notices = fetch_api_notices(source, API_KEY, API_SINCE, fake_get, today=TODAY, cache_dir=tmp_path)
    assert len(notices) == 1, "도로 변경 · 가로주택 · 기간 밖 모아타운은 빠져야 한다"
    only = notices[0]
    assert isinstance(only, ApiNotice)
    assert only.title == "가좌2재정비촉진구역 재개발사업 정비계획 변경 결정 고시"
    assert only.category == "decision"
    assert only.date == datetime.date(2026, 12, 1)
    assert only.issuer == "서울특별시"
    assert only.number == f"{CITY}:3001"
    assert only.url == "", "BOARD_ID 로 만들 주소 규칙이 없으니 빈 값으로 둔다"
    assert only.source == "서울시 고시공고"


def test_gosi_api_fetch_gwanak_uses_body_for_relevance(tmp_path: Path) -> None:
    source = next(s for s in API_SOURCES if s.service == GWANAK)

    def fake_get(url: str) -> str:
        return _api_text("gosi_api_gwanak.json")

    notices = fetch_api_notices(source, API_KEY, API_SINCE, fake_get, today=TODAY, cache_dir=tmp_path)
    titles = [(n.title, n.category, n.stage, n.date) for n in notices]
    assert titles == [
        ("신림동 재개발사업 정비구역 지정 고시", "decision", "designated", datetime.date(2026, 11, 30)),
        ("봉천동 재건축 추진위원회 승인 공고", "notice", None, datetime.date(2026, 11, 26)),
    ]
    assert notices[0].issuer == "관악구"
    assert notices[0].url == "https://example.com/gwanak/5521"
    assert notices[0].number == f"{GWANAK}:5521"


def test_gosi_api_fetch_nowon_skips_unrelated_and_old(tmp_path: Path) -> None:
    source = next(s for s in API_SOURCES if s.service == NOWON)

    def fake_get(url: str) -> str:
        return _api_text("gosi_api_nowon.json")

    notices = fetch_api_notices(source, API_KEY, API_SINCE, fake_get, today=TODAY, cache_dir=tmp_path)
    assert [n.title for n in notices] == [
        "상계동 재건축 정비계획 입안 공고",
        "월계동 재개발사업 정비구역 지정 고시",
    ]
    assert notices[1].category == "decision"
    assert notices[1].stage == "designated"


def test_gosi_api_nodata_is_empty_not_error(tmp_path: Path) -> None:
    source = next(s for s in API_SOURCES if s.service == GWANAK)
    notices = fetch_api_notices(
        source,
        API_KEY,
        API_SINCE,
        lambda url: _api_text("gosi_api_nodata.json"),
        today=TODAY,
        cache_dir=tmp_path,
    )
    assert notices == []


def test_gosi_api_error_code_raises_and_masks_key(tmp_path: Path) -> None:
    source = next(s for s in API_SOURCES if s.service == NOWON)
    try:
        fetch_api_notices(
            source,
            API_KEY,
            API_SINCE,
            lambda url: _api_text("gosi_api_error.json"),
            today=TODAY,
            cache_dir=tmp_path,
        )
    except ApiError as exc:
        assert "ERROR-300" in str(exc)
    else:
        raise AssertionError("ERROR-300 응답은 ApiError 여야 한다")

    def broken(url: str) -> str:
        raise OSError(f"연결 실패: {url}")

    try:
        fetch_api_notices(source, API_KEY, API_SINCE, broken, today=TODAY, cache_dir=tmp_path)
    except ApiError as exc:
        assert API_KEY not in str(exc)
    else:
        raise AssertionError("네트워크 오류도 ApiError 로 감싸야 한다")


def test_gosi_api_request_url_shape(tmp_path: Path) -> None:
    source = next(s for s in API_SOURCES if s.service == GWANAK)
    calls: list[str] = []

    def fake_get(url: str) -> str:
        calls.append(url)
        return _api_text("gosi_api_nodata.json")

    fetch_api_notices(source, API_KEY, API_SINCE, fake_get, today=TODAY, cache_dir=tmp_path)
    assert calls == [f"http://openapi.seoul.go.kr:8088/{API_KEY}/json/{GWANAK}/1/1000/"]


def test_gosi_api_pages_stop_at_window_and_at_five(tmp_path: Path) -> None:
    source = next(s for s in API_SOURCES if s.service == GWANAK)
    recent = {
        "SEQ": "1",
        "TITLE": "신림동 재개발사업 정비구역 지정 고시",
        "CONTENT": "",
        "WRITEDAY": "20261201000000",
    }
    old = {
        "SEQ": "0",
        "TITLE": "신림동 재개발사업 정비구역 지정 고시",
        "CONTENT": "",
        "WRITEDAY": "20260901000000",
    }

    # 한 쪽 안에 기간 밖 글이 있으면 더 받지 않는다
    calls: list[str] = []

    def stops_early(url: str) -> str:
        calls.append(url)
        return _api_page(GWANAK, [recent, old], total=9999)

    fetch_api_notices(source, API_KEY, API_SINCE, stops_early, today=TODAY, cache_dir=tmp_path / "a")
    assert len(calls) == 1

    # 계속 최신 글만 있으면 최대 5쪽까지만 받는다
    calls.clear()

    def never_old(url: str) -> str:
        calls.append(url)
        return _api_page(GWANAK, [recent], total=99999)

    fetch_api_notices(source, API_KEY, API_SINCE, never_old, today=TODAY, cache_dir=tmp_path / "b")
    assert len(calls) == 5
    assert calls[1].endswith("/1001/2000/")


def test_gosi_api_cache_reuses_same_day_response(tmp_path: Path) -> None:
    source = next(s for s in API_SOURCES if s.service == GWANAK)
    calls: list[str] = []

    def fake_get(url: str) -> str:
        calls.append(url)
        return _api_text("gosi_api_gwanak.json")

    first = fetch_api_notices(source, API_KEY, API_SINCE, fake_get, today=TODAY, cache_dir=tmp_path)
    second = fetch_api_notices(source, API_KEY, API_SINCE, fake_get, today=TODAY, cache_dir=tmp_path)
    assert len(calls) == 1, "같은 날 다시 실행하면 API 를 부르지 않는다"
    assert [n.title for n in first] == [n.title for n in second]
    cached = tmp_path / "GwanakGosiList_20261204.json"
    assert cached.is_file()
    assert API_KEY not in cached.read_text(encoding="utf-8"), "캐시에 인증키를 남기지 않는다"


def test_gosi_collect_merges_api_and_records_errors(tmp_path: Path) -> None:
    feed = _read("citybuild_feed.xml")
    pages = {POST_3: _read("sibo_544265.html"), POST_4: _read("sibo_544477.html")}
    published = next(p.published for p in parse_feed(feed) if p.url == POST_3)
    gazette_title = next(
        n.title for n in parse_post(pages[POST_3], POST_3) if classify(n.title, n.kind)[0] == "decision"
    )
    duplicate_row = {
        "SEQ": "9001",
        "TITLE": gazette_title,
        "CONTENT": "",
        "WRITEDAY": published.replace("-", "") + "000000",
        "DEPT_NAME": "도시재생과",
        "EXPANDED_URL": "https://example.com/gwanak/9001",
    }
    gwanak_page = _api_page(GWANAK, [duplicate_row], total=1)
    api_calls: list[str] = []

    def fake_fetch(url: str) -> str:
        if url == FEED_URL:
            return feed
        return pages[url]

    def fake_api(url: str) -> str:
        api_calls.append(url)
        service = _service_of(url)
        if service == CITY:
            return _api_text("gosi_api_city.json")
        if service == GWANAK:
            return gwanak_page
        return _api_text("gosi_api_error.json")

    research = tmp_path / "research"
    path = collect_gosi(
        TODAY,
        research,
        _zones(),
        fake_fetch,
        days=10,
        api_key=API_KEY,
        api_get=fake_api,
        api_cache_dir=tmp_path / "cache",
    )
    assert path is not None
    text = path.read_text(encoding="utf-8")
    assert API_KEY not in text, "결과 파일에 인증키가 들어가면 안 된다"
    doc = json.loads(text)

    errors = doc["errors"]
    assert len(errors) == 1 and errors[0]["source"] == "노원구 고시"
    assert "ERROR-300" in errors[0]["error"]

    sources = {n["source"] for n in doc["notices"]}
    assert {"서울시 시보", "서울시 고시공고"} <= sources
    assert "관악구 고시" not in sources, "같은 제목 · 날짜의 시보 고시와 겹치면 API 쪽은 버린다"
    assert sum(1 for n in doc["notices"] if n["title"] == gazette_title) == 1
    api_notices = [n for n in doc["notices"] if n["source"] == "서울시 고시공고"]
    assert api_notices and all("zone_id" in n and "post_url" in n for n in api_notices)
    assert all(len(url) > 0 for url in api_calls)


def test_gosi_collect_api_key_missing_is_recorded_and_skipped(tmp_path: Path) -> None:
    feed = _read("citybuild_feed.xml")
    api_calls: list[str] = []

    def fake_fetch(url: str) -> str:
        if url == FEED_URL:
            return feed
        return _read("sibo_544265.html")

    def fake_api(url: str) -> str:
        api_calls.append(url)
        return _api_text("gosi_api_city.json")

    path = collect_gosi(
        TODAY,
        tmp_path / "research",
        _zones(),
        fake_fetch,
        days=10,
        api_key="",
        api_get=fake_api,
        api_cache_dir=tmp_path / "cache",
    )
    assert path is not None
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert api_calls == []
    assert doc["errors"] and doc["errors"][0]["source"] == "인증키"
    assert all(n["source"] == "서울시 시보" for n in doc["notices"])


def test_gosi_api_classify_uses_title_only() -> None:
    """API 글은 제목으로만 분류한다. 본문에만 정비 말이 있으면 관련 없음(잡음 방지)."""
    assert gosi._api_classify("매장유산 소유권 확인 공고", "공고") == ("unrelated", None, False)
    assert gosi._api_classify("주택건설사업자 행정처분 통지 공시송달 공고", "공고") == (
        "unrelated",
        None,
        False,
    )
    category, _stage, _change = gosi._api_classify("신림동 재개발사업 정비구역 지정 고시", "고시")
    assert category == "decision"


def test_gosi_load_keeps_same_number_different_titles(tmp_path: Path) -> None:
    """서울시가 제2026-653호를 두 고시에 쓴 경우: 제목이 다르면 둘 다 남긴다(회귀)."""
    research = tmp_path / "research"
    research.mkdir()
    notices = [
        {"issuer": "서울특별시", "kind": "고시", "number": "제2026-653호", "title": "반도아파트 지정 고시"},
        {
            "issuer": "서울특별시",
            "kind": "고시",
            "number": "제2026-653호",
            "title": "을지로2가구역 지정 고시",
        },
    ]
    doc = {"notices": notices, "posts": []}
    (research / "gosi-2026-12-04.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    titles = sorted(n["title"] for n in gosi.load_gosi_notices(research))
    assert titles == ["반도아파트 지정 고시", "을지로2가구역 지정 고시"]


def test_gosi_load_same_number_same_title_is_one_notice(tmp_path: Path) -> None:
    research = tmp_path / "research"
    research.mkdir()
    entry = {"issuer": "서울특별시", "kind": "고시", "number": "제2026-653호", "title": "반도아파트 고시"}
    (research / "gosi-2026-12-04.json").write_text(
        json.dumps({"notices": [entry]}, ensure_ascii=False), encoding="utf-8"
    )
    (research / "gosi-2026-12-05.json").write_text(
        json.dumps({"notices": [dict(entry, title="반도아파트 고시 ")]}, ensure_ascii=False), encoding="utf-8"
    )
    assert len(gosi.load_gosi_notices(research)) == 1


def test_gosi_gazette_thursday_matches_known_pairs() -> None:
    """시보 제목의 (N월 M주) 를 그 달의 M번째 목요일로 바꾼다(글 날짜와 무관)."""
    pairs = {
        ("7월 1주", "2026-07-03"): "2026-07-02",
        ("10월 3주", "2026-10-19"): "2026-10-15",
        ("10월 4주", "2026-10-26"): "2026-10-22",
        ("10월 5주", "2026-11-02"): "2026-10-29",
        ("11월 3주", "2026-11-24"): "2026-11-19",
        ("11월 4주", "2026-12-01"): "2026-11-26",
    }
    for (week, published), expected in pairs.items():
        assert gosi.gazette_thursday(week, published) == expected


def test_gosi_gazette_thursday_none_without_week() -> None:
    assert gosi.gazette_thursday("", "2026-12-01") is None


def test_gosi_collect_gazette_notice_has_posted_and_gazette_date(tmp_path: Path) -> None:
    feed = _read("citybuild_feed.xml")
    pages = {POST_3: _read("sibo_544265.html"), POST_4: _read("sibo_544477.html")}

    def fake_fetch(url: str) -> str:
        return feed if url == FEED_URL else pages[url]

    research = tmp_path / "research"
    path = collect_gosi(TODAY, research, _zones(), fake_fetch, days=10, use_api=False)
    assert path is not None
    doc = json.loads(path.read_text(encoding="utf-8"))
    gazette = [n for n in doc["notices"] if n["source"] == gosi.GAZETTE_LABEL]
    assert gazette
    for notice in gazette:
        assert notice["posted"] != notice["gazette_date"]
        assert notice["date"] == notice["gazette_date"]
        assert datetime.date.fromisoformat(notice["gazette_date"]).weekday() == 3
