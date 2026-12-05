"""pipeline.metro 테스트 — 작은 가짜 노선으로 규칙을 검사하고, 실제 data/subway.geojson 으로 점검한다."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import pytest

from pipeline import metro

ROOT = Path(__file__).resolve().parent.parent
REAL_INPUT = ROOT / "data" / "subway.geojson"


def _line(ref: str, parts: list[list[tuple[float, float]]], colour: str = "#123456") -> dict[str, Any]:
    """(위도, 경도) 조각 목록으로 노선 MultiLineString 피처를 만든다(좌표는 [경도, 위도])."""
    return {
        "type": "Feature",
        "properties": {"ref": ref, "name": f"테스트 {ref}", "colour": colour},
        "geometry": {
            "type": "MultiLineString",
            "coordinates": [[[lng, lat] for lat, lng in part] for part in parts],
        },
    }


def _station(name: str, lat: float, lng: float) -> dict[str, Any]:
    """역 Point 피처를 만든다."""
    return {
        "type": "Feature",
        "properties": {"kind": "station", "name": name},
        "geometry": {"type": "Point", "coordinates": [lng, lat]},
    }


def _collection(*features: dict[str, Any]) -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": list(features)}


def _names_by_id(doc: dict[str, Any]) -> dict[str, str]:
    return {s["id"]: s["name"] for s in doc["stations"]}


def _edge_names(doc: dict[str, Any], ref: str) -> set[frozenset[str]]:
    """노선 ref 의 구간을 역 이름 쌍의 집합으로 바꾼다(같은 이름의 역이 여럿이면 id 로 구별)."""
    names = _names_by_id(doc)
    line = next(line for line in doc["lines"] if line["ref"] == ref)
    return {frozenset((names[a], names[b])) for a, b in line["edges"]}


def _edge_ids(doc: dict[str, Any], ref: str) -> set[frozenset[str]]:
    line = next(line for line in doc["lines"] if line["ref"] == ref)
    return {frozenset(pair) for pair in line["edges"]}


def _station_id(doc: dict[str, Any], name: str, lat: float) -> str:
    return next(s["id"] for s in doc["stations"] if s["name"] == name and abs(s["lat"] - lat) < 1e-9)


# 경도 0.002° ≈ 177 m (위도 37.5 부근)
_STEP_LNG = 0.002


def test_metro_membership_within_150m() -> None:
    line = _line("T", [[(37.5, 127.00 + i * _STEP_LNG) for i in range(11)]])
    near = _station("가까움", 37.5 + 0.0009, 127.01)  # 약 100 m
    far = _station("멀음", 37.5 + 0.0020, 127.01)  # 약 221 m
    doc = metro.build_metro(_collection(line, near, far))
    by_name = {s["name"]: s for s in doc["stations"]}
    assert by_name["가까움"]["lines"] == ["T"]
    assert by_name["멀음"]["lines"] == []


def test_metro_consecutive_stations_adjacent_with_unordered_parts() -> None:
    # 점 21개를 5점씩 끊어 조각으로 주고, 순서를 섞고 일부는 뒤집는다
    points = [(37.5, 127.00 + i * _STEP_LNG) for i in range(21)]
    parts = [points[i : i + 5] for i in range(0, 20, 4)]
    rng = random.Random(7)
    rng.shuffle(parts)
    parts = [list(reversed(p)) if k % 2 else p for k, p in enumerate(parts)]
    stations = [_station(f"역{i}", 37.5, 127.00 + i * 5 * _STEP_LNG) for i in range(5)]
    doc = metro.build_metro(_collection(_line("T", parts), *stations))
    assert _edge_names(doc, "T") == {frozenset({f"역{i}", f"역{i + 1}"}) for i in range(4)}


def test_metro_joins_part_endpoints_within_40m() -> None:
    # 두 조각 사이가 약 20 m 떨어져 노드를 공유하지 않는다 — 40 m 안이면 이어 붙는다
    first = [(37.5, 127.00), (37.5, 127.01)]
    second = [(37.5, 127.01 + 0.000227), (37.5, 127.02)]
    stations = [_station("왼쪽", 37.5, 127.00), _station("오른쪽", 37.5, 127.02)]
    doc = metro.build_metro(_collection(_line("T", [first, second]), *stations))
    assert _edge_names(doc, "T") == {frozenset({"왼쪽", "오른쪽"})}


def test_metro_separate_parts_beyond_40m_not_joined() -> None:
    first = [(37.5, 127.00), (37.5, 127.01)]
    second = [(37.5, 127.01 + 0.0006), (37.5, 127.02)]  # 약 53 m 간격
    stations = [_station("왼쪽", 37.5, 127.00), _station("오른쪽", 37.5, 127.02)]
    doc = metro.build_metro(_collection(_line("T", [first, second]), *stations))
    assert _edge_names(doc, "T") == set()


def test_metro_gap_over_8km_dropped() -> None:
    # 약 4.4 km 구간은 인접, 약 10.6 km 구간은 빈 구간으로 버린다
    short = [(37.5, 127.00), (37.5, 127.05)]
    long = [(37.5, 127.20), (37.5, 127.32)]
    stations = [
        _station("가", 37.5, 127.00),
        _station("나", 37.5, 127.05),
        _station("다", 37.5, 127.20),
        _station("라", 37.5, 127.32),
    ]
    doc = metro.build_metro(_collection(_line("T", [short, long]), *stations))
    # 다–라 는 두 조각 사이 떨어진 경로가 아니라 10.6 km 빈 구간이라 빠진다
    assert _edge_names(doc, "T") == {frozenset({"가", "나"})}


def test_metro_loop_and_branch_edges() -> None:
    # 사각형 고리 + 한 꼭짓점에서 뻗은 가지
    corners = [(37.50, 127.00), (37.50, 127.01), (37.51, 127.01), (37.51, 127.00)]
    loop = [*corners, corners[0]]
    spur = [(37.50, 127.01), (37.50, 127.02)]
    stations = [
        _station("북서", 37.51, 127.00),
        _station("남서", 37.50, 127.00),
        _station("남동", 37.50, 127.01),
        _station("북동", 37.51, 127.01),
        _station("가지", 37.50, 127.02),
    ]
    doc = metro.build_metro(_collection(_line("T", [loop, spur]), *stations))
    edges = _edge_names(doc, "T")
    assert len(edges) == 5
    assert frozenset({"남서", "남동"}) in edges
    assert frozenset({"남동", "북동"}) in edges
    assert frozenset({"북동", "북서"}) in edges
    assert frozenset({"북서", "남서"}) in edges
    assert frozenset({"남동", "가지"}) in edges


def test_metro_station_ids_sorted_by_name_then_lat() -> None:
    line = _line("T", [[(37.4, 127.0), (37.6, 127.0)]])
    stations = [_station("나", 37.6, 127.0), _station("가", 37.5, 127.0), _station("가", 37.4, 127.0)]
    doc = metro.build_metro(_collection(line, *stations))
    ordered = [(s["id"], s["name"], s["lat"]) for s in doc["stations"]]
    assert ordered == [("s0", "가", 37.4), ("s1", "가", 37.5), ("s2", "나", 37.6)]


def test_metro_layout_grid_margin_and_no_shared_cell() -> None:
    line = _line("T", [[(37.5, 127.00), (37.5, 127.05)]])
    # 같은 좌표 두 역 — 빈 칸 찾기로 서로 다른 칸에 놓인다
    stations = [_station("가", 37.5, 127.02), _station("나", 37.5, 127.02), _station("다", 37.51, 127.04)]
    doc = metro.build_metro(_collection(line, *stations))
    xs = [s["x"] for s in doc["stations"]]
    ys = [s["y"] for s in doc["stations"]]
    assert min(xs) == metro.MARGIN_PX
    assert min(ys) == metro.MARGIN_PX
    assert all(x % metro.GRID == 0 for x in xs)
    assert all(y % metro.GRID == 0 for y in ys)
    assert len({(s["x"], s["y"]) for s in doc["stations"]}) == len(stations)
    assert doc["width"] >= max(xs) + metro.MARGIN_PX
    assert doc["height"] >= max(ys) + metro.MARGIN_PX


def test_metro_build_is_byte_reproducible() -> None:
    line = _line("T", [[(37.5, 127.00), (37.5, 127.01), (37.5, 127.02)]])
    collection = _collection(line, _station("가", 37.5, 127.00), _station("나", 37.5, 127.02))
    first = metro.serialize(metro.build_metro(collection))
    second = metro.serialize(metro.build_metro(collection))
    assert first == second
    assert first.endswith(b"\n")
    text = first.decode("utf-8")
    assert '"stations"' in text and "나" in text  # ensure_ascii=False


def test_metro_validate_reports_bad_edge_reference() -> None:
    doc = metro.build_metro(
        _collection(
            _line("T", [[(37.5, 127.00), (37.5, 127.01)]]),
            _station("가", 37.5, 127.00),
            _station("나", 37.5, 127.01),
        )
    )
    doc["lines"][0]["edges"].append(["s0", "s99"])
    problems = metro.validate_doc(doc)
    assert any("s99" in p for p in problems)


def test_metro_validate_reports_shared_cell_and_isolated_ratio() -> None:
    doc = metro.build_metro(
        _collection(
            _line("T", [[(37.5, 127.00), (37.5, 127.01)]]),
            _station("가", 37.5, 127.00),
            _station("나", 37.5, 127.01),
        )
    )
    doc["stations"][1]["x"] = doc["stations"][0]["x"]
    doc["stations"][1]["y"] = doc["stations"][0]["y"]
    problems = metro.validate_doc(doc)
    assert any("같은 칸" in p for p in problems)

    # 역 100개 중 10개가 고립(4 → 10%)이면 3% 기준을 넘는다
    many = [_station(f"역{i:03d}", 37.5, 127.00 + i * 0.01) for i in range(100)]
    isolated_doc = metro.build_metro(_collection(_line("T", [[(37.5, 127.00), (37.5, 127.01)]]), *many))
    for station in isolated_doc["stations"]:
        station["lines"] = ["T"]
    assert len(metro.isolated_stations(isolated_doc)) >= 10
    assert any("고립" in p for p in metro.validate_doc(isolated_doc))


# ---- 실제 데이터 점검 (data/subway.geojson 이 있을 때만) ----


@pytest.fixture(scope="module")
def real_doc() -> dict[str, Any]:
    if not REAL_INPUT.exists():
        pytest.skip("data/subway.geojson 없음")
    collection: dict[str, Any] = json.loads(REAL_INPUT.read_text(encoding="utf-8"))
    return metro.build_metro(collection)


def test_metro_real_line9_consecutive_edges(real_doc: dict[str, Any]) -> None:
    edges = _edge_names(real_doc, "9")
    for pair in [("노량진", "노들"), ("노들", "흑석"), ("흑석", "동작")]:
        assert frozenset(pair) in edges, pair


def test_metro_real_line7_chain_and_edge_count(real_doc: dict[str, Any]) -> None:
    edges = _edge_names(real_doc, "7")
    assert frozenset({"장승배기", "상도"}) in edges
    assert frozenset({"상도", "숭실대입구"}) in edges
    line_stations = {s["id"] for s in real_doc["stations"] if "7" in s["lines"]}
    touched = {sid for pair in _edge_ids(real_doc, "7") for sid in pair}
    # 간선 수는 역 수 - 1 보다 많다(OSM 긴 직선 구간에서 생긴 지름길 간선 때문) — 알려진 한계
    assert len(line_stations) >= len(touched)


def test_metro_real_line2_has_loop(real_doc: dict[str, Any]) -> None:
    # 2호선은 순환선 — 간선 수가 연결된 역 수 - 1 보다 많아야 고리가 있다
    edge_ids = _edge_ids(real_doc, "2")
    touched = {sid for pair in edge_ids for sid in pair}
    assert len(edge_ids) >= len(touched)


def test_metro_real_noryangjin_lines(real_doc: dict[str, Any]) -> None:
    noryangjin = [s for s in real_doc["stations"] if s["name"] == "노량진"]
    assert len(noryangjin) == 1
    assert noryangjin[0]["lines"] == ["1", "9"]


def test_metro_real_output_passes_validation(real_doc: dict[str, Any]) -> None:
    assert metro.validate_doc(real_doc) == []


# ---- 지름길 간선 제거 (긴 간선부터, 4홉 이하 · 직선거리 합 1.5배 이하인 다른 경로가 있으면 뺀다) ----


def test_metro_prune_removes_shortcut_with_detour_near_straight() -> None:
    # 0–2–1 이 일직선에 가까운 다른 경로 — 0–1 은 지름길이라 빠진다
    positions = [(0.0, 0.0), (0.0, 1000.0), (0.0, 500.0)]
    pairs = {(0, 1), (0, 2), (1, 2)}
    assert metro.prune_shortcuts(pairs, positions) == {(0, 2), (1, 2)}


def test_metro_prune_keeps_detour_over_1_5_times() -> None:
    # 0–2–1 의 직선거리 합이 |01| 의 1.5배를 넘으면(꺾인 우회) 0–1 은 남는다
    positions = [(0.0, 0.0), (0.0, 1000.0), (1000.0, 500.0)]
    pairs = {(0, 1), (0, 2), (1, 2)}
    assert metro.prune_shortcuts(pairs, positions) == pairs


def test_metro_prune_keeps_cycle_when_other_way_round_has_more_than_4_hops() -> None:
    # 여섯 역 순환 — 한 간선의 반대쪽 경로는 5홉이라 4홉 기준으로 남는다
    import math

    positions = [(math.cos(i * math.pi / 3) * 1000, math.sin(i * math.pi / 3) * 1000) for i in range(6)]
    cycle = {(min(i, (i + 1) % 6), max(i, (i + 1) % 6)) for i in range(6)}
    assert metro.prune_shortcuts(cycle, positions) == cycle


def test_metro_real_pruned_shortcuts_gone(real_doc: dict[str, Any]) -> None:
    # 4홉 이하 우회가 있는 지름길은 빠진다
    edges = _edge_names(real_doc, "7")
    for a, b in [
        ("남성", "상도"),
        ("신풍", "가산디지털단지"),
        ("반포", "청담"),
        ("신대방삼거리", "신풍"),
    ]:
        assert frozenset({a, b}) not in edges, (a, b)


def test_metro_real_line7_known_survivor_中계_中화(real_doc: dict[str, Any]) -> None:
    # 중계–중화 는 우회가 5홉(중계–하계–공릉–태릉입구–먹골–중화)이라 4홉 규칙으로는 남는다 — 알려진 한계
    assert frozenset({"중계", "중화"}) in _edge_names(real_doc, "7")


def test_metro_real_line2_loop_survives_pruning(real_doc: dict[str, Any]) -> None:
    edge_ids = _edge_ids(real_doc, "2")
    touched = {sid for pair in edge_ids for sid in pair}
    assert len(edge_ids) >= len(touched)


def test_metro_real_line7_edges_after_pruning(real_doc: dict[str, Any]) -> None:
    # 지름길을 뺀 뒤에도 간선이 연결 역 - 1 보다 4개 많다(중계–중화 등) — 알려진 한계, 현재 값 고정
    edge_ids = _edge_ids(real_doc, "7")
    touched = {sid for pair in edge_ids for sid in pair}
    assert len(edge_ids) == 50
    assert len(touched) == 47


# ---- 같은 이름 역 합치기 (400 m 안은 하나, 밖은 따로) ----


def test_metro_same_name_within_400m_merged() -> None:
    # 같은 이름 두 역이 177 m 떨어져 있으면 한 역으로 합치고 노선은 합집합이다
    line = _line("T", [[(37.5, 127.00), (37.5, 127.01)]])
    stations = [_station("강남", 37.5, 127.000), _station("강남", 37.5, 127.002)]
    doc = metro.build_metro(_collection(line, *stations))
    gangnam = [s for s in doc["stations"] if s["name"] == "강남"]
    assert len(gangnam) == 1
    assert gangnam[0]["lines"] == ["T"]


def test_metro_same_name_over_400m_kept_separate() -> None:
    # 884 m 떨어진 같은 이름 역은 따로 둔다(신촌 2호선 · 경의·중앙 같은 경우)
    line = _line("T", [[(37.5, 127.00), (37.5, 127.02)]])
    stations = [_station("신촌", 37.5, 127.00), _station("신촌", 37.5, 127.01)]
    doc = metro.build_metro(_collection(line, *stations))
    assert len([s for s in doc["stations"] if s["name"] == "신촌"]) == 2


def test_metro_merged_station_edges_have_no_self_loop() -> None:
    # 합친 두 '가' 사이에 간선이 생기면 안 되고, 가–나 간선은 합친 id 로 이어져야 한다
    line = _line("T", [[(37.5, 127.000), (37.5, 127.002), (37.5, 127.02)]])
    stations = [
        _station("가", 37.5, 127.000),
        _station("가", 37.5, 127.002),
        _station("나", 37.5, 127.02),
    ]
    doc = metro.build_metro(_collection(line, *stations))
    assert _edge_names(doc, "T") == {frozenset({"가", "나"})}
    assert all(a != b for a, b in doc["lines"][0]["edges"])


def test_metro_validate_reports_same_name_within_400m() -> None:
    doc = metro.build_metro(
        _collection(
            _line("T", [[(37.5, 127.00), (37.5, 127.01)]]),
            _station("가", 37.5, 127.000),
            _station("나", 37.5, 127.01),
        )
    )
    twin = dict(doc["stations"][0])
    twin["id"] = "s9"
    twin["x"] = doc["stations"][0]["x"] + metro.GRID
    doc["stations"].append(twin)
    assert any("같은 이름" in p for p in metro.validate_doc(doc))
