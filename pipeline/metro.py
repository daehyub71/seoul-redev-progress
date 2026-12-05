"""지하철 노선도 데이터 — OSM 노선 선형을 역 간 인접 그래프로 바꾸고 격자에 배치한다.

입력은 data/subway.geojson(pipeline.subway 가 만든 파일)이다. 노선마다 조각 선형을 한 그래프로 잇고,
역을 그래프 위에 붙인 뒤 다중 출발 최단거리로 구역을 나눈다. 구역 경계를 넘는 간선의 양 끝 역을
역 간 인접으로 본다. 역 좌표는 seoul-rail-progress 의 schematic 과 같은 방식(평면 변환 → 바깥 압축 →
30 px 격자 → 빈 칸 찾기)으로 격자에 놓는다.

순수 함수는 파일을 읽지 않는다. 파일 입출력은 main 에서만 한다.

사용: venv/bin/python -m pipeline.metro [--input PATH] [--out PATH] [--check]
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import sys
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

ROOT: Final[Path] = Path(__file__).resolve().parent.parent
INPUT_PATH: Final[Path] = ROOT / "data" / "subway.geojson"
OUTPUT_PATH: Final[Path] = ROOT / "data" / "metro.json"
SOURCE: Final[str] = "OpenStreetMap 기여자 (ODbL) — data/subway.geojson 에서 계산"

GRID: Final[int] = 30  # 격자 한 칸(px)
MARGIN_PX: Final[int] = 60  # 가장자리 여백(px)
CENTER: Final[tuple[float, float]] = (37.55, 126.99)  # (위도, 경도)
SCALE: Final[float] = 7000.0
# 이 반경(px) 밖은 안쪽으로 압축한다 — 도심을 넓히고 바깥을 좁힌다
COMPRESS_RADIUS: Final[float] = 700.0
COMPRESS_EXP: Final[float] = 0.62
MAX_RING: Final[int] = 40  # 빈 칸을 찾을 최대 고리 반경

SNAP_M: Final[float] = 15.0  # 꼭짓점 맞춤 거리(m)
JOIN_M: Final[float] = 40.0  # 떨어진 조각 끝을 잇는 거리(m)
STATION_LINE_M: Final[float] = 150.0  # 역이 노선에 속하는 거리(m)
GAP_M: Final[float] = 8000.0  # 이보다 긴 그래프 경로는 빈 구간으로 본다(m)
ISOLATED_MAX_RATIO: Final[float] = 0.03  # 노선에 속한 역 중 고립 허용 비율
SAME_NAME_MERGE_M: Final[float] = 400.0  # 같은 이름 역을 하나로 합치는 거리(m)

_LAT_M: Final[float] = 110540.0  # 위도 1° 의 길이(m)
_LNG_M_EQUATOR: Final[float] = 111320.0  # 경도 1° 의 길이(적도, m)
_DEFAULT_COLOUR: Final[str] = "#888888"

Point = tuple[float, float]  # (위도, 경도)
Cell = tuple[int, int]


def _to_metres(lat: float, lng: float) -> Point:
    """위경도를 로컬 평면 좌표(m)로 바꾼다. 거리 계산용이라 상수 위도 기준 등거리 근사를 쓴다.

    Args:
        lat: 위도.
        lng: 경도.

    Returns:
        (x, y) m. 동쪽·북쪽이 양수.
    """
    kx = _LNG_M_EQUATOR * math.cos(math.radians(CENTER[0]))
    return lng * kx, lat * _LAT_M


def project(lat: float, lng: float) -> tuple[float, float]:
    """위경도를 격자 계산용 평면 좌표(px)로 바꾼다. 도심을 넓히려고 먼 점은 안쪽으로 압축한다.

    Args:
        lat: 위도.
        lng: 경도.

    Returns:
        (x, y) px. y 는 남쪽이 양수다(화면 좌표).
    """
    kx = math.cos(math.radians(CENTER[0]))
    x = (lng - CENTER[1]) * kx * SCALE
    y = (CENTER[0] - lat) * SCALE
    r = math.hypot(x, y)
    if r > 0:
        f = (r / COMPRESS_RADIUS) ** COMPRESS_EXP * COMPRESS_RADIUS / r
        x, y = x * f, y * f
    return x, y


def place(x: float, y: float, taken: set[Cell]) -> Cell:
    """평면 좌표에 가장 가까운 빈 격자 칸을 고른다. 같은 거리면 (gx, gy) 순서로 고른다.

    Args:
        x: 평면 x(px).
        y: 평면 y(px).
        taken: 이미 쓰인 칸.

    Returns:
        (gx, gy).

    Raises:
        ValueError: MAX_RING 안에 빈 칸이 없을 때.
    """
    cx, cy = round(x / GRID), round(y / GRID)
    for radius in range(MAX_RING + 1):
        ring = [
            (cx + dx, cy + dy)
            for dx in range(-radius, radius + 1)
            for dy in range(-radius, radius + 1)
            if max(abs(dx), abs(dy)) == radius
        ]
        ring.sort(key=lambda c: ((c[0] * GRID - x) ** 2 + (c[1] * GRID - y) ** 2, c))
        for cell in ring:
            if cell not in taken:
                return cell
    raise ValueError(f"빈 격자 칸을 찾지 못했다: ({x:.1f}, {y:.1f})")


@dataclass
class _Graph:
    """노선 하나의 선형 그래프. 좌표는 m 평면이고, 간선 길이는 m 이다.

    Attributes:
        pos: 꼭짓점 좌표(m). 인덱스가 꼭짓점 id.
        edges: (작은 id, 큰 id) → 길이(m).
        snap_index: 맞춤 격자 키 → 꼭짓점 id.
    """

    pos: list[Point] = field(default_factory=list)
    edges: dict[tuple[int, int], float] = field(default_factory=dict)
    snap_index: dict[tuple[int, int], int] = field(default_factory=dict)

    def snap(self, x: float, y: float) -> int:
        """SNAP_M 격자에 맞춘 꼭짓점 id 를 돌려준다. 없으면 만든다."""
        key = (round(x / SNAP_M), round(y / SNAP_M))
        found = self.snap_index.get(key)
        if found is not None:
            return found
        vid = self.new_vertex(key[0] * SNAP_M, key[1] * SNAP_M)
        self.snap_index[key] = vid
        return vid

    def new_vertex(self, x: float, y: float) -> int:
        """맞춤과 상관없이 꼭짓점을 하나 더 만든다."""
        self.pos.append((x, y))
        return len(self.pos) - 1

    def add_edge(self, a: int, b: int) -> None:
        """두 꼭짓점을 잇는다. 같은 점이거나 이미 있으면 아무것도 하지 않는다."""
        if a == b:
            return
        key = (min(a, b), max(a, b))
        if key not in self.edges:
            self.edges[key] = _dist(self.pos[a], self.pos[b])


def _dist(p: Point, q: Point) -> float:
    return math.hypot(p[0] - q[0], p[1] - q[1])


def _join_endpoints(graph: _Graph, parts: Sequence[Sequence[int]]) -> None:
    """각 조각의 양 끝을, 같은 노선의 다른 꼭짓점 가운데 JOIN_M 안에서 가장 가까운 것과 잇는다."""
    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    for vid, (x, y) in enumerate(graph.pos):
        buckets[(math.floor(x / JOIN_M), math.floor(y / JOIN_M))].append(vid)
    for part in parts:
        if not part:
            continue
        own = set(part)
        for end in {part[0], part[-1]}:
            ex, ey = graph.pos[end]
            bx, by = math.floor(ex / JOIN_M), math.floor(ey / JOIN_M)
            best: tuple[float, int] | None = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for other in buckets.get((bx + dx, by + dy), []):
                        if other in own:
                            continue
                        d = _dist(graph.pos[end], graph.pos[other])
                        if d <= JOIN_M and (best is None or (d, other) < best):
                            best = (d, other)
            if best is not None:
                graph.add_edge(end, best[1])


def build_graph(parts: Sequence[Sequence[Point]]) -> _Graph:
    """노선의 조각 선형(위도·경도 목록)을 한 그래프로 만든다. 조각의 순서·방향은 상관없다.

    Args:
        parts: 조각마다 (위도, 경도) 점 목록.

    Returns:
        꼭짓점·간선이 든 그래프.
    """
    graph = _Graph()
    part_ids: list[list[int]] = []
    for part in parts:
        ids: list[int] = []
        for lat, lng in part:
            x, y = _to_metres(lat, lng)
            vid = graph.snap(x, y)
            if not ids or ids[-1] != vid:
                ids.append(vid)
        for a, b in zip(ids, ids[1:], strict=False):
            graph.add_edge(a, b)
        part_ids.append(ids)
    _join_endpoints(graph, part_ids)
    return graph


@dataclass(frozen=True)
class _Hit:
    """점에서 그래프까지 가장 가까운 지점. a·b 는 간선 양 끝, t 는 a 에서 b 쪽으로 간 비율."""

    dist: float
    a: int
    b: int
    t: float


def _nearest(graph: _Graph, p: Point) -> _Hit | None:
    """점에서 가장 가까운 간선 위의 지점을 찾는다. 간선이 없으면 None."""
    best: _Hit | None = None
    px, py = p
    for a, b in graph.edges:
        ax, ay = graph.pos[a]
        bx, by = graph.pos[b]
        dx, dy = bx - ax, by - ay
        denom = dx * dx + dy * dy
        t = 0.0 if denom == 0 else min(1.0, max(0.0, ((px - ax) * dx + (py - ay) * dy) / denom))
        d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
        if best is None or d < best.dist:
            best = _Hit(d, a, b, t)
    return best


def _attach(graph: _Graph, hit: _Hit) -> int:
    """역을 그래프에 붙인다. 가까운 끝점이면 그 꼭짓점을, 간선 가운데면 간선을 둘로 나눠 새 꼭짓점을 쓴다."""
    length = graph.edges[(hit.a, hit.b)]
    if hit.t * length <= SNAP_M:
        return hit.a
    if (1 - hit.t) * length <= SNAP_M:
        return hit.b
    del graph.edges[(hit.a, hit.b)]
    ax, ay = graph.pos[hit.a]
    bx, by = graph.pos[hit.b]
    mid = graph.new_vertex(ax + hit.t * (bx - ax), ay + hit.t * (by - ay))
    graph.add_edge(hit.a, mid)
    graph.add_edge(mid, hit.b)
    return mid


def _claim(graph: _Graph, sources: Mapping[int, int]) -> tuple[dict[int, float], dict[int, int]]:
    """여러 출발점에서 그래프 최단거리로 구역을 나눈다.

    Args:
        graph: 노선 그래프.
        sources: 꼭짓점 id → 역 번호 (역이 붙은 꼭짓점).

    Returns:
        (거리, 소유 역 번호) — 두 dict 모두 꼭짓점 id 가 키다.
    """
    adj: dict[int, list[tuple[int, float]]] = defaultdict(list)
    for (a, b), length in graph.edges.items():
        adj[a].append((b, length))
        adj[b].append((a, length))
    dist: dict[int, float] = {v: 0.0 for v in sources}
    owner: dict[int, int] = dict(sources)
    heap: list[tuple[float, int]] = [(0.0, v) for v in sorted(sources)]
    heapq.heapify(heap)
    while heap:
        d, v = heapq.heappop(heap)
        if d > dist[v]:
            continue
        for u, w in adj[v]:
            nd = d + w
            if nd < dist.get(u, math.inf):
                dist[u] = nd
                owner[u] = owner[v]
                heapq.heappush(heap, (nd, u))
    return dist, owner


def _adjacent_pairs(
    graph: _Graph, dist: Mapping[int, float], owner: Mapping[int, int]
) -> set[tuple[int, int]]:
    """구역 경계를 넘는 간선의 양 끝 역을 인접 쌍으로 모은다. 경로가 GAP_M 을 넘으면 뺀다."""
    pairs: set[tuple[int, int]] = set()
    for (u, v), length in graph.edges.items():
        if u not in owner or v not in owner:
            continue
        a, b = owner[u], owner[v]
        if a == b:
            continue
        if dist[u] + length + dist[v] > GAP_M:
            continue
        pairs.add((min(a, b), max(a, b)))
    return pairs


PRUNE_HOPS: Final[int] = 4  # 지름길 판정에서 본 우회 경로의 최대 간선 수
PRUNE_RATIO: Final[float] = 1.5  # 우회 경로 직선거리 합이 |AB| 의 이 배수 이하면 지름길


def _has_short_detour(
    adj: Mapping[int, list[tuple[int, float]]], a: int, b: int, bound: float
) -> bool:
    """a 에서 b 로 가는 다른 경로가 PRUNE_HOPS 이하이고 길이 합이 bound 이하인지 본다.

    직접 간선(한 홉)은 세지 않는다. 길이는 역 사이 직선거리 합이다.
    """

    def walk(node: int, hops: int, total: float, visited: set[int]) -> bool:
        for nxt, step in adj.get(node, []):
            if nxt in visited or total + step > bound:
                continue
            if hops == 0 and nxt == b:
                continue  # 직접 간선은 우회가 아니다
            if nxt == b:
                return True
            if hops + 1 < PRUNE_HOPS and walk(nxt, hops + 1, total + step, visited | {nxt}):
                return True
        return False

    return walk(a, 0, 0.0, {a})


def prune_shortcuts(
    pairs: Collection[tuple[int, int]], positions: Sequence[Point]
) -> set[tuple[int, int]]:
    """지름길 간선을 뺀다. 긴 간선부터 하나씩 보고, 뺀 뒤의 그래프로 다음 간선을 본다.

    간선 A–B 는 A 와 B 를 잇는 다른 경로가 PRUNE_HOPS 홉 이하이고 역 사이 직선거리 합이
    |AB| 의 PRUNE_RATIO 배 이하이면 지운다. 순환선은 반대쪽 경로가 길어 남는다.

    Args:
        pairs: 역 번호 쌍의 집합(작은 번호, 큰 번호).
        positions: 역 번호 → 평면 좌표(m).

    Returns:
        지름길을 뺀 역 번호 쌍의 집합.
    """
    keep = {(min(a, b), max(a, b)) for a, b in pairs}

    def length(a: int, b: int) -> float:
        return _dist(positions[a], positions[b])

    for a, b in sorted(keep, key=lambda e: (-length(*e), e)):
        adj: dict[int, list[tuple[int, float]]] = defaultdict(list)
        for x, y in keep:
            if (x, y) == (a, b):
                continue
            adj[x].append((y, length(x, y)))
            adj[y].append((x, length(x, y)))
        if _has_short_detour(adj, a, b, PRUNE_RATIO * length(a, b)):
            keep.discard((a, b))
    return keep


def _merge_same_name(raw: Sequence[tuple[str, float, float]]) -> list[tuple[str, float, float]]:
    """같은 이름이고 SAME_NAME_MERGE_M 안에 있는 역을 하나로 합친다. 좌표는 평균을 쓴다.

    합치는 것은 이어진 묶음 단위다(A–B, B–C 가 모두 가까우면 A·B·C 가 한 역). 묶음 순서는 입력 순서를 따른다.

    Args:
        raw: (이름, 위도, 경도) 목록.

    Returns:
        합친 뒤의 (이름, 위도, 경도) 목록.
    """
    parent = list(range(len(raw)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_name: dict[str, list[int]] = defaultdict(list)
    for i, (name, _, _) in enumerate(raw):
        by_name[name].append(i)
    for members in by_name.values():
        for pos_a, i in enumerate(members):
            for j in members[pos_a + 1 :]:
                gap = _dist(_to_metres(raw[i][1], raw[i][2]), _to_metres(raw[j][1], raw[j][2]))
                if gap <= SAME_NAME_MERGE_M:
                    parent[find(j)] = find(i)

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(raw)):
        groups[find(i)].append(i)
    merged: list[tuple[str, float, float]] = []
    for root in sorted(groups):
        members = groups[root]
        name = raw[root][0]
        lat = sum(raw[i][1] for i in members) / len(members)
        lng = sum(raw[i][2] for i in members) / len(members)
        merged.append((name, lat, lng))
    return merged


def build_metro(collection: Mapping[str, Any]) -> dict[str, Any]:
    """subway.geojson 내용으로 노선도 문서 한 벌을 만든다.

    역은 (이름, 위도) 순으로 정렬해 s{번호} id 를 붙인다. 노선마다 그래프를 만들고,
    150 m 안의 역을 붙여 인접 쌍을 구한 뒤 격자에 배치한다.

    Args:
        collection: GeoJSON FeatureCollection 의 내용.

    Returns:
        source · grid · width · height · stations · lines 를 가진 dict.
    """
    features: list[Mapping[str, Any]] = list(collection.get("features", []))

    raw_stations: list[tuple[str, float, float]] = []
    line_parts: dict[str, list[list[Point]]] = defaultdict(list)
    line_meta: dict[str, tuple[str, str]] = {}
    for feature in features:
        geometry = feature.get("geometry") or {}
        props = feature.get("properties") or {}
        gtype = geometry.get("type")
        if gtype == "Point" and props.get("kind") == "station":
            lng, lat = geometry["coordinates"][:2]
            raw_stations.append((str(props.get("name", "")), float(lat), float(lng)))
        elif gtype in ("MultiLineString", "LineString") and props.get("ref"):
            ref = str(props["ref"])
            coords = geometry["coordinates"]
            parts = coords if gtype == "MultiLineString" else [coords]
            for part in parts:
                line_parts[ref].append([(float(c[1]), float(c[0])) for c in part])
            line_meta.setdefault(
                ref,
                (str(props.get("name") or ref), str(props.get("colour") or _DEFAULT_COLOUR)),
            )

    raw_stations = _merge_same_name(raw_stations)
    raw_stations.sort(key=lambda s: (s[0], s[1], s[2]))
    station_ids = [f"s{i}" for i in range(len(raw_stations))]
    station_lines: list[list[str]] = [[] for _ in raw_stations]
    line_pairs: dict[str, set[tuple[int, int]]] = {}

    station_metres = [_to_metres(lat, lng) for _, lat, lng in raw_stations]
    for ref in sorted(line_parts):
        graph = build_graph(line_parts[ref])
        sources: dict[int, int] = {}
        for si, p in enumerate(station_metres):
            hit = _nearest(graph, p)  # 앞 역을 붙이며 간선이 나뉠 수 있어 그때마다 다시 잰다
            if hit is None or hit.dist > STATION_LINE_M:
                continue
            station_lines[si].append(ref)
            sources.setdefault(_attach(graph, hit), si)
        dist, owner = _claim(graph, sources)
        line_pairs[ref] = prune_shortcuts(_adjacent_pairs(graph, dist, owner), station_metres)

    cells = _layout([(lat, lng) for _, lat, lng in raw_stations])

    stations: list[dict[str, Any]] = []
    for si, (name, lat, lng) in enumerate(raw_stations):
        gx, gy = cells[si]
        stations.append(
            {
                "id": station_ids[si],
                "name": name,
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "x": gx,
                "y": gy,
                "lines": sorted(station_lines[si]),
            }
        )

    lines: list[dict[str, Any]] = []
    for ref in sorted(line_parts):
        name, colour = line_meta[ref]
        pairs = sorted(line_pairs[ref])
        lines.append(
            {
                "ref": ref,
                "name": name,
                "colour": colour,
                "edges": [[station_ids[a], station_ids[b]] for a, b in pairs],
            }
        )

    width = max((s["x"] for s in stations), default=0) + MARGIN_PX
    height = max((s["y"] for s in stations), default=0) + MARGIN_PX
    return {
        "source": SOURCE,
        "grid": GRID,
        "width": width,
        "height": height,
        "stations": stations,
        "lines": lines,
    }


def _layout(points: Sequence[Point]) -> list[tuple[int, int]]:
    """역 좌표를 격자 칸으로 놓고, 최소 좌표가 MARGIN_PX 가 되도록 옮긴 px 좌표 목록을 돌려준다."""
    taken: set[Cell] = set()
    raw: list[Cell] = []
    for lat, lng in points:
        x, y = project(lat, lng)
        cell = place(x, y, taken)
        taken.add(cell)
        raw.append(cell)
    if not raw:
        return []
    min_gx = min(c[0] for c in raw)
    min_gy = min(c[1] for c in raw)
    return [
        ((gx - min_gx) * GRID + MARGIN_PX, (gy - min_gy) * GRID + MARGIN_PX) for gx, gy in raw
    ]


def validate_doc(doc: Mapping[str, Any]) -> list[str]:
    """문서를 검사해 문제 목록을 돌려준다. 빈 목록이면 통과.

    검사: 필드 형식, 역 id 중복, 같은 칸에 역 둘, 구간이 모르는 역을 가리킴,
    역의 노선 목록과 구간 소속의 불일치, 고립 역 비율(ISOLATED_MAX_RATIO 초과).

    Args:
        doc: build_metro 의 결과(또는 파일에서 읽은 내용).

    Returns:
        사람이 읽을 문제 설명 목록.
    """
    problems: list[str] = []
    stations: list[Mapping[str, Any]] = list(doc.get("stations", []))
    lines: list[Mapping[str, Any]] = list(doc.get("lines", []))
    if doc.get("grid") != GRID:
        problems.append(f"grid 가 {GRID} 이 아니다: {doc.get('grid')!r}")

    ids: set[str] = set()
    cells: dict[Cell, str] = {}
    for st in stations:
        sid = str(st.get("id"))
        if sid in ids:
            problems.append(f"역 id 중복: {sid}")
        ids.add(sid)
        cell = (int(st.get("x", -1)), int(st.get("y", -1)))
        if cell in cells:
            problems.append(f"같은 칸에 역 둘: {cell} — {cells[cell]}, {sid}")
        else:
            cells[cell] = sid
        if not isinstance(st.get("lines"), list):
            problems.append(f"역 {sid}: lines 가 목록이 아니다")

    line_refs = [str(ln.get("ref")) for ln in lines]
    if line_refs != sorted(line_refs):
        problems.append("lines 가 ref 순으로 정렬돼 있지 않다")

    membership: dict[str, set[str]] = defaultdict(set)
    for ln in lines:
        ref = str(ln.get("ref"))
        for pair in ln.get("edges", []):
            for sid in pair:
                if sid not in ids:
                    problems.append(f"노선 {ref}: 모르는 역 {sid}")
                membership[str(sid)].add(ref)
            if len(pair) != 2 or pair[0] == pair[1]:
                problems.append(f"노선 {ref}: 잘못된 구간 {pair}")

    by_id = {str(st.get("id")): st for st in stations}
    for sid, refs in membership.items():
        station = by_id.get(sid)
        if station is not None and not refs <= set(station.get("lines", [])):
            problems.append(f"역 {sid}: 구간의 노선 {sorted(refs)} 이 역의 노선 목록에 없다")

    by_name: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for st in stations:
        by_name[str(st.get("name"))].append(st)
    for name, group in by_name.items():
        for pos_a, first in enumerate(group):
            for second in group[pos_a + 1 :]:
                gap = _dist(
                    _to_metres(float(first["lat"]), float(first["lng"])),
                    _to_metres(float(second["lat"]), float(second["lng"])),
                )
                if gap <= SAME_NAME_MERGE_M:
                    problems.append(f"같은 이름 400m 안 역: {name} — {first['id']}, {second['id']}")

    with_lines = [st for st in stations if st.get("lines")]
    isolated = isolated_stations(doc)
    if with_lines:
        ratio = len(isolated) / len(with_lines)
        if ratio > ISOLATED_MAX_RATIO:
            problems.append(
                f"고립 역 {len(isolated)}/{len(with_lines)} ({ratio:.1%}) "
                f"— 기준 {ISOLATED_MAX_RATIO:.0%} 초과"
            )
    return problems


def isolated_stations(doc: Mapping[str, Any]) -> list[str]:
    """노선에 속하지만 어느 노선에서도 구간이 없는 역 id 목록(이름순 정렬 아님, 역 순서)."""
    connected: set[str] = set()
    for ln in doc.get("lines", []):
        for pair in ln.get("edges", []):
            connected.update(str(sid) for sid in pair)
    return [
        str(st["id"])
        for st in doc.get("stations", [])
        if st.get("lines") and str(st["id"]) not in connected
    ]


def serialize(doc: Mapping[str, Any]) -> bytes:
    """문서를 재현 가능한 바이트로 바꾼다(키 정렬, 들여쓰기 1, 끝 줄바꿈)."""
    text = json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=1) + "\n"
    return text.encode("utf-8")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="pipeline.metro",
        description="subway.geojson → 노선도 격자 데이터(data/metro.json).",
    )
    parser.add_argument("--input", type=Path, default=INPUT_PATH, help="입력 GeoJSON")
    parser.add_argument("--out", type=Path, default=OUTPUT_PATH, help="출력 파일")
    parser.add_argument(
        "--check", action="store_true", help="기존 출력만 검증한다(다시 쓰지 않는다)"
    )
    return parser.parse_args(argv)


def _summary(doc: Mapping[str, Any], size: int) -> str:
    edges = sum(len(ln["edges"]) for ln in doc["lines"])
    return (
        f"역 {len(doc['stations'])} · 노선 {len(doc['lines'])} · 구간 {edges} · "
        f"고립 {len(isolated_stations(doc))} · {size} bytes"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """명령줄 진입점.

    검증을 통과해야만 파일을 쓴다. --check 는 기존 파일을 검증하고 입력으로 다시 만든 바이트와 비교한다.

    Args:
        argv: 인자 목록. None 이면 sys.argv.

    Returns:
        종료 코드. 0 은 성공, 1 은 읽기 실패·검증 실패·재현 불일치.
    """
    args = _parse_args(argv)
    try:
        collection: dict[str, Any] = json.loads(args.input.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1

    doc = build_metro(collection)
    data = serialize(doc)
    problems = validate_doc(doc)
    if args.check:
        try:
            committed = args.out.read_bytes()
            committed_doc: dict[str, Any] = json.loads(committed.decode("utf-8"))
        except (OSError, ValueError) as exc:
            print(f"오류: {exc}", file=sys.stderr)
            return 1
        problems = validate_doc(committed_doc)
        if committed != data:
            problems.append("입력으로 다시 만든 내용과 파일이 다르다(재현 불일치)")
        for problem in problems:
            print(problem)
        if problems:
            return 1
        print(f"검증 통과: {_summary(committed_doc, len(committed))}")
        return 0

    if problems:
        for problem in problems:
            print(problem)
        return 1
    args.out.write_bytes(data)
    print(f"{_summary(doc, len(data))} → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
