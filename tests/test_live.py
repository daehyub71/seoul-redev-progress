"""pipeline.live — 서울도시공간포털 서울플랜+ 공식 경계(조회 응답) 변환 · 검사 테스트."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pipeline.live import LiveError, build_live_doc, convert_response, load_live

# 서울시청 근처 5174 좌표로 만든 100m × 100m 정사각형(넓이 10,000㎡)
SQUARE_5174 = [
    [198000.0, 451800.0],
    [198100.0, 451800.0],
    [198100.0, 451900.0],
    [198000.0, 451900.0],
    [198000.0, 451800.0],
]


def _response(**attr: Any) -> dict[str, Any]:
    attributes = {"PRESENT_SN": "11140UQ120PS202609160001", "DGM_NM": "시험구역", "DGM_AR": 10000.0}
    attributes.update(attr)
    return {
        "spatialReference": {"wkid": 102086, "latestWkid": 5174},
        "features": [{"attributes": attributes, "geometry": {"rings": [SQUARE_5174]}}],
    }


def test_live_convert_response_gives_wgs_ring_and_official_area() -> None:
    entry = convert_response(_response(), "x9999")
    assert entry["id"] == "x9999"
    assert entry["present_sn"] == "11140UQ120PS202609160001"
    assert entry["name_official"] == "시험구역"
    assert entry["area_official_m2"] == 10000.0
    ring = entry["rings"][0]
    assert ring[0] == ring[-1]
    lng, lat = ring[0]
    assert 126.9 < lng < 127.1 and 37.5 < lat < 37.6


def test_live_convert_response_rejects_other_crs() -> None:
    raw = _response()
    raw["spatialReference"] = {"wkid": 4326}
    with pytest.raises(LiveError):
        convert_response(raw, "x9999")


def test_live_convert_response_rejects_zero_or_many_features() -> None:
    raw = _response()
    raw["features"] = []
    with pytest.raises(LiveError):
        convert_response(raw, "x9999")


def test_live_build_doc_reads_raw_files_in_map_order(tmp_path: Path) -> None:
    sn = "11140UQ120PS202609160001"
    (tmp_path / f"{sn}.json").write_text(json.dumps(_response()), encoding="utf-8")
    doc = build_live_doc({"fetched_on": "2026-12-06", "map": {"x9999": sn}}, tmp_path)
    assert doc["fetched_on"] == "2026-12-06"
    assert [b["id"] for b in doc["boundaries"]] == ["x9999"]


def _live_file(tmp_path: Path, boundaries: list[dict[str, Any]]) -> Path:
    path = tmp_path / "live.json"
    path.write_text(
        json.dumps(
            {"fetched_on": "2026-12-06", "source_url": "https://urban.seoul.go.kr/", "boundaries": boundaries}
        ),
        encoding="utf-8",
    )
    return path


def test_live_load_accepts_point_zone_and_checks_area(tmp_path: Path) -> None:
    entry = convert_response(_response(), "x9999")
    loaded = load_live(_live_file(tmp_path, [entry]), {"x9999"})
    assert len(loaded) == 1
    assert loaded[0]["fetched_on"] == "2026-12-06"


def test_live_load_missing_file_gives_empty(tmp_path: Path) -> None:
    assert load_live(tmp_path / "none.json", {"x9999"}) == []


def test_live_load_rejects_zone_with_boundary(tmp_path: Path) -> None:
    entry = convert_response(_response(), "x9999")
    with pytest.raises(LiveError):
        load_live(_live_file(tmp_path, [entry]), set())


def test_live_load_rejects_area_mismatch(tmp_path: Path) -> None:
    entry = convert_response(_response(DGM_AR=13000.0), "x9999")
    with pytest.raises(LiveError):
        load_live(_live_file(tmp_path, [entry]), {"x9999"})


def test_live_load_rejects_duplicate_id(tmp_path: Path) -> None:
    entry = convert_response(_response(), "x9999")
    with pytest.raises(LiveError):
        load_live(_live_file(tmp_path, [entry, entry]), {"x9999"})
