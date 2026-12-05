"""주간 수집 실행: 소식(Codex 웹 검색) → 영상(ego lite 유튜브 검색) → 팩트체크 주장 목록.

`python -m pipeline.collect [--date YYYY-MM-DD] [--skip-news] [--skip-youtube]`

- 수집한 것은 전부 단서다. 여기서 판정을 만들지 않는다(판정은 research/verify-*.json 에서 온다).
- Codex 는 읽기 전용 샌드박스 · 빈 임시 폴더에서 돌리고, 파일을 만들거나 고치지 않게 한다.
- 유튜브 검색은 ego lite 브라우저로만 한다(YouTube Data API · Gemini API 는 쓰지 않는다).
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from pipeline.boundary import PROPEL_STAGE
from pipeline.gosi import collect_gosi, http_get, load_gosi_notices
from pipeline.items import KIND_ALIAS, NewsLead, parse_news_markdown, resolve_zone, zone_core
from pipeline.verify import Record, load_records
from pipeline.zones import STAGES

KNOWN_STAGES: Final[frozenset[str]] = frozenset(STAGES) | frozenset(PROPEL_STAGE.values())

ROOT: Final[Path] = Path(__file__).resolve().parent.parent
EGO_SCRIPT: Final[str] = "ego_search.mjs"
SEARCH_MAX_RESULTS: Final[int] = 8
SEARCH_LIMIT_S: Final[int] = 150
CODEX_TIMEOUT_S: Final[int] = 900
MAX_YOUTUBE_QUERIES: Final[int] = 40
NEWS_DAYS: Final[int] = 7
YOUTUBE_METHOD: Final[str] = "ego lite, YouTube search, this month"
HEADER_LINE: Final[str] = (
    "| 구역명 | 자치구 | 사업 유형 | 주장된 단계 변화 | 변화 날짜 | 세대수·층수 | 발행처 | 기사 날짜 | URL "
    '| 1차 출처(서울시·자치구 고시/보도자료) URL 또는 "못 찾음" |'
)
_SECRET_RES: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9_]{20,}"),
    re.compile(r"AIza[A-Za-z0-9_\-]{20,}"),
)

# 명령과 표준 입력 → 표준 출력
Runner = Callable[[list[str], str], str]
# (스크립트 이름, 작업 객체, 제한 시간 초) → 결과 객체
EgoRunner = Callable[[str, Mapping[str, Any], int], dict[str, Any]]


class CollectError(RuntimeError):
    """외부 도구(codex · ego-browser)를 돌리지 못했을 때 던지는 오류."""


def redact(text: str) -> str:
    """키처럼 보이는 문자열을 「[가림]」으로 바꾼다.

    sk- 로 시작하는 20자 이상, ghp_ · AIza 로 시작하는 긴 문자열을 가린다.

    Args:
        text: 원문.

    Returns:
        가린 문자열.
    """
    out = text
    for pattern in _SECRET_RES:
        out = pattern.sub("[가림]", out)
    return out


def news_prompt(today: datetime.date, days: int = NEWS_DAYS) -> str:
    """Codex 에 줄 소식 수집 지시문.

    Args:
        today: 기준일.
        days: 찾을 기간(일). 기준일 포함 최근 days 일.

    Returns:
        지시문 본문.
    """
    start = today - datetime.timedelta(days=days)
    return "\n".join(
        [
            "서울의 재개발 · 재건축 · 신속통합기획 · 모아타운 구역 가운데, "
            "최근 단계가 바뀌었다는 보도를 찾아라.",
            f"기간: {start.isoformat()} ~ {today.isoformat()} (최근 {days}일).",
            f"기준일: {today.isoformat()}.",
            "찾는 것: 조합설립인가, 정비구역 지정, 건축심의, 사업시행인가, 관리처분, 착공, 준공 같은 "
            "단계 변화.",
            "같은 구역의 같은 변화는 한 행으로 모은다.",
            "",
            "출력 규칙:",
            "- 아래 머리글을 그대로 쓴 마크다운 표 하나로만 답한다. 표 밖에는 한 줄 요약만 쓴다.",
            HEADER_LINE,
            "|---|---|---|---|---|---|---|---|---|---|",
            "- URL 칸에는 보도 기사 주소를 [기사](주소) 형식으로 쓴다.",
            "- 1차 출처 칸에는 서울시 · 자치구 고시 · 보도자료(go.kr 도메인)의 주소를 "
            "[이름](주소) 형식으로 쓴다. "
            '찾지 못하면 "못 찾음"이라고 쓴다.',
            "- 재게시 사이트(전문지 · 재게시판 · 블로그 등)는 1차 출처가 아니다. 1차 출처 칸에 넣지 마라.",
            "- 확인되지 않은 것을 확인됐다고 쓰지 마라. 날짜나 세대수를 모르면 「미확인」이라고 쓴다.",
            "- 파일을 만들거나 고치지 마라. 답변 텍스트만 낸다.",
        ]
    )


def codex_runner(cmd: list[str], stdin: str) -> str:
    """codex 명령을 빈 임시 폴더에서 돌리고 표준 출력을 돌려준다.

    Args:
        cmd: 실행할 명령.
        stdin: 표준 입력으로 줄 본문.

    Returns:
        표준 출력 본문.

    Raises:
        CollectError: 실행하지 못했거나 종료 코드가 0 이 아닐 때.
    """
    with tempfile.TemporaryDirectory(prefix="redev-codex-cwd-") as cwd:
        try:
            done = subprocess.run(
                cmd,
                input=stdin,
                capture_output=True,
                text=True,
                timeout=CODEX_TIMEOUT_S,
                cwd=cwd,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise CollectError(f"codex 실행 실패: {type(exc).__name__}") from exc
    if done.returncode != 0:
        raise CollectError(f"codex 종료 코드 {done.returncode}")
    return done.stdout


def collect_news(today: datetime.date, research_dir: Path, runner: Runner) -> Path:
    """Codex 로 소식 표를 받아 research/news-YYYY-MM-DD.md 로 저장한다.

    Args:
        today: 기준일.
        research_dir: 연구 폴더.
        runner: 명령 실행 함수(테스트에서는 가짜).

    Returns:
        저장한 파일 경로.
    """
    prompt = news_prompt(today)
    with tempfile.TemporaryDirectory(prefix="redev-codex-") as empty:
        cmd = [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-C",
            empty,
            "-c",
            "tools.web_search=true",
            "-",
        ]
        output = runner(cmd, prompt)
    body = redact(output).rstrip() + "\n"
    text = f"<!-- collected: codex web search, {today.isoformat()} -->\n{body}"
    path = research_dir / f"news-{today.isoformat()}.md"
    research_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def youtube_queries(
    leads: Sequence[NewsLead], zones: Sequence[Mapping[str, Any]], records: Sequence[Record]
) -> list[tuple[str, str]]:
    """이번 주 소식 구역과 확인된 구역의 영상 검색어 목록.

    검색어는 「구역 핵심 + 구역구 + 사업 유형」(예: 「홍제4구역 재개발」). 구역 id 순, 최대 40개.

    Args:
        leads: 이번 주 소식 행.
        zones: 구역 문서 목록.
        records: 팩트체크 기록(confirmed 구역을 포함한다).

    Returns:
        (구역 id, 검색어) 목록.
    """
    by_id = {str(z["id"]): z for z in zones}
    zone_ids: set[str] = set()
    for lead in leads:
        zid = resolve_zone(lead.zone_name, lead.sgg, zones)
        if zid is not None:
            zone_ids.add(zid)
    zone_ids.update(r.zone_id for r in records if r.verdict == "confirmed" and r.zone_id in by_id)
    out: list[tuple[str, str]] = []
    for zid in sorted(zone_ids):
        zone = by_id[zid]
        core = zone_core(str(zone.get("name") or ""))
        if not core:
            continue
        kind = str(zone.get("kind") or "")
        label = KIND_ALIAS.get(kind, kind)
        out.append((zid, f"{core}구역 {label}".rstrip()))
    return out[:MAX_YOUTUBE_QUERIES]


def run_ego(script: str, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
    """ego lite 브라우저로 이 폴더의 스크립트 하나를 돌리고 결과 객체를 읽는다.

    Args:
        script: pipeline 폴더의 스크립트 파일 이름.
        job: 스크립트에 넘길 값(query · max 등).
        limit_s: 스크립트가 스스로 멈추는 시간(초).

    Returns:
        스크립트가 적은 결과 객체.

    Raises:
        CollectError: 브라우저를 돌리지 못했거나 결과가 없을 때.
    """
    source = (Path(__file__).parent / script).read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="redev-ego-") as tmp:
        job_path = Path(tmp) / "job.json"
        out_path = Path(tmp) / "out.json"
        full = {
            **job,
            "out": str(out_path),
            "limit_ms": limit_s * 1000,
            "space": f"redev youtube {time.time_ns()}",
        }
        job_path.write_text(json.dumps(full, ensure_ascii=False), encoding="utf-8")
        try:
            done = subprocess.run(
                ["ego-browser", "nodejs"],
                input=source.replace("__JOB__", json.dumps(str(job_path)), 1),
                capture_output=True,
                text=True,
                timeout=limit_s + 60,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise CollectError(f"ego-browser 실행 실패: {type(exc).__name__}") from exc
        try:
            result = json.loads(out_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CollectError(f"ego-browser 결과가 없다 (종료 코드 {done.returncode})") from exc
    if not isinstance(result, dict):
        raise CollectError("ego-browser 결과가 객체가 아니다")
    return result


def collect_youtube(
    today: datetime.date,
    queries: Sequence[tuple[str, str]],
    research_dir: Path,
    ego: EgoRunner,
) -> Path:
    """검색어마다 유튜브 검색을 해 research/youtube-YYYY-MM-DD.json 으로 저장한다.

    로그인 · 사람 확인 화면(blocked)이 나오면 거기서 멈추고, 그때까지 모은 것만 저장한다.
    오류 응답은 그 검색어만 건너뛴다.

    Args:
        today: 기준일.
        queries: (구역 id, 검색어) 목록.
        research_dir: 연구 폴더.
        ego: 스크립트 실행 함수(테스트에서는 가짜).

    Returns:
        저장한 파일 경로.
    """
    results: dict[str, dict[str, Any]] = {}
    for _zid, query in queries:
        got = ego(EGO_SCRIPT, {"query": query, "max": SEARCH_MAX_RESULTS}, SEARCH_LIMIT_S)
        if got.get("blocked"):
            break
        videos = got.get("videos")
        if not isinstance(videos, list):
            continue
        results[query] = {"videos": videos}
    doc = {"as_of": today.isoformat(), "method": YOUTUBE_METHOD, "results": results}
    path = research_dir / f"youtube-{today.isoformat()}.json"
    research_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


def claims_markdown(
    leads: Sequence[NewsLead],
    zones: Sequence[Mapping[str, Any]],
    records: Sequence[Record],
    gosi_notices: Sequence[Mapping[str, Any]] = (),
) -> str:
    """팩트체크할 주장 목록(마크다운 표) 본문. 시보 고시 절을 뒤에 붙인다.

    Args:
        leads: 소식 행.
        zones: 구역 문서 목록.
        records: 팩트체크 기록(이미 있는 판정 표시용).
        gosi_notices: 시보 고시 사전 목록(load_gosi_notices 결과). 단계가 있고 변경이 아닌 것만 싣는다.

    Returns:
        마크다운 본문.
    """
    lines = [
        "# 팩트체크 주장 목록",
        "",
        "| 구역 | 구역명 | 자치구 | 주장 | 날짜 | 발행처 | 링크 | 1차 출처 후보 | 이미 있는 판정 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for lead in leads:
        zid = resolve_zone(lead.zone_name, lead.sgg, zones)
        zone_cell = zid if zid is not None else "구역 못 정함"
        links = " ".join(lead.urls) if lead.urls else "없음"
        primary = " ".join(lead.primary_urls) if lead.primary_urls else "못 찾음"
        verdicts: list[str] = []
        for url in lead.urls:
            hit = [r for r in records if zid is not None and r.zone_id == zid and url in r.lead_urls]
            if hit:
                verdicts.append(f"{url}: {hit[0].verdict}")
        judged = "; ".join(verdicts) if verdicts else "없음"
        cells = [
            zone_cell,
            lead.zone_name,
            lead.sgg,
            lead.claim_text,
            lead.date_text,
            lead.publisher,
            links,
            primary,
            judged,
        ]
        lines.append("| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |")
    lines += [
        "",
        "## 고시 (서울시 시보)",
        "",
        "| 구역 | 발행처 · 번호 | 제목 | 단계 | 글 주소 |",
        "|---|---|---|---|---|",
    ]
    for notice in gosi_notices:
        if not notice.get("stage") or notice.get("is_change"):
            continue
        zone_id = notice.get("zone_id")
        cells = [
            str(zone_id) if zone_id else "구역 없음 — 새 구역 후보",
            f"{notice['issuer']} {notice['kind']} 제{notice['number']}호",
            str(notice["title"]),
            str(notice["stage"]),
            str(notice["post_url"]),
        ]
        lines.append("| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |")
    return "\n".join(lines) + "\n"


def completed_zone_ids(report_path: Path) -> frozenset[str]:
    """빌드 보고서에서 준공으로 목록에서 뺀 구역 id(D13)를 읽는다. 보고서가 없으면 빈 집합."""
    if not report_path.is_file():
        return frozenset()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    done = report.get("verify", {}).get("completed_confirmed", [])
    return frozenset(str(r["zone_id"]) for r in done if r.get("zone_id"))


def main(
    argv: Sequence[str] | None = None,
    *,
    root: Path = ROOT,
    runner: Runner = codex_runner,
    ego: EgoRunner = run_ego,
    gosi_fetch: Callable[[str], str] = http_get,
) -> int:
    """`python -m pipeline.collect` 진입점: 소식 → 시보 고시 → 영상 → 주장 목록.

    Args:
        argv: 명령행 인자.
        root: 프로젝트 루트(data/ · research/ 의 위치).
        runner: Codex 실행 함수.
        ego: ego lite 실행 함수.
        gosi_fetch: 시보 주소 → 본문 함수(테스트에서는 가짜).

    Returns:
        종료 코드.
    """
    parser = argparse.ArgumentParser(description="주간 소식 · 영상 수집과 팩트체크 주장 목록")
    parser.add_argument("--date", type=datetime.date.fromisoformat, default=datetime.date.today())
    parser.add_argument(
        "--skip-news", action="store_true", help="소식 수집을 건너뛴다(이미 있는 파일을 쓴다)"
    )
    parser.add_argument("--skip-youtube", action="store_true", help="영상 수집을 건너뛴다")
    parser.add_argument("--skip-gosi", action="store_true", help="시보 고시 수집을 건너뛴다")
    args = parser.parse_args(argv)
    today: datetime.date = args.date

    research = root / "research"
    zones_doc = json.loads((root / "data" / "zones.json").read_text(encoding="utf-8"))
    zones: list[dict[str, Any]] = list(zones_doc["zones"])

    news_path = research / f"news-{today.isoformat()}.md"
    if not args.skip_news:
        news_path = collect_news(today, research, runner)
        print(f"소식 저장: {news_path}")
    leads = (
        parse_news_markdown(news_path.read_text(encoding="utf-8"), news_path.name)
        if news_path.is_file()
        else []
    )

    if not args.skip_gosi:
        gosi_path = collect_gosi(today, research, zones, gosi_fetch)
        print(f"시보 저장: {gosi_path}" if gosi_path else "시보: 새 글 없음")
    gosi_notices = load_gosi_notices(research)

    records = load_records(
        research,
        {str(z["id"]) for z in zones},
        set(KNOWN_STAGES),
        completed_zone_ids(root / "data" / "build_report.json"),
    )

    if not args.skip_youtube:
        queries = youtube_queries(leads, zones, records)
        yt_path = collect_youtube(today, queries, research, ego)
        print(f"영상 저장: {yt_path} (검색어 {len(queries)}개)")

    claims_path = research / f"claims-{today.isoformat()}.md"
    claims_path.write_text(claims_markdown(leads, zones, records, gosi_notices), encoding="utf-8")
    print(f"주장 목록: {claims_path} (소식 행 {len(leads)}개)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
