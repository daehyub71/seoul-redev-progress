"""pipeline.build 테스트: 도형 조립(바깥·구멍) · 파일 쓰기 · --check 검사 항목.

실제 원본 자료가 필요한 통합 테스트는 tests/test_real_data.py 에 있다.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from pipeline.boundary import Polygon
from pipeline.build import (
    NewZoneError,
    Outputs,
    apply_drawn,
    apply_live,
    build_small_files,
    check_outputs,
    find_zone_overlaps,
    load_drawn,
    load_new_zones,
    new_zone_doc,
    polygon_geometry,
    small_zone_doc,
    write_if_changed,
)
from pipeline.match import Point
from pipeline.zones import dump_json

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


def test_build_new_zones_accepts_sintong_candidate(tmp_path: Path) -> None:
    # SPEC v0.6 F24 넓힘: 신통 후보지는 고시 번호가 없어 id 가 n연도-s회차-연번
    cand = dict(NEW_ENTRY, id="n2025-s5-03", kind="sintong", stage="selected", sgg="마포구")
    cand["dates"] = {"selected": "2025-11-03"}
    entries = load_new_zones(_new_file(tmp_path, [cand]), set())
    assert [e["id"] for e in entries] == ["n2025-s5-03"]


@pytest.mark.parametrize(
    "patch",
    [
        {"id": "x2311"},  # 형식 오류(n2026-NNN 아님)
        {"kind": "sintong", "stage": "designated"},  # 신통은 selected 만
        {"id": "n2025-s5", "kind": "sintong", "stage": "selected", "dates": {"selected": "2025-11-03"}},
        {"sgg": "강원구"},  # 모르는 자치구
        {"stage": "notified"},  # 재개발은 designated 만
        {"kind": "moatown", "stage": "designated"},  # 모아타운은 notified 만
        {"kind": "bogus"},
        {"basis": "rumor"},  # 근거는 release · list 만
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
        "basis": "release",
    }


def test_build_new_zones_list_basis_allows_missing_date(tmp_path: Path) -> None:
    # 정보몽땅 목록에만 있고 선정일을 모르는 신통 후보지 — basis "list" 이면 날짜 없이 싣는다(확인 필요 표시)
    cand = dict(NEW_ENTRY, id="n2026-l-01", kind="sintong", stage="selected", sgg="성동구")
    cand.update(basis="list", dates={})
    entries = load_new_zones(_new_file(tmp_path, [cand]), set())
    assert entries[0]["basis"] == "list"


def test_build_new_zones_release_basis_still_needs_date(tmp_path: Path) -> None:
    cand = dict(NEW_ENTRY, id="n2026-s1-01", kind="sintong", stage="selected", dates={})
    with pytest.raises(NewZoneError):
        load_new_zones(_new_file(tmp_path, [cand]), set())


def test_build_new_zone_doc_carries_basis() -> None:
    doc = new_zone_doc(_entry(basis="list"), "2026-12-05", None)
    assert doc["new_zone"]["basis"] == "list"
    assert new_zone_doc(_entry(), "2026-12-05", None)["new_zone"]["basis"] == "release"


def test_build_new_zone_doc_point_lot_geocodes_but_lot_text_stays() -> None:
    # 대표 지번에 건물 좌표가 없으면 이웃 필지(point_lot)로 찍고, 화면 지번은 대표 지번 그대로
    seen: list[int] = []

    def geo(sgg: str, lot: Any) -> Point:
        seen.append(lot.bu)
        return Point(126.9064, 37.5507, "building")

    doc = new_zone_doc(_entry(lot_text="합정동444-12", point_lot="합정동444-11"), "2026-12-05", geo)
    assert seen == [11]
    assert doc["lot_text"] == "합정동444-12"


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


# ---------------------------------------------------------------- 소규모 정비 파일(small_zones.*)


def _small_outputs(base: Outputs, small_zones: list[dict[str, Any]], features: list[str]) -> Outputs:
    """기존 빌드 결과에 소규모 정비 파일 내용을 더한다."""
    doc = {"boundary_version": "v1", "count": len(small_zones), "zones": small_zones}
    geo_doc = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "properties": {"id": fid}, "geometry": None} for fid in features],
    }
    return replace(
        base,
        small_zones_doc=doc,
        small_zones_text=dump_json(doc),
        small_geojson_doc=geo_doc,
        small_geojson_text=json.dumps(geo_doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        + "\n",
    )


def _small_zone(sid: str, small_type: str = "garo") -> dict[str, Any]:
    return {
        "id": sid,
        "pid": sid[1:],
        "name": "테스트",
        "sgg": "강남구",
        "kind": "small",
        "small_type": small_type,
        "stage": "association",
        "center": {"lng": GOOD_CENTER[0], "lat": GOOD_CENTER[1]},
        "geo": "boundary",
        "created": "2023-01-15",
    }


def _write_all(tmp_path: Path, out: Outputs) -> None:
    (tmp_path / "zones.json").write_text(out.zones_text, encoding="utf-8")
    (tmp_path / "zones.geojson").write_text(out.geojson_text, encoding="utf-8")
    (tmp_path / "build_report.json").write_text(out.report_text, encoding="utf-8")
    (tmp_path / "small_zones.json").write_text(out.small_zones_text, encoding="utf-8")
    (tmp_path / "small_zones.geojson").write_text(out.small_geojson_text, encoding="utf-8")


def test_build_small_check_passes_when_consistent(tmp_path: Path) -> None:
    base = _outputs([_zone("x1", *GOOD_CENTER)], ["x1"], excel_rows=1)
    out = _small_outputs(base, [_small_zone("s11")], ["s11"])
    _write_all(tmp_path, out)
    assert check_outputs(out, tmp_path) == []


def test_build_small_check_reports_geojson_id_missing_from_small_json(tmp_path: Path) -> None:
    base = _outputs([_zone("x1", *GOOD_CENTER)], ["x1"], excel_rows=1)
    out = _small_outputs(base, [_small_zone("s11")], ["s11", "s99"])
    _write_all(tmp_path, out)
    assert any("s99" in f and "small_zones.json" in f for f in check_outputs(out, tmp_path))


def test_build_small_check_reports_bad_prefix_collision_and_duplicate(tmp_path: Path) -> None:
    base = _outputs([_zone("s5", *GOOD_CENTER)], ["s5"], excel_rows=1)
    out = _small_outputs(
        base, [_small_zone("x1"), _small_zone("s5"), _small_zone("s7"), _small_zone("s7")], []
    )
    _write_all(tmp_path, out)
    failures = check_outputs(out, tmp_path)
    assert any("x1" in f and "s 로 시작" in f for f in failures)
    assert any("s5" in f and "겹친다" in f for f in failures)
    assert any("s7" in f and "중복" in f for f in failures)


def test_build_small_check_reports_small_non_reproducible(tmp_path: Path) -> None:
    base = _outputs([_zone("x1", *GOOD_CENTER)], ["x1"], excel_rows=1)
    out = _small_outputs(base, [_small_zone("s11")], ["s11"])
    _write_all(tmp_path, out)
    (tmp_path / "small_zones.json").write_text("{}\n", encoding="utf-8")
    assert any("small_zones.json 재현" in f for f in check_outputs(out, tmp_path))


def test_build_check_trades_index_accepts_small_zone_id(tmp_path: Path) -> None:
    """⑫: 실거래 색인의 id 는 zones.json 이나 small_zones.json 에 있으면 된다."""
    base = _outputs([_zone("x1", *GOOD_CENTER)], ["x1"], excel_rows=1)
    out = _small_outputs(base, [_small_zone("s11")], ["s11"])
    _write_all(tmp_path, out)
    (tmp_path / "trades_index.json").write_text(
        json.dumps({"zones": {"x1": {}, "s11": {}}}), encoding="utf-8"
    )
    assert check_outputs(out, tmp_path) == []
    (tmp_path / "trades_index.json").write_text(json.dumps({"zones": {"s77": {}}}), encoding="utf-8")
    assert any("s77" in f and "⑫" in f for f in check_outputs(out, tmp_path))


def test_build_small_zone_doc_fields_and_center() -> None:
    poly = Polygon(
        pid="123",
        name="망원동 459 일대",
        sgg_code="11440",
        kind="small",
        sclas="BZ202",
        propel="PP0501",
        stage="association",
        created="2023-02-01",
        area_m2=2500.0,
        rings=(((126.9, 37.55), (126.91, 37.55), (126.91, 37.56), (126.9, 37.55)),),
        small_type="garo",
    )
    doc = small_zone_doc(poly)
    assert doc["id"] == "s123"
    assert doc["kind"] == "small"
    assert doc["small_type"] == "garo"
    assert doc["stage"] == "association"
    assert doc["sgg"] == "마포구"
    assert doc["geo"] == "boundary"
    assert doc["center"] is not None and set(doc["center"]) == {"lng", "lat"}


def test_build_small_files_sorted_and_geojson_ids_match() -> None:
    def poly(pid: str) -> Polygon:
        ring = ((126.9, 37.55), (126.91, 37.55), (126.91, 37.56), (126.9, 37.55))
        return Polygon(pid, "x", "11440", "small", "BZ202", "PP0501", "association", "", 1.0, (ring,), "garo")

    zones_doc, zones_text, geo_doc, geo_text = build_small_files([poly("9"), poly("10")], "v1")
    assert [z["id"] for z in zones_doc["zones"]] == ["s10", "s9"]
    assert zones_doc["count"] == 2
    assert zones_doc["boundary_version"] == "v1"
    assert [f["properties"]["id"] for f in geo_doc["features"]] == ["s10", "s9"]
    assert zones_text.endswith("\n") and geo_text.endswith("\n")


# ---------------------------------------------------------------- 그린 경계(drawn_boundaries.json)

DRAWN_SQUARE = [[126.90, 37.55], [126.91, 37.55], [126.91, 37.56], [126.90, 37.56], [126.90, 37.55]]


def _drawn_file(folder: Path, entries: list[dict[str, Any]]) -> Path:
    """drawn_boundaries.json 을 쓴다(검사 테스트용)."""
    path = folder / "drawn_boundaries.json"
    path.write_text(json.dumps({"boundaries": entries}, ensure_ascii=False), encoding="utf-8")
    return path


def _drawn(**patch: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "n2026-447",
        "ring": DRAWN_SQUARE,
        "area_official_m2": None,
        "source_url": "https://news.seoul.go.kr/citybuild/archives/541619",
        "source_note": "위치도",
        "method": "손으로 따라 그림",
        "drawn_on": "2026-12-05",
    }
    base.update(patch)
    return base


def test_build_drawn_missing_file_gives_empty(tmp_path: Path) -> None:
    assert load_drawn(tmp_path / "none.json", {"n2026-447"}) == []


def test_build_drawn_valid_entry_gets_area(tmp_path: Path) -> None:
    # 0.01° × 0.01° 는 서울 위도에서 약 0.88km × 1.11km
    entries = load_drawn(_drawn_file(tmp_path, [_drawn()]), {"n2026-447"})
    assert len(entries) == 1
    assert 900_000 < entries[0]["area_m2"] < 1_050_000


def test_build_drawn_apply_adds_feature_geo_and_meta(tmp_path: Path) -> None:
    path = _drawn_file(tmp_path, [_drawn()])
    entries = load_drawn(path, {"n2026-447"})
    docs: list[dict[str, Any]] = [
        {"id": "n2026-447", "source": "new", "geo": "approx", "center": {"lng": 126.902, "lat": 37.552}}
    ]
    features = apply_drawn(docs, entries)
    assert docs[0]["geo"] == "drawn"
    # 중심이 경계 안이면 그대로 둔다
    assert docs[0]["center"] == {"lng": 126.902, "lat": 37.552}
    assert docs[0]["drawn"]["method"] == "손으로 따라 그림"
    assert docs[0]["drawn"]["drawn_on"] == "2026-12-05"
    assert docs[0]["drawn"]["area_official_m2"] is None
    assert docs[0]["drawn"]["area_m2"] == entries[0]["area_m2"]
    assert features == [
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [DRAWN_SQUARE]},
            "properties": {"id": "n2026-447"},
        }
    ]


def test_build_drawn_apply_recenters_when_center_outside_ring(tmp_path: Path) -> None:
    # 대략 위치(approx)가 그린 경계 밖이면 표식이 경계와 떨어져 보이므로 경계 중심으로 옮긴다 (T9-3)
    entries = load_drawn(_drawn_file(tmp_path, [_drawn()]), {"n2026-447"})
    docs: list[dict[str, Any]] = [
        {"id": "n2026-447", "source": "new", "geo": "approx", "center": {"lng": 126.98, "lat": 37.60}}
    ]
    apply_drawn(docs, entries)
    assert docs[0]["center"] == {"lng": 126.905, "lat": 37.555}


def test_build_drawn_zone_without_entry_has_no_drawn_key() -> None:
    docs: list[dict[str, Any]] = [{"id": "n2026-447", "geo": "approx"}]
    assert apply_drawn(docs, []) == []
    assert "drawn" not in docs[0]
    assert docs[0]["geo"] == "approx"


def test_build_drawn_rejects_unknown_id(tmp_path: Path) -> None:
    path = _drawn_file(tmp_path, [_drawn(id="n2099-001")])
    with pytest.raises(NewZoneError):
        load_drawn(path, {"n2026-447"})


def test_build_drawn_rejects_zone_that_already_has_boundary(tmp_path: Path) -> None:
    # 경계가 있는 구역(x1)은 점 구역 목록에 들어 있지 않으므로 거부된다
    path = _drawn_file(tmp_path, [_drawn(id="x1")])
    with pytest.raises(NewZoneError):
        load_drawn(path, {"n2026-447"})


def test_build_drawn_rejects_area_off_by_more_than_10_percent(tmp_path: Path) -> None:
    area = load_drawn(_drawn_file(tmp_path, [_drawn()]), {"n2026-447"})[0]["area_m2"]
    loose = _drawn_file(tmp_path, [_drawn(area_official_m2=area * 1.05)])
    assert load_drawn(loose, {"n2026-447"})[0]["area_m2"] == area
    tight = _drawn_file(tmp_path, [_drawn(area_official_m2=area * 1.2)])
    with pytest.raises(NewZoneError):
        load_drawn(tight, {"n2026-447"})


def test_build_drawn_rejects_unclosed_ring(tmp_path: Path) -> None:
    open_ring = DRAWN_SQUARE[:-1]
    path = _drawn_file(tmp_path, [_drawn(ring=open_ring)])
    with pytest.raises(NewZoneError):
        load_drawn(path, {"n2026-447"})


def test_build_drawn_rejects_point_outside_seoul(tmp_path: Path) -> None:
    far = [[128.0, 37.55], [128.01, 37.55], [128.01, 37.56], [128.0, 37.55]]
    path = _drawn_file(tmp_path, [_drawn(ring=far)])
    with pytest.raises(NewZoneError):
        load_drawn(path, {"n2026-447"})


def test_build_live_apply_sets_boundary_geo_center_and_meta() -> None:
    ring = [[126.95, 37.55], [126.96, 37.55], [126.96, 37.56], [126.95, 37.56], [126.95, 37.55]]
    entry = {
        "id": "x9999",
        "present_sn": "11140UQ120PS202609160001",
        "name_official": "시험구역",
        "area_official_m2": 980000.0,
        "rings": [ring],
        "fetched_on": "2026-12-06",
        "source_url": "https://urban.seoul.go.kr/view/html/PMNU1110000001",
    }
    docs: list[dict[str, Any]] = [
        {
            "id": "x9999",
            "kind": "redev",
            "stage": "designated",
            "geo": "building",
            "center": {"lng": 126.951, "lat": 37.551},
        }
    ]
    polys = apply_live(docs, [entry])
    assert docs[0]["geo"] == "boundary"
    assert docs[0]["center"] == {"lng": 126.955, "lat": 37.555}
    assert docs[0]["live_boundary"] == {
        "present_sn": "11140UQ120PS202609160001",
        "name_official": "시험구역",
        "area_official_m2": 980000.0,
        "fetched_on": "2026-12-06",
        "source_url": "https://urban.seoul.go.kr/view/html/PMNU1110000001",
    }
    assert set(polys) == {"x9999"}
    assert polys["x9999"].pid == "11140UQ120PS202609160001"
    assert polys["x9999"].rings[0][0] == (126.95, 37.55)
