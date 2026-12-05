"""pipeline.items 테스트: 허용 도메인 · 소식 표 읽기 · 구역 맞춤 · 영상 맞춤 · 항목 빌드."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pipeline.items import (
    ALLOWED_HOST_SUFFIXES,
    NewsLead,
    build_items,
    host_allowed,
    parse_news_markdown,
    resolve_zone,
    video_zone,
    zone_core,
)
from pipeline.verify import Record

HEADER = (
    "| 구역명 | 자치구 | 사업 유형 | 주장된 단계 변화 | 변화 날짜 | 세대수·층수 | 발행처 | 기사 날짜 | URL "
    '| 1차 출처(서울시·자치구 고시/보도자료) URL 또는 "못 찾음" |'
)
SEP = "|---|---|---|---|---|---|---|---|---|---|"


def _row(*cells: str) -> str:
    """마크다운 표 한 줄."""
    return "| " + " | ".join(cells) + " |"


def _zone(
    zid: str, name: str, sgg: str | None, kind: str = "redev", lot: str | None = None
) -> dict[str, Any]:
    """구역 문서 최소형."""
    return {"id": zid, "name": name, "sgg": sgg, "kind": kind, "stage": "committee", "lot_text": lot}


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


# ---- 허용 도메인 -----------------------------------------------------------


def test_items_allowed_domain_suffix_match() -> None:
    assert host_allowed("https://www.sdm.go.kr/news/notice")
    assert host_allowed("https://biz.heraldcorp.com/article/10958813")
    assert host_allowed("http://www.yna.co.kr/view/AKR1")


def test_items_rejects_reseller_and_lookalike_hosts() -> None:
    assert not host_allowed("https://jaegebal.com/gnotices/x")
    assert not host_allowed("https://jaeview.com/zone/x")
    assert not host_allowed("https://www.dpnews.co.kr/news/x")
    assert not host_allowed("https://evil.com.go.kr.attacker.net/x")
    assert not host_allowed("https://notgo.kr/x")


def test_items_rejects_bad_scheme_port_and_missing_host() -> None:
    assert not host_allowed("ftp://www.sdm.go.kr/x")
    assert not host_allowed("https://www.sdm.go.kr:8443/x")
    assert not host_allowed("not a url")


def test_items_default_port_is_allowed() -> None:
    assert host_allowed("https://www.sdm.go.kr:443/x")


def test_items_dpnews_not_in_allowed_list() -> None:
    assert "dpnews.co.kr" not in ALLOWED_HOST_SUFFIXES
    assert "heraldcorp.com" in ALLOWED_HOST_SUFFIXES


# ---- 소식 표 읽기 ----------------------------------------------------------


def test_items_parse_reads_one_lead_row() -> None:
    text = "\n".join(
        [
            "## [1] 서대문구 홍제4구역",
            "",
            "본문 글.",
            "",
            HEADER,
            SEP,
            _row(
                "홍제4구역(홍제동 267-1)",
                "서대문구",
                "재개발",
                "**조합설립인가**",
                "2026-12-04",
                "877세대",
                "헤럴드경제",
                "2026-12-04",
                "[기사](https://biz.heraldcorp.com/article/10958813)",
                "[서울시 고시](https://www.sdm.go.kr/a) · [보도자료](https://www.seoul.go.kr/b)",
            ),
            "",
            "표 밖 글.",
        ]
    )
    leads = parse_news_markdown(text, "news-2026-12-04.md")
    assert len(leads) == 1
    lead = leads[0]
    assert isinstance(lead, NewsLead)
    assert lead.zone_name == "홍제4구역(홍제동 267-1)"
    assert lead.sgg == "서대문구"
    assert lead.claim_text == "조합설립인가"
    assert lead.date_text == "2026-12-04"
    assert lead.publisher == "헤럴드경제"
    assert lead.published_text == "2026-12-04"
    assert lead.urls == ("https://biz.heraldcorp.com/article/10958813",)
    assert lead.primary_urls == ("https://www.sdm.go.kr/a", "https://www.seoul.go.kr/b")
    assert lead.source_file == "news-2026-12-04.md"


def test_items_parse_not_found_primary_is_empty() -> None:
    text = "\n".join(
        [
            HEADER,
            SEP,
            _row(
                "가구역",
                "종로구",
                "재개발",
                "조합설립",
                "",
                "",
                "동아",
                "",
                "[기사](https://www.donga.com/a)",
                "못 찾음",
            ),
        ]
    )
    lead = parse_news_markdown(text, "news-x.md")[0]
    assert lead.primary_urls == ()


def test_items_parse_skips_wrong_column_count_rows() -> None:
    text = "\n".join(
        [
            HEADER,
            SEP,
            "| 짧은 | 행 |",
            _row(
                "나구역",
                "성북구",
                "재개발",
                "조합설립",
                "",
                "",
                "동아",
                "",
                "[기사](https://www.donga.com/b)",
                "못 찾음",
            ),
        ]
    )
    leads = parse_news_markdown(text, "news-x.md")
    assert [lead.zone_name for lead in leads] == ["나구역"]


def test_items_parse_ignores_tables_with_other_header() -> None:
    text = "\n".join(
        [
            "| 이름 | 값 |",
            "|---|---|",
            "| 가 | 나 |",
        ]
    )
    assert parse_news_markdown(text, "news-x.md") == []


def test_items_parse_dedupes_same_zone_claim_and_urls() -> None:
    row = _row(
        "다구역",
        "강남구",
        "재건축",
        "준공인가",
        "",
        "",
        "강남구",
        "",
        "[글](https://www.gangnam.go.kr/a)",
        "못 찾음",
    )
    text = "\n".join([HEADER, SEP, row, row])
    assert len(parse_news_markdown(text, "news-x.md")) == 1


def test_items_parse_reads_multiple_tables_in_one_file() -> None:
    row1 = _row(
        "라구역",
        "마포구",
        "재개발",
        "조합설립",
        "",
        "",
        "머니",
        "",
        "[글](https://www.mt.co.kr/a)",
        "못 찾음",
    )
    row2 = _row(
        "마구역", "마포구", "재개발", "착공", "", "", "머니", "", "[글](https://www.mt.co.kr/b)", "못 찾음"
    )
    text = "\n".join([HEADER, SEP, row1, "", HEADER, SEP, row2])
    assert [lead.zone_name for lead in parse_news_markdown(text, "news-x.md")] == ["라구역", "마구역"]


# ---- 구역 이름 핵심 ----------------------------------------------------------


def test_items_zone_core_examples() -> None:
    assert zone_core("홍제4구역(홍제동 267-1)") == "홍제4"
    assert zone_core("북아현4재정비촉진구역") == "북아현4"
    assert zone_core("불광미성아파트") == "불광미성"
    assert zone_core("홍제3(재촉)") == "홍제3"


# ---- 구역 맞춤 -------------------------------------------------------------


def test_items_resolve_unique_zone() -> None:
    zones = [_zone("x2439", "홍제4", "서대문구"), _zone("x2777", "북아현4", "서대문구")]
    assert resolve_zone("홍제4구역(홍제동 267-1)", "서대문구", zones) == "x2439"


def test_items_resolve_none_for_unknown_or_ambiguous_name() -> None:
    zones = [_zone("x1", "홍제3", "서대문구"), _zone("x2", "홍제3", "서대문구", lot="홍제동306-2")]
    assert resolve_zone("홍제동 9-81 일대", "서대문구", zones) is None
    assert resolve_zone("홍제3구역", "서대문구", zones) is None


def test_items_resolve_lot_in_name_breaks_tie() -> None:
    zones = [
        _zone("x1215", "홍제3", "서대문구", lot="홍제동104-41"),
        _zone("x2363", "홍제3", "서대문구", lot="홍제동306-2"),
    ]
    assert resolve_zone("홍제3구역(홍제동 104-41)", "서대문구", zones) == "x1215"


def test_items_resolve_sgg_must_match_unless_zone_sgg_null() -> None:
    zones = [_zone("x1", "길음5", "성북구")]
    assert resolve_zone("길음5구역", "강북구", zones) is None
    zones_b = [_zone("b1", "길음5", None, kind="sintong")]
    assert resolve_zone("길음5구역", "성북구", zones_b) == "b1"


# ---- 영상 맞춤 -------------------------------------------------------------


def test_items_video_title_match_by_core_sgg_or_dong() -> None:
    zones = [_zone("x2439", "홍제4", "서대문구", lot="홍제동267-1"), _zone("x2777", "북아현4", "서대문구")]
    assert video_zone("홍제4구역 조합설립 총정리 서대문구", "", zones) == "x2439"
    assert video_zone("홍제4구역 소식", "홍제동 정비사업 이야기", zones) == "x2439"


def test_items_video_core_followed_by_digit_does_not_match() -> None:
    zones = [_zone("x2439", "홍제4", "서대문구")]
    assert video_zone("홍제40 재개발 현황", "서대문구", zones) is None


def test_items_video_title_only_not_description_for_core() -> None:
    zones = [_zone("x2439", "홍제4", "서대문구", lot="홍제동267-1")]
    assert (
        video_zone("홍제동 신통기획 재개발｜2,520세대 30층인데 아직 시작 전?", "홍제4구역 설명", zones)
        is None
    )


def test_items_video_needs_sgg_or_dong_evidence() -> None:
    zones = [_zone("x2439", "홍제4", "서대문구", lot="홍제동267-1")]
    assert video_zone("홍제4구역 재개발", "강남 이야기", zones) is None


def test_items_video_ambiguous_is_none() -> None:
    zones = [_zone("x1", "홍제3", "서대문구"), _zone("x2", "홍제3", "서대문구", lot="홍제동1")]
    assert video_zone("홍제3구역 재개발", "서대문구 소식", zones) is None


# ---- 항목 빌드 -------------------------------------------------------------


def _write_news(folder: Path, rows: list[str]) -> None:
    (folder / "news-2026-12-04.md").write_text("\n".join([HEADER, SEP, *rows]) + "\n", encoding="utf-8")


def _write_youtube(folder: Path, videos: list[dict[str, Any]]) -> None:
    doc = {"as_of": "2026-12-04", "method": "t", "results": {"q": {"videos": videos}}}
    (folder / "youtube-2026-12-04.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def test_items_build_news_item_from_resolved_zone(tmp_path: Path) -> None:
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역(홍제동 267-1)",
                "서대문구",
                "재개발",
                "조합설립인가",
                "2026-12-04",
                "877세대",
                "헤럴드경제",
                "2026-12-04T10:00",
                "[기사](https://biz.heraldcorp.com/article/10958813)",
                "못 찾음",
            )
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구", lot="홍제동267-1")]
    doc, report = build_items(tmp_path, zones, [])
    assert doc["count"] == 1
    item = doc["items"][0]
    assert item["zone_id"] == "x2439"
    assert item["type"] == "news"
    assert item["title"] == "홍제4구역(홍제동 267-1) — 조합설립인가"
    assert item["publisher"] == "헤럴드경제"
    assert item["published"] == "2026-12-04"
    assert item["url"] == "https://biz.heraldcorp.com/article/10958813"
    assert item["claim"] == "조합설립인가"
    assert item["verdict"] == "pending"
    assert item["primary_url"] is None
    assert item["checked_on"] is None
    assert (
        item["id"]
        == __import__("hashlib").sha1(b"x2439 https://biz.heraldcorp.com/article/10958813").hexdigest()[:12]
    )
    assert report["news"]["leads"] == 1
    assert report["news"]["items"] == 1
    assert report["news"]["rejected"] == {"domain": 0, "zone": 0}


def test_items_build_rejects_domain_and_unknown_zone(tmp_path: Path) -> None:
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립",
                "",
                "",
                "재개발닷컴",
                "",
                "[글](https://jaegebal.com/g/1)",
                "못 찾음",
            ),
            _row(
                "없는구역",
                "중구",
                "재개발",
                "조합설립",
                "",
                "",
                "연합",
                "",
                "[글](https://www.yna.co.kr/v/1)",
                "못 찾음",
            ),
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구")]
    doc, report = build_items(tmp_path, zones, [])
    assert doc["count"] == 0
    assert report["news"]["rejected"] == {"domain": 1, "zone": 1}
    assert report["rejected_zone_samples"] == [{"type": "news", "name": "없는구역", "sgg": "중구"}]


def test_items_build_verdict_from_record_with_zone_and_url(tmp_path: Path) -> None:
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립인가",
                "",
                "",
                "헤럴드경제",
                "2026-12-04",
                "[기사](https://biz.heraldcorp.com/article/10958813)",
                "못 찾음",
            )
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구")]
    doc, _ = build_items(tmp_path, zones, [_record()])
    item = doc["items"][0]
    assert item["verdict"] == "confirmed"
    assert item["primary_url"] == "https://www.sdm.go.kr/x"
    assert item["checked_on"] == "2026-12-04"


def test_items_build_record_verdict_priority_confirmed_over_conflict(tmp_path: Path) -> None:
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립인가",
                "",
                "",
                "헤럴드경제",
                "2026-12-04",
                "[기사](https://biz.heraldcorp.com/article/10958813)",
                "못 찾음",
            )
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구")]
    records = [_record(id="c", verdict="conflict", checked_on="2026-12-05"), _record(id="ok")]
    doc, _ = build_items(tmp_path, zones, records)
    assert doc["items"][0]["verdict"] == "confirmed"


def test_items_build_record_zone_must_exist(tmp_path: Path) -> None:
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립인가",
                "",
                "",
                "헤럴드경제",
                "2026-12-04",
                "[기사](https://biz.heraldcorp.com/article/10958813)",
                "못 찾음",
            )
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구")]
    records = [_record(zone_id="x2439")]
    zones_wo = [_zone("x9999", "다른", "중구")]
    doc, report = build_items(tmp_path, zones_wo, records)
    assert doc["count"] == 0
    assert report["news"]["rejected"]["zone"] == 1
    assert zones  # 구역 목록은 그대로 둔다


def test_items_build_video_items_dedupe_and_zone(tmp_path: Path) -> None:
    videos = [
        {
            "id": "abc",
            "title": "홍제4구역 재개발 현황",
            "channel": "채널",
            "when": "3일 전",
            "description": "서대문구 이야기",
            "published": "2026-12-01T09:00:00+09:00",
        },
        {
            "id": "abc",
            "title": "홍제4구역 재개발 현황",
            "channel": "채널",
            "when": "3일 전",
            "description": "",
            "published": "2026-12-01T09:00:00+09:00",
        },
        {
            "id": "zzz",
            "title": "강남 재건축 이야기",
            "channel": "다른",
            "when": "1일 전",
            "description": "",
            "published": "2026-12-02T09:00:00+09:00",
        },
    ]
    _write_youtube(tmp_path, videos)
    zones = [_zone("x2439", "홍제4", "서대문구")]
    doc, report = build_items(tmp_path, zones, [])
    assert doc["count"] == 1
    item = doc["items"][0]
    assert item["type"] == "video"
    assert item["zone_id"] == "x2439"
    assert item["url"] == "https://www.youtube.com/watch?v=abc"
    assert item["publisher"] == "채널"
    assert item["published"] == "2026-12-01"
    assert item["claim"] is None
    assert report["videos"]["rejected"] == {"zone": 1}
    assert report["rejected_zone_samples"][0]["type"] == "video"


def test_items_build_sorted_by_zone_type_published_desc_null_last(tmp_path: Path) -> None:
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "A",
                "",
                "",
                "p",
                "2026-11-01",
                "[a](https://www.sdm.go.kr/1)",
                "못 찾음",
            ),
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "B",
                "",
                "",
                "p",
                "미확인",
                "[b](https://www.sdm.go.kr/2)",
                "못 찾음",
            ),
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "C",
                "",
                "",
                "p",
                "2026-12-01",
                "[c](https://www.sdm.go.kr/3)",
                "못 찾음",
            ),
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구")]
    doc, _ = build_items(tmp_path, zones, [])
    assert [i["claim"] for i in doc["items"]] == ["C", "A", "B"]


def test_items_build_empty_folder(tmp_path: Path) -> None:
    doc, report = build_items(tmp_path, [], [])
    assert doc == {"count": 0, "items": []}
    assert report["news"] == {"leads": 0, "items": 0, "rejected": {"domain": 0, "zone": 0}}
    assert report["videos"] == {"found": 0, "items": 0, "rejected": {"zone": 0}}
    assert report["rejected_zone_samples"] == []


def test_items_build_samples_capped_at_30(tmp_path: Path) -> None:
    rows = [
        _row(
            f"없는{i}구역",
            "중구",
            "재개발",
            "A",
            "",
            "",
            "p",
            "",
            f"[a](https://www.sdm.go.kr/{i})",
            "못 찾음",
        )
        for i in range(40)
    ]
    _write_news(tmp_path, rows)
    _, report = build_items(tmp_path, [], [])
    assert report["news"]["rejected"]["zone"] == 40
    assert len(report["rejected_zone_samples"]) == 30


HONGJE4_URL = "https://biz.heraldcorp.com/article/10958813"
HONGJE4_PRIMARY = "https://www.sdm.go.kr/news/notice/notice.do?mode=view"


def test_items_build_hongje4_same_url_takes_claim_with_confirmed_record(tmp_path: Path) -> None:
    """홍제4 회귀: 같은 기사 주소의 여러 주장 중 확인된 기록과 맞는 주장(조합설립인가)을 고른다."""
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립추진위원회 구성 승인·고시",
                "",
                "",
                "헤럴드경제",
                "2026-12-04",
                f"[기사]({HONGJE4_URL})",
                "못 찾음",
            ),
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립인가 보도 불일치",
                "",
                "",
                "헤럴드경제",
                "2026-12-04",
                f"[기사]({HONGJE4_URL})",
                "못 찾음",
            ),
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립인가",
                "2026-12-04",
                "877세대",
                "헤럴드경제",
                "2026-12-04",
                f"[기사]({HONGJE4_URL})",
                "못 찾음",
            ),
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구")]
    doc, _ = build_items(tmp_path, zones, [_record(primary_url=HONGJE4_PRIMARY)])
    assert doc["count"] == 1
    item = doc["items"][0]
    assert item["claim"] == "조합설립인가"
    assert item["verdict"] == "confirmed"
    assert item["primary_url"] == HONGJE4_PRIMARY
    assert item["checked_on"] == "2026-12-04"


def test_items_build_mismatch_line_is_not_confirmed_by_other_claim_record(tmp_path: Path) -> None:
    """「조합설립인가 보도 불일치」 줄은 확인된 「조합설립인가」 기록으로 확인되지 않는다."""
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립인가 보도 불일치",
                "",
                "",
                "헤럴드경제",
                "2026-12-04",
                f"[기사]({HONGJE4_URL})",
                "못 찾음",
            )
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구")]
    doc, _ = build_items(tmp_path, zones, [_record()])
    item = doc["items"][0]
    assert item["claim"] == "조합설립인가 보도 불일치"
    assert item["verdict"] == "pending"
    assert item["primary_url"] is None
    assert item["checked_on"] is None


def test_items_build_confirmed_never_attached_to_unsupported_claim(tmp_path: Path) -> None:
    """확인 기록의 단계와 다른 주장(추진위 구성)에는 확인 판정을 붙이지 않는다."""
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립추진위원회 구성 승인·고시",
                "",
                "",
                "헤럴드경제",
                "2026-12-04",
                f"[기사]({HONGJE4_URL})",
                "못 찾음",
            )
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구")]
    doc, _ = build_items(tmp_path, zones, [_record()])
    item = doc["items"][0]
    assert item["claim"] == "조합설립추진위원회 구성 승인·고시"
    assert item["verdict"] == "pending"
    assert item["primary_url"] is None


def test_items_claim_stage_reads_committee_before_association() -> None:
    """추진위 구성 문구는 조합설립 단계가 아니다(「조합설립추진위원회」 안의 「조합설립」 무시)."""
    from pipeline.items import _claim_stage

    assert _claim_stage("조합설립추진위원회 구성 승인·고시") == "committee"
    assert _claim_stage("조합설립인가") == "association"
    assert _claim_stage("관리처분계획 인가") == "disposal"
    assert _claim_stage("사업 이야기") is None


def test_items_build_committee_wording_variant_keeps_confirmed_record(tmp_path: Path) -> None:
    """같은 단계 · 같은 기사 주소면 문구가 조금 달라도(「·고시」) 확인 기록을 뒷받침으로 쓴다."""
    _write_news(
        tmp_path,
        [
            _row(
                "홍제4구역",
                "서대문구",
                "재개발",
                "조합설립추진위원회 구성 승인·고시",
                "",
                "",
                "헤럴드경제",
                "2026-12-04",
                f"[기사]({HONGJE4_URL})",
                "못 찾음",
            )
        ],
    )
    zones = [_zone("x2439", "홍제4", "서대문구")]
    committee = _record(
        id="cm",
        claim="조합설립 추진위원회 구성 승인",
        stage="committee",
        primary_url="https://www.sdm.go.kr/news/notice/notice.do?mode=view",
    )
    doc, _ = build_items(tmp_path, zones, [committee])
    item = doc["items"][0]
    assert item["verdict"] == "confirmed"
    assert item["primary_url"] == "https://www.sdm.go.kr/news/notice/notice.do?mode=view"
