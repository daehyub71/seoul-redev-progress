"""pipeline.build 테스트: 도형 조립(바깥·구멍) · 파일 쓰기 · --check 검사 항목.

실제 원본 자료가 필요한 통합 테스트는 tests/test_real_data.py 에 있다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pipeline.build import Outputs, check_outputs, polygon_geometry, write_if_changed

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
