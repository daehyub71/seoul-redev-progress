"""pipeline.subway 테스트 — 네트워크 없이 고정 응답으로 검사한다 (F27)."""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from pipeline import subway

FIXTURE = Path(__file__).parent / "fixtures" / "overpass_subway_small.json"


def _elements() -> list[dict[str, Any]]:
    payload: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return payload["elements"]


def _feature(collection: dict[str, Any], name: str) -> dict[str, Any]:
    for feature in collection["features"]:
        if feature["properties"].get("name") == name and feature["geometry"]["type"] in (
            "LineString",
            "MultiLineString",
        ):
            return feature
    raise AssertionError(f"노선 없음: {name}")


def test_build_query_contains_bbox_and_route_filters() -> None:
    query = subway.build_query((37.40, 126.75, 37.72, 127.20))
    assert "(37.4,126.75,37.72,127.2)" in query
    assert '["route"~"^(subway|light_rail|train)$"]' in query
    assert 'node["station"~"^(subway|train)$"]' in query
    assert "out geom;" in query


def test_build_query_excludes_construction_and_proposed() -> None:
    query = subway.build_query(subway.BBOX)
    assert '[!"construction"]' in query
    assert '[!"proposed"]' in query


def test_parse_lines_merges_per_route_and_skips_platforms() -> None:
    collection = subway.build_collection(_elements())
    line1 = _feature(collection, "1호선")
    # 2001 과 2002 두 구간이 하나의 MultiLineString 으로 합쳐진다 (role=platform 은 뺀다)
    assert line1["geometry"]["type"] == "MultiLineString"
    assert len(line1["geometry"]["coordinates"]) == 2
    assert line1["properties"] == {"name": "1호선", "ref": "1", "colour": "#0052A4"}
    assert _feature(collection, "2호선")["geometry"]["type"] == "LineString"


def test_parse_lines_dedupes_same_way_across_relations() -> None:
    # 1005 관계는 2001 way 를 되돌림 방향으로 또 가진다 — 같은 way 는 한 번만
    collection = subway.build_collection(_elements())
    line1 = _feature(collection, "1호선")
    total_parts = len(line1["geometry"]["coordinates"])
    assert total_parts == 2


def test_parse_lines_skips_construction_relation() -> None:
    names = {f["properties"].get("name") for f in subway.build_collection(_elements())["features"]}
    assert "9호선" not in names


def test_parse_lines_keeps_light_rail_without_ref() -> None:
    feature = _feature(subway.build_collection(_elements()), "우이신설선")
    assert feature["properties"]["ref"] is None


def test_simplify_removes_collinear_point_and_keeps_corner() -> None:
    straight = [(37.5, 126.97), (37.5, 126.975), (37.5, 126.98)]
    assert len(subway.simplify(straight, epsilon_m=10.0)) == 2
    bent = [(37.5, 126.97), (37.51, 126.975), (37.5, 126.98)]
    assert len(subway.simplify(bent, epsilon_m=10.0)) == 3


def test_stations_dedupe_same_name_within_150m() -> None:
    stations = subway.build_collection(_elements())["features"]
    points = [f for f in stations if f["geometry"]["type"] == "Point"]
    names = sorted(f["properties"]["name"] for f in points)
    # 시청 두 노드(약 20 m)는 하나로, 3006 시청(약 5 km)은 따로 남는다
    assert names == ["서울역", "시청", "시청"]
    assert all(f["properties"]["kind"] == "station" for f in points)


def test_stations_skip_unnamed_and_non_subway_nodes() -> None:
    points = [f for f in subway.build_collection(_elements())["features"] if f["geometry"]["type"] == "Point"]
    names = {f["properties"]["name"] for f in points}
    assert "동대문" not in names
    assert len(points) == 3


def test_haversine_m_known_distance() -> None:
    # 위도 0.001도 ≈ 111 m
    assert subway.haversine_m(37.0, 127.0, 37.001, 127.0) == pytest.approx(111.2, abs=0.5)


def test_round_coordinates_six_decimals() -> None:
    collection = subway.build_collection(_elements())
    station = next(f for f in collection["features"] if f["geometry"]["type"] == "Point")
    lng, lat = station["geometry"]["coordinates"]
    assert lng == round(lng, 6)
    assert lat == round(lat, 6)


def test_serialize_is_deterministic_and_round_trips() -> None:
    collection = subway.build_collection(_elements())
    first = subway.serialize(collection)
    second = subway.serialize(json.loads(first))
    assert first == second
    assert first.endswith(b"\n")
    assert collection["attribution"] == "© OpenStreetMap contributors (ODbL)"


def test_fetch_retries_on_server_error_then_succeeds() -> None:
    calls: list[int] = []
    sleeps: list[float] = []
    body = json.dumps({"elements": []}).encode("utf-8")

    def opener(request: Any, timeout_s: float) -> bytes:
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.HTTPError(request.full_url, 503, "busy", None, None)
        return body

    result = subway.fetch("q", retries=2, backoff_s=1.0, opener=opener, sleep=sleeps.append)
    assert result == {"elements": []}
    assert len(calls) == 2
    assert sleeps == [1.0]


def test_fetch_gives_up_on_runtime_error_remark() -> None:
    body = json.dumps({"elements": [], "remark": "runtime error: timeout"}).encode("utf-8")

    with pytest.raises(subway.OverpassError):
        subway.fetch("q", retries=1, opener=lambda r, t: body, sleep=lambda s: None)


def test_load_or_fetch_reuses_cache_without_network(tmp_path: Path) -> None:
    cache = tmp_path / "overpass_subway.json"
    cache.write_text(json.dumps({"elements": [{"type": "node"}]}), encoding="utf-8")

    def fail(query: str) -> dict[str, Any]:
        raise AssertionError("네트워크를 쓰면 안 된다")

    payload = subway.load_or_fetch(cache, refresh=False, fetcher=fail)
    assert payload["elements"] == [{"type": "node"}]


