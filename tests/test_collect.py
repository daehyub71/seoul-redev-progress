"""pipeline.collect 테스트: 소식 프롬프트 · 저장 · 비밀값 가림 · 영상 검색어 · 영상 저장 · 주장 목록.

가짜 runner · 가짜 ego 로만 돌린다(네트워크 · codex · ego-browser 를 실제로 부르지 않는다).
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

import pytest

from pipeline import collect
from pipeline.collect import (
    CollectError,
    claims_markdown,
    collect_news,
    collect_youtube,
    news_prompt,
    redact,
    youtube_queries,
)
from pipeline.gosi import FEED_URL
from pipeline.items import parse_news_markdown
from pipeline.verify import Record

TODAY = datetime.date(2026, 12, 4)
HEADER_LINE = (
    "| 구역명 | 자치구 | 사업 유형 | 주장된 단계 변화 | 변화 날짜 | 세대수·층수 | 발행처 | 기사 날짜 | URL "
    '| 1차 출처(서울시·자치구 고시/보도자료) URL 또는 "못 찾음" |'
)
NEWS_TEXT = "\n".join(
    [
        HEADER_LINE,
        "|---|---|---|---|---|---|---|---|---|---|",
        "| 홍제4구역(홍제동 267-1) | 서대문구 | 재개발 | 조합설립인가 | 2026-12-04 | 877세대 "
        "| 헤럴드경제 | 2026-12-04 "
        "| [기사](https://biz.heraldcorp.com/article/10958813) | 못 찾음 |",
        "| 하월곡1구역 | 성북구 | 재개발 | 조합설립인가 | 2026-11-24 | 1,990세대 | 연합뉴스 | 2026-11-26 "
        "| [기사](https://www.yna.co.kr/view/AKR1) | [성북구 고시](https://www.sb.go.kr/x) |",
    ]
)


def _zone(zid: str, name: str, sgg: str | None, kind: str = "redev") -> dict[str, Any]:
    """구역 문서 최소형."""
    return {"id": zid, "name": name, "sgg": sgg, "kind": kind, "stage": "committee", "lot_text": None}


def _record(**overrides: Any) -> Record:
    """Record 한 건."""
    values: dict[str, Any] = {
        "id": "r1",
        "zone_id": "x2439",
        "claim": "조합설립인가",
        "stage": "association",
        "date": "2026-12-04",
        "households": 877,
        "floors": 28,
        "lead_urls": ("https://biz.heraldcorp.com/article/10958813",),
        "primary_url": "https://www.sdm.go.kr/x",
        "verdict": "confirmed",
        "note": "",
        "checked_on": "2026-12-04",
        "checker": "claude-main",
    }
    values.update(overrides)
    return Record(**values)


# ---- 소식 프롬프트 -----------------------------------------------------------


def test_collect_prompt_contains_header_and_rules() -> None:
    prompt = news_prompt(TODAY, days=7)
    assert HEADER_LINE in prompt
    assert "못 찾음" in prompt
    assert "go.kr" in prompt
    assert "2026-11-27" in prompt and "2026-12-04" in prompt
    assert "재게시" in prompt


def test_collect_prompt_window_follows_days() -> None:
    assert "2026-11-24" in news_prompt(TODAY, days=10)


# ---- 비밀값 가림 -----------------------------------------------------------


def test_collect_redact_masks_key_like_strings() -> None:
    sk = "sk-" + "a" * 30
    gh = "ghp_" + "B" * 30
    ai = "AIza" + "c" * 35
    text = f"키 {sk} 와 {gh} 그리고 {ai} 끝"
    out = redact(text)
    assert sk not in out and gh not in out and ai not in out
    assert out.count("[가림]") == 3


def test_collect_redact_keeps_short_or_plain_text() -> None:
    assert redact("sk-short 과 평범한 글") == "sk-short 과 평범한 글"


# ---- 소식 수집 ------------------------------------------------------------


def test_collect_news_runs_codex_read_only_and_saves(tmp_path: Path) -> None:
    calls: list[tuple[list[str], str]] = []

    def fake(cmd: list[str], stdin: str) -> str:
        calls.append((cmd, stdin))
        return NEWS_TEXT + f"\n키 sk-{'x' * 25}\n"

    path = collect_news(TODAY, tmp_path, fake)
    assert path == tmp_path / "news-2026-12-04.md"
    assert len(calls) == 1
    cmd, stdin = calls[0]
    assert cmd[:3] == ["codex", "exec", "--skip-git-repo-check"]
    assert cmd[cmd.index("-s") + 1] == "read-only"
    assert cmd[cmd.index("-c") + 1] == "tools.web_search=true"
    assert cmd[-1] == "-"
    cwd = Path(cmd[cmd.index("-C") + 1])
    assert not str(cwd).startswith(str(tmp_path))
    assert stdin == news_prompt(TODAY)
    saved = path.read_text(encoding="utf-8")
    assert saved.splitlines()[0] == "<!-- collected: codex web search, 2026-12-04 -->"
    assert "[가림]" in saved
    assert "sk-" + "x" * 25 not in saved
    assert len(parse_news_markdown(saved, path.name)) == 2


def test_collect_codex_runner_failure_is_collect_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class Done:
        returncode = 3
        stdout = ""
        stderr = "secret"

    monkeypatch.setattr(collect.subprocess, "run", lambda *a, **k: Done())
    with pytest.raises(CollectError, match="3"):
        collect.codex_runner(["codex", "exec"], "x")


def test_collect_run_ego_missing_binary_is_collect_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: Any, **kwargs: Any) -> None:
        raise FileNotFoundError("ego-browser")

    monkeypatch.setattr(collect.subprocess, "run", boom)
    with pytest.raises(CollectError):
        collect.run_ego("ego_search.mjs", {"query": "x", "max": 8}, 150)


# ---- 영상 검색어 ----------------------------------------------------------


def test_collect_queries_from_leads_and_confirmed_records() -> None:
    zones = [
        _zone("x2439", "홍제4", "서대문구"),
        _zone("x2078", "하월곡1", "성북구"),
        _zone("b2", "불광미성", "은평구", kind="sintong"),
    ]
    leads = parse_news_markdown(NEWS_TEXT, "news-2026-12-04.md")
    records = [_record(zone_id="b2", verdict="confirmed")]
    queries = youtube_queries(leads, zones, records)
    assert queries == [
        ("b2", "불광미성구역 신속통합기획"),
        ("x2078", "하월곡1구역 재개발"),
        ("x2439", "홍제4구역 재개발"),
    ]


def test_collect_queries_skip_pending_records_and_cap_40() -> None:
    zones = [_zone(f"x{i:04d}", f"가{i}", "중구") for i in range(45)]
    records = [_record(id=f"p{i}", zone_id=f"x{i:04d}", verdict="pending") for i in range(45)]
    assert youtube_queries([], zones, records) == []
    confirmed = [_record(id=f"c{i}", zone_id=f"x{i:04d}", verdict="confirmed") for i in range(45)]
    queries = youtube_queries([], zones, confirmed)
    assert len(queries) == 40
    assert queries[0] == ("x0000", "가0구역 재개발")


def test_collect_queries_unknown_kind_falls_back_to_kind_text() -> None:
    zones = [_zone("x9", "나", "중구", kind="other")]
    assert youtube_queries([], zones, [_record(zone_id="x9")]) == [("x9", "나구역 other")]


# ---- 영상 수집 ------------------------------------------------------------


def test_collect_youtube_saves_pilot_shape(tmp_path: Path) -> None:
    seen: list[tuple[str, dict[str, Any], int]] = []

    def fake_ego(script: str, job: dict[str, Any], limit: int) -> dict[str, Any]:
        seen.append((script, job, limit))
        return {
            "videos": [
                {
                    "id": "abc",
                    "title": "t",
                    "channel": "c",
                    "when": "1일 전",
                    "description": "d",
                    "published": "2026-12-01T09:00:00+09:00",
                }
            ]
        }

    queries = [("x2439", "홍제4구역 재개발"), ("x2078", "하월곡1구역 재개발")]
    path = collect_youtube(TODAY, queries, tmp_path, fake_ego)
    assert path == tmp_path / "youtube-2026-12-04.json"
    assert [s[0] for s in seen] == ["ego_search.mjs", "ego_search.mjs"]
    assert seen[0][1] == {"query": "홍제4구역 재개발", "max": 8}
    assert seen[0][2] == 150
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["as_of"] == "2026-12-04"
    assert set(doc["results"]) == {"홍제4구역 재개발", "하월곡1구역 재개발"}
    assert doc["results"]["홍제4구역 재개발"]["videos"][0]["id"] == "abc"


def test_collect_youtube_stops_at_block_and_keeps_earlier(tmp_path: Path) -> None:
    replies = [{"videos": [{"id": "a"}]}, {"blocked": "로그인 화면"}, {"videos": [{"id": "z"}]}]
    calls: list[str] = []

    def fake_ego(script: str, job: dict[str, Any], limit: int) -> dict[str, Any]:
        calls.append(job["query"])
        return replies[len(calls) - 1]

    queries = [("x1", "가구역 재개발"), ("x2", "나구역 재개발"), ("x3", "다구역 재개발")]
    path = collect_youtube(TODAY, queries, tmp_path, fake_ego)
    assert calls == ["가구역 재개발", "나구역 재개발"]
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert list(doc["results"]) == ["가구역 재개발"]


def test_collect_youtube_skips_error_results(tmp_path: Path) -> None:
    def fake_ego(script: str, job: dict[str, Any], limit: int) -> dict[str, Any]:
        return {"error": "제한 시간을 넘겼다"}

    path = collect_youtube(TODAY, [("x1", "가구역 재개발")], tmp_path, fake_ego)
    assert json.loads(path.read_text(encoding="utf-8"))["results"] == {}


# ---- 주장 목록 ------------------------------------------------------------


def test_collect_claims_lists_zone_and_existing_verdict() -> None:
    zones = [_zone("x2439", "홍제4", "서대문구")]
    leads = parse_news_markdown(NEWS_TEXT, "news-2026-12-04.md")
    text = claims_markdown(leads, zones, [_record()])
    lines = text.splitlines()
    hong = next(line for line in lines if "홍제4구역" in line)
    assert "x2439" in hong
    assert "confirmed" in hong
    assert "biz.heraldcorp.com" in hong
    assert "못 찾음" in hong
    hawol = next(line for line in lines if "하월곡1구역" in line)
    assert "구역 못 정함" in hawol
    assert "https://www.sb.go.kr/x" in hawol


# ---- main -----------------------------------------------------------------


def test_collect_main_skip_flags_writes_claims_only(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "research").mkdir()
    (tmp_path / "data" / "zones.json").write_text(
        json.dumps({"zones": [_zone("x2439", "홍제4", "서대문구")]}, ensure_ascii=False), encoding="utf-8"
    )
    (tmp_path / "research" / "news-2026-12-04.md").write_text(NEWS_TEXT + "\n", encoding="utf-8")

    def never(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("호출되면 안 된다")

    code = collect.main(
        ["--date", "2026-12-04", "--skip-news", "--skip-youtube", "--skip-gosi"],
        root=tmp_path,
        runner=never,
        ego=never,
        gosi_fetch=never,
    )
    assert code == 0
    claims = (tmp_path / "research" / "claims-2026-12-04.md").read_text(encoding="utf-8")
    assert "홍제4구역" in claims


GOSI_FIXTURES = Path(__file__).parent / "fixtures"


def test_collect_claims_gosi_section_lists_staged_unchanged_notices() -> None:
    notices: list[dict[str, Any]] = [
        {
            "issuer": "성북구",
            "kind": "고시",
            "number": "2026-164",
            "title": "길음5재정비촉진구역 주택재개발사업 사업시행계획인가 고시",
            "post_url": "https://news.seoul.go.kr/citybuild/archives/544265",
            "category": "decision",
            "stage": "project",
            "is_change": False,
            "zone_id": "x1258",
        },
        {
            "issuer": "서울특별시",
            "kind": "고시",
            "number": "2026-666",
            "title": "신금호2역세권 장기전세주택 도시정비형 재개발사업 정비계획 결정 고시",
            "post_url": "https://news.seoul.go.kr/citybuild/archives/544477",
            "category": "decision",
            "stage": "designated",
            "is_change": False,
            "zone_id": None,
        },
        {
            "issuer": "중구",
            "kind": "고시",
            "number": "2026-77",
            "title": "을지로3가구역 제13지구 도시정비형 재개발사업 사업시행계획(변경)인가 정정고시",
            "post_url": "https://news.seoul.go.kr/citybuild/archives/544477",
            "category": "decision",
            "stage": "project",
            "is_change": True,
            "zone_id": None,
        },
    ]
    text = claims_markdown([], [], [], notices)
    assert "고시 (서울시 시보)" in text
    lines = text.splitlines()
    row = next(line for line in lines if "2026-164" in line)
    assert "x1258" in row and "project" in row
    new_row = next(line for line in lines if "2026-666" in line)
    assert "구역 없음 — 새 구역 후보" in new_row
    assert not any("2026-77" in line for line in lines)


def test_collect_main_gosi_saves_file_and_claims(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "zones.json").write_text(
        json.dumps({"zones": [_zone("x1258", "길음5", "성북구")]}, ensure_ascii=False), encoding="utf-8"
    )
    pages = {
        "https://news.seoul.go.kr/citybuild/archives/544265": (GOSI_FIXTURES / "sibo_544265.html").read_text(
            encoding="utf-8"
        ),
        "https://news.seoul.go.kr/citybuild/archives/544477": (GOSI_FIXTURES / "sibo_544477.html").read_text(
            encoding="utf-8"
        ),
    }
    feed = (GOSI_FIXTURES / "citybuild_feed.xml").read_text(encoding="utf-8")
    fetched: list[str] = []

    def fake_gosi(url: str) -> str:
        fetched.append(url)
        return feed if url == FEED_URL else pages[url]

    def never(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("호출되면 안 된다")

    code = collect.main(
        ["--date", "2026-12-04", "--skip-news", "--skip-youtube"],
        root=tmp_path,
        runner=never,
        ego=never,
        gosi_fetch=fake_gosi,
    )
    assert code == 0
    assert FEED_URL in fetched
    assert (tmp_path / "research" / "gosi-2026-12-04.json").is_file()
    claims = (tmp_path / "research" / "claims-2026-12-04.md").read_text(encoding="utf-8")
    assert "고시 (서울시 시보)" in claims
    row = next(line for line in claims.splitlines() if "2026-164" in line)
    assert "x1258" in row


def test_collect_main_skip_gosi_does_not_fetch(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "research").mkdir()
    (tmp_path / "data" / "zones.json").write_text(json.dumps({"zones": []}), encoding="utf-8")

    def never(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("호출되면 안 된다")

    code = collect.main(
        ["--date", "2026-12-04", "--skip-news", "--skip-youtube", "--skip-gosi"],
        root=tmp_path,
        runner=never,
        ego=never,
        gosi_fetch=never,
    )
    assert code == 0
    assert not (tmp_path / "research" / "gosi-2026-12-04.json").exists()


def test_collect_completed_zone_ids_reads_report(tmp_path: Path) -> None:
    from pipeline.collect import completed_zone_ids

    report = tmp_path / "build_report.json"
    report.write_text(
        '{"verify": {"completed_confirmed": [{"zone_id": "x1016", "record_id": "r1"}]}}', encoding="utf-8"
    )
    assert completed_zone_ids(report) == frozenset({"x1016"})
    assert completed_zone_ids(tmp_path / "none.json") == frozenset()
