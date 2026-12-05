"""pipeline.build 테스트: 도형 조립(바깥·구멍) · 파일 쓰기 · --check 검사 항목.

실제 원본 자료가 필요한 통합 테스트는 tests/test_real_data.py 에 있다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pipeline.build import (
    NewZoneError,
    Outputs,
    check_outputs,
    find_zone_overlaps,
    load_new_zones,
    new_zone_doc,
    polygon_geometry,
    write_if_changed,
)
from pipeline.match import Point

SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0), (0.0, 0.0))
HOLE = ((1.0, 1.0), (1.0, 2.0), (2.0, 2.0), (2.0, 1.0), (1.0, 1.0))  # 시계 방향(SQUARE 와 반대)
FAR = ((10.0, 10.0), (12.0, 10.0), (12.0, 12.0), (10.0, 12.0), (10.0, 10.0))


def test_build_geometry_single_outer_is_polygon() -> None:
    geom = polygon_geometry((SQUARE,))
    assert geom["type"] == "MultiPolygon"
    assert len(geom["coordinates"]) == 1
    assert len(geom["coordinates"][0]) == 1


def test_build_geometry_hole_attaches_to_its_outer() -> None:
    geom = polygon_geometry((SQUARE, HOLE))  # HOLE 은 바깥(SQUARE)과 반대 방향이라 구멍
    assert len(geom["coordinates"]) == 1
    assert len(geom["coordinates"][0]) == 2


def test_build_geometry_two_outers_make_multipolygon() -> None:
    geom = polygon_geometry((SQUARE, FAR))
    assert geom["type"] == "MultiPolygon"
    assert len(geom["coordinates"]) == 2


def test_build_geometry_closed_coordinates_are_lists() -> None:
    geom = polygon_geometry((SQUARE,))
    ring = geom["coordinates"][0][0]
    assert ring[0] == [0.0, 0.0] and ring[-1] == [0.0, 0.0]


def test_build_write_if_changed_skips_same_content(tmp_path: Path) -> None:
    target = tmp_path / "x.json"
    assert write_if_changed(target, "abc\n") is True
    mtime = target.stat().st_mtime_ns
    assert write_if_changed(target, "abc\n") is False
    assert target.stat().st_mtime_ns == mtime
    assert write_if_changed(target, "def\n") is True
    assert target.read_text(encoding="utf-8") == "def\n"


def _outputs(zones: list[dict[str, Any]], features: list[str], excel_rows: int) -> Outputs:
    doc = {"zones": zones, "count": len(zones)}
    zones_text = json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=1) + "\n"
    geo_doc = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "properties": {"id": fid}, "geometry": None} for fid in features],
    }
    geo_text = json.dumps(geo_doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
    return Outputs(
        zones_doc=doc,
        zones_text=zones_text,
        geojson_doc=geo_doc,
        geojson_text=geo_text,
        report={},
        report_text="{}\n",
        excel_rows=excel_rows,
    )


def _zone(zid: str, lng: float | None, lat: float | None, stage: str = "designated") -> dict[str, Any]:
    center = None if lng is None or lat is None else {"lng": lng, "lat": lat}
    return {"id": zid, "stage": stage, "center": center, "source": "status"}


GOOD_CENTER = (126.95, 37.55)


def test_build_check_passes_on_consistent_outputs(tmp_path: Path) -> None:
    zones = [_zone("x1", *GOOD_CENTER)]
    out = _outputs(zones, ["x1"], excel_rows=1)
    (tmp_path / "zones.json").write_text(out.zones_text, encoding="utf-8")
    (tmp_path / "zones.geojson").write_text(out.geojson_text, encoding="utf-8")
    (tmp_path / "build_report.json").write_text(out.report_text, encoding="utf-8")
    assert check_outputs(out, tmp_path) == []


def test_build_check_reports_stale_report(tmp_path: Path) -> None:
    """보고서가 낡으면(내용 다름) ⑤로 잡는다."""
    out = _outputs([_zone("x1", *GOOD_CENTER)], ["x1"], excel_rows=1)
    (tmp_path / "zones.json").write_text(out.zones_text, encoding="utf-8")
    (tmp_path / "zones.geojson").write_text(out.geojson_text, encoding="utf-8")
    (tmp_path / "build_report.json").write_text('{"old": 1}\n', encoding="utf-8")
    assert any("build_report.json" in f for f in check_outputs(out, tmp_path))


def test_build_check_reports_row_mismatch_and_bad_center(tmp_path: Path) -> None:
    zones = [_zone("x1", 127.5, 37.55), _zone("x2", None, None)]
    out = _outputs(zones, [], excel_rows=3)
    failures = check_outputs(out, tmp_path)
    assert any("행 수" in f for f in failures)
    assert any("x1" in f and "범위" in f for f in failures)


def test_build_check_reports_unknown_stage_and_duplicate_id(tmp_path: Path) -> None:
    zones = [_zone("x1", *GOOD_CENTER, stage="bogus"), _zone("x1", *GOOD_CENTER)]
    out = _outputs(zones, [], excel_rows=2)
    failures = check_outputs(out, tmp_path)
    assert any("stage" in f for f in failures)
    assert any("중복" in f for f in failures)


def test_build_check_reports_geojson_id_missing(tmp_path: Path) -> None:
    out = _outputs([_zone("x1", *GOOD_CENTER)], ["x9"], excel_rows=1)
    (tmp_path / "zones.json").write_text(out.zones_text, encoding="utf-8")
    (tmp_path / "zones.geojson").write_text(out.geojson_text, encoding="utf-8")
    failures = check_outputs(out, tmp_path)
    assert any("x9" in f for f in failures)


def test_build_check_reports_non_reproducible_file(tmp_path: Path) -> None:
    out = _outputs([_zone("x1", *GOOD_CENTER)], ["x1"], excel_rows=1)
    (tmp_path / "zones.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "zones.geojson").write_text(out.geojson_text, encoding="utf-8")
    failures = check_outputs(out, tmp_path)
    assert any("재현" in f for f in failures)


NEW_ENTRY: dict[str, Any] = {
    "id": "n2026-447",
    "name": "오목교역 역세권 활성화사업",
    "sgg": "양천구",
    "kind": "redev",
    "biz_type": "도시정비형 재개발",
    "stage": "designated",
    "dates": {"designated": "2026-08-06"},
    "lot_text": "신정동86-45",
    "notice": "서울특별시 고시 제2026-447호",
    "source_url": "https://news.seoul.go.kr/citybuild/archives/541619",
    "note": "",
}


def _new_file(folder: Path, entries: list[dict[str, Any]], **top: Any) -> Path:
    """new_zones.json 을 쓴다(검사 테스트용)."""
    doc: dict[str, Any] = {"note": "", "checked_on": "2026-12-05", "checker": "claude-main", "zones": entries}
    doc.update(top)
    path = folder / "new_zones.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


def test_build_new_zones_missing_file_gives_empty(tmp_path: Path) -> None:
    assert load_new_zones(tmp_path / "none.json", set()) == []


def test_build_new_zones_loads_valid_entries(tmp_path: Path) -> None:
    moa = dict(NEW_ENTRY, id="n2026-601", kind="moatown", stage="notified", sgg="광진구")
    moa["dates"] = {"notified": "2026-10-29"}
    path = _new_file(tmp_path, [dict(NEW_ENTRY), moa])
    entries = load_new_zones(path, {"x1", "b2"})
    assert [e["id"] for e in entries] == ["n2026-447", "n2026-601"]


@pytest.mark.parametrize(
    "patch",
    [
        {"id": "x2311"},  # 형식 오류(n2026-NNN 아님)
        {"sgg": "강원구"},  # 모르는 자치구
        {"stage": "notified"},  # 재개발은 designated 만
        {"kind": "moatown", "stage": "designated"},  # 모아타운은 notified 만
        {"kind": "bogus"},
        {"dates": {"designated": "2026-13-40"}},  # 날짜가 실제 날짜가 아님
        {"dates": {"committee": "2026-08-06"}},  # 단계의 날짜가 없음
        {"source_url": "https://example.com/notice"},  # go.kr 이 아님
        {"lot_text": ""},
    ],
)
def test_build_new_zones_rejects_invalid_entry(tmp_path: Path, patch: dict[str, Any]) -> None:
    path = _new_file(tmp_path, [dict(NEW_ENTRY, **patch)])
    with pytest.raises(NewZoneError):
        load_new_zones(path, set())


def test_build_new_zones_rejects_duplicate_and_clash(tmp_path: Path) -> None:
    dup = _new_file(tmp_path, [dict(NEW_ENTRY), dict(NEW_ENTRY)])
    with pytest.raises(NewZoneError):
        load_new_zones(dup, set())
    clash = _new_file(tmp_path, [dict(NEW_ENTRY)])
    with pytest.raises(NewZoneError):
        load_new_zones(clash, {"n2026-447"})


def test_build_new_zones_rejects_bad_checked_on(tmp_path: Path) -> None:
    path = _new_file(tmp_path, [dict(NEW_ENTRY)], checked_on="2026-02-31")
    with pytest.raises(NewZoneError):
        load_new_zones(path, set())


class _FakeGeo:
    """호출 기록을 남기는 가짜 지오코더."""

    def __init__(self, point: Point | None) -> None:
        self.point = point
        self.calls: list[tuple[str, str]] = []

    def __call__(self, sgg: str, lot: Any) -> Point | None:
        self.calls.append((sgg, lot.dong if lot else ""))
        return self.point


def _entry(**patch: Any) -> dict[str, Any]:
    return dict(NEW_ENTRY, **patch)


def test_build_new_zone_doc_building_geo() -> None:
    geo = _FakeGeo(Point(126.8771, 37.5165, "building"))
    doc = new_zone_doc(_entry(), "2026-12-05", geo)
    assert [sgg for sgg, _ in geo.calls] == ["양천구"]
    assert doc["source"] == "new"
    assert doc["geo"] == "building"
    assert doc["center"] == {"lng": 126.8771, "lat": 37.5165}
    assert doc["households"] is None
    assert doc["new_zone"] == {
        "notice": "서울특별시 고시 제2026-447호",
        "source_url": "https://news.seoul.go.kr/citybuild/archives/541619",
        "checked_on": "2026-12-05",
    }


def test_build_new_zone_doc_dong_center_is_approx() -> None:
    doc = new_zone_doc(_entry(), "2026-12-05", _FakeGeo(Point(127.0, 37.5, "dong_center")))
    assert doc["geo"] == "approx"


def test_build_new_zone_doc_without_point_has_no_center() -> None:
    doc = new_zone_doc(_entry(), "2026-12-05", _FakeGeo(None))
    assert doc["center"] is None
    assert doc["geo"] == "none"


def test_build_new_zone_overlap_finds_containing_zone() -> None:
    inside = (2.0, 2.0)
    rings_map = [("x1", (SQUARE,)), ("x2", (FAR,))]
    assert find_zone_overlaps(inside, rings_map) == ["x1"]
    assert find_zone_overlaps((11.0, 11.0), rings_map) == ["x2"]
    assert find_zone_overlaps((50.0, 50.0), rings_map) == []


def test_build_check_counts_new_zones(tmp_path: Path) -> None:
    out = _outputs([_zone("x1", *GOOD_CENTER)], ["x1"], excel_rows=1)
    out.report["counts"] = {"new_zones": 1}
    (tmp_path / "zones.json").write_text(out.zones_text, encoding="utf-8")
    (tmp_path / "zones.geojson").write_text(out.geojson_text, encoding="utf-8")
    failures = check_outputs(out, tmp_path)
    assert any("새 구역" in f for f in failures)