def test_load_or_fetch_refresh_writes_cache(tmp_path: Path) -> None:
    cache = tmp_path / "raw" / "overpass_subway.json"
    payload = subway.load_or_fetch(cache, refresh=True, fetcher=lambda query: {"elements": []})
    assert payload == {"elements": []}
    assert json.loads(cache.read_text(encoding="utf-8")) == {"elements": []}


def test_check_output_reports_bad_attribution(tmp_path: Path) -> None:
    collection = subway.build_collection(_elements())
    collection["attribution"] = "wrong"
    path = tmp_path / "subway.geojson"
    path.write_bytes(subway.serialize(collection))
    problems = subway.check_output(path)
    assert any("attribution" in p for p in problems)


def test_check_output_accepts_clean_output(tmp_path: Path) -> None:
    path = tmp_path / "subway.geojson"
    path.write_bytes(subway.serialize(subway.build_collection(_elements())))
    assert subway.check_output(path) == []


def test_parse_lines_groups_direction_variants_by_ref() -> None:
    # OSM 노선 관계는 방향·구간별로 나뉘고 이름에 ": 출발 → 도착" 이 붙는다 — 호선(ref) 하나로 합친다
    elements: list[dict[str, Any]] = [
        {
            "type": "relation",
            "id": 1,
            "tags": {
                "route": "subway",
                "ref": "7",
                "name": "서울 지하철 7호선: 도봉산 → 석남",
                "colour": "#7D4E24",
            },
            "members": [
                {
                    "type": "way",
                    "ref": 10,
                    "role": "",
                    "geometry": [{"lat": 37.5, "lon": 127.0}, {"lat": 37.51, "lon": 127.0}],
                }
            ],
        },
        {
            "type": "relation",
            "id": 2,
            "tags": {
                "route": "subway",
                "ref": "7",
                "name": "서울 지하철 7호선: 석남 → 도봉산",
                "colour": "#7D4E24",
            },
            "members": [
                {
                    "type": "way",
                    "ref": 10,
                    "role": "",
                    "geometry": [{"lat": 37.51, "lon": 127.0}, {"lat": 37.5, "lon": 127.0}],
                },
                {
                    "type": "way",
                    "ref": 11,
                    "role": "",
                    "geometry": [{"lat": 37.51, "lon": 127.0}, {"lat": 37.52, "lon": 127.0}],
                },
            ],
        },
    ]
    features = subway.parse_lines(elements)
    assert len(features) == 1
    assert features[0]["properties"] == {"name": "서울 지하철 7호선", "ref": "7", "colour": "#7D4E24"}
    assert features[0]["geometry"]["type"] == "MultiLineString"
    assert len(features[0]["geometry"]["coordinates"]) == 2


def test_build_query_includes_train_relations_for_filtering() -> None:
    # 수도권 전철(신분당선 · 수인분당선 · 경의중앙선 등)은 route=train 으로 태그된다 — 질의에 넣고 거른다
    query = subway.build_query((37.40, 126.75, 37.72, 127.20))
    assert '["route"~"^(subway|light_rail|train)$"]' in query


def _train_relation(rid: int, tags: dict[str, str], way: int) -> dict[str, Any]:
    return {
        "type": "relation",
        "id": rid,
        "tags": {"route": "train", **tags},
        "members": [
            {
                "type": "way",
                "ref": way,
                "role": "",
                "geometry": [{"lat": 37.5, "lon": 127.0}, {"lat": 37.5, "lon": 127.01}],
            }
        ],
    }


def test_parse_lines_includes_seoul_metro_train_relations() -> None:
    # 수도권 전철 network 의 route=train 은 신분당선 · AREX 처럼 노선으로 낸다
    elements = [
        _train_relation(1, {"network": "수도권 전철", "ref": "신분당", "name": "신분당선: 광교 → 신사"}, 10),
        _train_relation(
            2, {"ref": "AREX", "name": "인천국제공항철도 직통열차: 서울역 → 인천공항2터미널"}, 11
        ),
    ]
    names = {f["properties"]["name"] for f in subway.parse_lines(elements)}
    assert names == {"신분당선", "인천국제공항철도 직통열차"}


def test_parse_lines_excludes_intercity_and_other_train_relations() -> None:
    # KTX · ITX · 무궁화 · 코레일 network 는 수도권 노선이 아니다
    elements = [
        _train_relation(1, {"network": "KTX", "name": "경부선 KTX: 서울 → 부산"}, 10),
        _train_relation(2, {"network": "코레일", "name": "호남선 무궁화호: 용산 → 목포"}, 11),
        _train_relation(3, {"network": "코레일", "ref": "201", "name": "경부선 (서울역 행)"}, 12),
    ]
    assert subway.parse_lines(elements) == []


def test_parse_stations_keeps_train_station_only_near_included_line() -> None:
    # station=train 역은 포함된 노선 150 m 안에 있을 때만 남긴다 (KTX 전용 역 제외)
    line_elements = [_train_relation(1, {"network": "수도권 전철", "ref": "경강", "name": "경강선"}, 10)]
    lines = subway.parse_lines(line_elements)
    tags = {"station": "train", "railway": "station"}
    near = {"type": "node", "lat": 37.5001, "lon": 127.005, "tags": {**tags, "name": "근처"}}
    far = {"type": "node", "lat": 37.9, "lon": 127.5, "tags": {**tags, "name": "먼곳"}}
    names = [f["properties"]["name"] for f in subway.parse_stations([near, far], lines)]
    assert names == ["근처"]
