"""pipeline.verify 테스트: 검증 기록 읽기 검사(AC4 · 수집자 금지) · 단계 갱신 · 준공 제외 · 보고서."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pipeline.verify import PRIMARY_HOST_SUFFIXES, Record, VerifyError, apply_updates, load_records

KNOWN = {"designated", "committee", "association", "design_review", "project", "disposal", "construction"}
KNOWN_ALL = KNOWN | {"planned", "selected", "completed"}


def _rec(**overrides: Any) -> dict[str, Any]:
    """검증 기록 JSON 객체 하나(기본값은 홍제4 조합설립인가 확인 건)."""
    base: dict[str, Any] = {
        "id": "2026-12-04-01",
        "zone_id": "x2439",
        "claim": "조합설립인가",
        "stage": "association",
        "date": "2026-12-04",
        "households": 877,
        "floors": 28,
        "lead_urls": ["https://biz.heraldcorp.com/article/10958813"],
        "primary_url": "https://www.sdm.go.kr/news/notice/notice.do?mode=view",
        "verdict": "confirmed",
        "note": "",
        "checked_on": "2026-12-04",
        "checker": "claude-main",
    }
    base.update(overrides)
    return base


def _write(folder: Path, name: str, records: list[dict[str, Any]]) -> None:
    """verify-*.json 파일을 쓴다."""
    doc = {"checked_on": "2026-12-04", "checker": "claude-main", "records": records}
    (folder / name).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _record(**overrides: Any) -> Record:
    """Record 객체 하나를 직접 만든다(apply_updates 테스트용)."""
    values: dict[str, Any] = {
        "id": "r1",
        "zone_id": "x2439",
        "claim": "조합설립인가",
        "stage": "association",
        "date": "2026-12-04",
        "households": None,
        "floors": None,
        "lead_urls": (),
        "primary_url": "https://www.sdm.go.kr/x",
        "verdict": "confirmed",
        "note": "",
        "checked_on": "2026-12-04",
        "checker": "claude-main",
    }
    values.update(overrides)
    return Record(**values)


def _zone(zid: str, stage: str, kind: str = "redev", source: str = "status") -> dict[str, Any]:
    """구역 문서 최소형."""
    return {
        "id": zid,
        "name": zid,
        "sgg": "서대문구",
        "kind": kind,
        "stage": stage,
        "source": source,
        "update": None,
    }


def test_verify_primary_host_is_go_kr() -> None:
    assert PRIMARY_HOST_SUFFIXES == ("go.kr",)


def test_verify_load_reads_files_in_name_order(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-05.json", [_rec(id="b-1", zone_id="x2439")])
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="a-1", zone_id="x2439")])
    records = load_records(tmp_path, {"x2439"}, KNOWN_ALL)
    assert [r.id for r in records] == ["a-1", "b-1"]
    assert isinstance(records[0], Record)
    assert records[0].lead_urls == ("https://biz.heraldcorp.com/article/10958813",)


def test_verify_load_empty_folder_gives_no_records(tmp_path: Path) -> None:
    assert load_records(tmp_path, {"x2439"}, KNOWN_ALL) == []


def test_verify_load_rejects_duplicate_id(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="dup"), _rec(id="dup")])
    with pytest.raises(VerifyError, match="dup"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_load_rejects_duplicate_id_across_files(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="dup")])
    _write(tmp_path, "verify-2026-12-05.json", [_rec(id="dup")])
    with pytest.raises(VerifyError, match="dup"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_load_rejects_unknown_zone(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="z-1", zone_id="x9999")])
    with pytest.raises(VerifyError, match="x9999"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_load_rejects_bad_verdict(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="v-1", verdict="maybe")])
    with pytest.raises(VerifyError, match="v-1"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_load_rejects_unknown_stage(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="s-1", stage="bogus")])
    with pytest.raises(VerifyError, match="s-1"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_load_allows_null_and_completed_stage(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "verify-2026-12-04.json",
        [_rec(id="n-1", stage=None, verdict="pending", primary_url=None), _rec(id="c-1", stage="completed")],
    )
    records = load_records(tmp_path, {"x2439"}, KNOWN_ALL)
    assert {r.id: r.stage for r in records} == {"n-1": None, "c-1": "completed"}


def test_verify_load_rejects_bad_date(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="d-1", date="2026/12/04")])
    with pytest.raises(VerifyError, match="d-1"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_load_rejects_bad_checked_on(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="k-1", checked_on="어제")])
    with pytest.raises(VerifyError, match="k-1"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_confirmed_needs_go_kr_primary(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="p-1", primary_url=None)])
    with pytest.raises(VerifyError, match="p-1"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_confirmed_rejects_non_go_kr_primary(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="p-2", primary_url="https://biz.heraldcorp.com/x")])
    with pytest.raises(VerifyError, match="p-2"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_pending_allows_missing_primary(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="p-3", verdict="pending", primary_url=None)])
    assert load_records(tmp_path, {"x2439"}, KNOWN_ALL)[0].primary_url is None


def test_verify_rejects_collector_as_checker(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="c-9", checker="codex")])
    with pytest.raises(VerifyError, match="c-9"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_rejects_non_http_lead_url(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="l-1", lead_urls=["ftp://example.go.kr/a"])])
    with pytest.raises(VerifyError, match="l-1"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_apply_later_stage_becomes_update() -> None:
    zones = [_zone("x2439", "committee")]
    report = apply_updates(zones, [_record(stage="association")], "2026-06-30")
    assert zones[0]["update"] == {
        "stage": "association",
        "date": "2026-12-04",
        "source_url": "https://www.sdm.go.kr/x",
        "checked_on": "2026-12-04",
        "record_id": "r1",
    }
    assert report["updates"] == [
        {
            "zone_id": "x2439",
            "name": "x2439",
            "from": "committee",
            "to": "association",
            "date": "2026-12-04",
            "record_id": "r1",
        }
    ]
    assert report["absorbed"] == []


def test_verify_apply_same_or_earlier_stage_is_absorbed() -> None:
    zones = [_zone("x2439", "association")]
    report = apply_updates(
        zones,
        [_record(id="a1", stage="association"), _record(id="a2", stage="committee")],
        "2026-06-30",
    )
    assert zones[0]["update"] is None
    assert report["updates"] == []
    assert report["absorbed"] == [
        {"zone_id": "x2439", "record_id": "a1", "stage": "association", "official_stage": "association"},
        {"zone_id": "x2439", "record_id": "a2", "stage": "committee", "official_stage": "association"},
    ]


def test_verify_apply_ignores_pending_and_conflict_records() -> None:
    zones = [_zone("x2439", "committee")]
    report = apply_updates(
        zones,
        [
            _record(id="p1", verdict="pending", stage="association"),
            _record(id="c1", verdict="conflict", stage="project"),
        ],
        "2026-06-30",
    )
    assert zones[0]["update"] is None
    assert report["updates"] == []
    assert report["absorbed"] == []


def test_verify_apply_completed_removes_zone() -> None:
    zones = [_zone("x2439", "construction"), _zone("x1001", "committee")]
    report = apply_updates(
        zones, [_record(id="done", stage="completed", date="2026-11-30", claim="준공인가")], "2026-06-30"
    )
    assert [z["id"] for z in zones] == ["x1001"]
    assert report["completed_confirmed"] == [
        {"zone_id": "x2439", "name": "x2439", "date": "2026-11-30", "record_id": "done"}
    ]


def test_verify_apply_pending_completed_does_not_remove() -> None:
    zones = [_zone("x2439", "construction")]
    apply_updates(zones, [_record(id="done", stage="completed", verdict="pending")], "2026-06-30")
    assert [z["id"] for z in zones] == ["x2439"]


def test_verify_apply_non_stage_uses_date_against_official() -> None:
    zones = [_zone("b1", "planned", kind="sintong", source="boundary")]
    report = apply_updates(
        zones,
        [
            _record(id="old", zone_id="b1", stage="selected", date="2026-06-30"),
            _record(id="new", zone_id="b1", stage="selected", date="2026-07-01"),
        ],
        "2026-06-30",
    )
    assert zones[0]["update"]["record_id"] == "new"
    assert zones[0]["update"]["stage"] == "selected"
    assert [a["record_id"] for a in report["absorbed"]] == ["old"]


def test_verify_apply_candidate_prefers_later_date() -> None:
    zones = [_zone("x2439", "designated")]
    apply_updates(
        zones,
        [
            _record(id="early", stage="project", date="2026-10-01"),
            _record(id="late", stage="association", date="2026-11-01"),
        ],
        "2026-06-30",
    )
    assert zones[0]["update"]["record_id"] == "late"


def test_verify_apply_same_date_prefers_later_stage() -> None:
    zones = [_zone("x2439", "designated")]
    apply_updates(
        zones,
        [_record(id="low", stage="association"), _record(id="high", stage="project")],
        "2026-06-30",
    )
    assert zones[0]["update"]["record_id"] == "high"


def test_verify_apply_report_counts_all_verdicts() -> None:
    zones = [_zone("x2439", "committee")]
    report = apply_updates(
        zones,
        [
            _record(id="a", verdict="confirmed"),
            _record(id="b", verdict="pending"),
            _record(id="c", verdict="pending"),
            _record(id="d", verdict="conflict"),
        ],
        "2026-06-30",
    )
    assert report["verdict_counts"] == {"confirmed": 1, "pending": 2, "conflict": 1}


def test_verify_apply_empty_records_gives_empty_report() -> None:
    zones = [_zone("x2439", "committee")]
    report = apply_updates(zones, [], "2026-06-30")
    assert report == {
        "updates": [],
        "absorbed": [],
        "completed_confirmed": [],
        "verdict_counts": {"confirmed": 0, "pending": 0, "conflict": 0},
    }
    assert zones[0]["update"] is None


def test_verify_load_allows_completed_record_for_removed_zone(tmp_path: Path) -> None:
    """준공으로 구역 목록에서 빠진 구역의 completed 기록은 오류가 아니다(D13)."""
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="done-1", zone_id="x1016", stage="completed")])
    records = load_records(tmp_path, {"x2439"}, KNOWN_ALL, frozenset({"x1016"}))
    assert [r.zone_id for r in records] == ["x1016"]
    assert records[0].stage == "completed"


def test_verify_load_still_rejects_unknown_zone_with_stage(tmp_path: Path) -> None:
    """완료가 아닌 기록의 알 수 없는 구역 id 는 여전히 거부한다."""
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="z-2", zone_id="x1016", stage="construction")])
    with pytest.raises(VerifyError, match="x1016"):
        load_records(tmp_path, {"x2439"}, KNOWN_ALL)


def test_verify_apply_removed_zone_completed_is_still_reported() -> None:
    """구역 목록에 없는(이미 뺀) 구역의 확인된 준공도 보고서 준공 목록에 남는다(① 검사용)."""
    zones = [_zone("x1001", "committee")]
    report = apply_updates(
        zones, [_record(id="done", zone_id="x1016", stage="completed", date="2026-10-26")], "2026-06-30"
    )
    assert [z["id"] for z in zones] == ["x1001"]
    assert report["completed_confirmed"] == [
        {"zone_id": "x1016", "name": None, "date": "2026-10-26", "record_id": "done"}
    ]
    assert report["updates"] == []


def test_verify_load_rejects_completed_record_with_unknown_zone_id(tmp_path: Path) -> None:
    """준공 기록도 zone_id 가 구역 목록(검사 시점 목록)에 없으면 거부한다(x1016 오타 회귀)."""
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="c-typo", zone_id="x1061", stage="completed")])
    with pytest.raises(VerifyError, match="c-typo"):
        load_records(tmp_path, {"x1016", "x2439"}, KNOWN_ALL)


def test_verify_load_accepts_completed_record_for_listed_zone(tmp_path: Path) -> None:
    _write(tmp_path, "verify-2026-12-04.json", [_rec(id="c-ok", zone_id="x1016", stage="completed")])
    records = load_records(tmp_path, {"x1016", "x2439"}, KNOWN_ALL)
    assert [r.zone_id for r in records] == ["x1016"]
