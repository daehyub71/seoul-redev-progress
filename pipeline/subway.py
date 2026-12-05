"""OSM Overpass 에서 서울·근처 운영 중 지하철 노선과 역을 받아 GeoJSON 으로 만든다 (F27).

받는 것: route=subway · route=light_rail 관계(공사·계획·폐지 제외)의 구간 선형,
station=subway 역 node. 노선은 (이름, 호선, 색) 단위로 합쳐 MultiLineString 으로 내고,
선형은 Douglas-Peucker 로 약 10 m 까지 단순화한다. 역은 같은 이름이 150 m 안에 있으면 하나로 본다.

네트워크를 쓰는 것은 fetch 뿐이고, 파일을 쓰는 것은 save_raw·write 뿐이다.
원본 응답은 저장소 밖 ~/.cache/seoul-redev-progress/raw/ 에 둔다.
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

ENDPOINT: Final[str] = "https://overpass-api.de/api/interpreter"
# 일반 이름만 쓴다 (개인정보·연락처 금지)
USER_AGENT: Final[str] = "seoul-redev-progress/0.1"
# 남, 서, 북, 동 — 서울 · 근처 (SPEC F27)
BBOX: Final[tuple[float, float, float, float]] = (37.40, 126.75, 37.72, 127.20)
# 점검용 넓은 범위 — 노선 선형은 bbox 밖으로 나갈 수 있다
SANITY_BBOX: Final[tuple[float, float, float, float]] = (36.5, 126.0, 38.5, 128.0)
ATTRIBUTION: Final[str] = "© OpenStreetMap contributors (ODbL)"
SIMPLIFY_M: Final[float] = 10.0
STATION_DEDUPE_M: Final[float] = 150.0
COORD_DECIMALS: Final[int] = 6
MAX_BYTES: Final[int] = 1_200_000
QUERY_TIMEOUT_S: Final[int] = 180
CACHE_PATH: Final[Path] = Path.home() / ".cache" / "seoul-redev-progress" / "raw" / "overpass_subway.json"
OUTPUT_PATH: Final[Path] = Path(__file__).resolve().parent.parent / "data" / "subway.geojson"

# 다시 해 볼 만한 HTTP 상태 (과부하·한도·게이트웨이)
_RETRY_STATUS: Final[frozenset[int]] = frozenset({429, 500, 502, 503, 504})
_RUNTIME_ERROR: Final[str] = "runtime error"
# 운영 중이 아닌 노선 표지 (서버 쪽 질의에서도 뺀다)
_NOT_OPERATING_KEYS: Final[tuple[str, ...]] = ("construction", "proposed", "disused", "abandoned")
# 승강장·정류 구간은 노선 선형이 아니다
_STOP_ROLE_PREFIXES: Final[tuple[str, ...]] = ("platform", "stop")
# route=train 중 수도권 전철만 받는다 (KTX · ITX · 무궁화 · 새마을 · 코레일 일반선 제외)
_SEOUL_METRO_NETWORKS: Final[frozenset[str]] = frozenset({"수도권 전철", "Seoul Metropolitan Subway"})
# 공항철도 직통열차는 network 태그가 없고 ref 로 구별한다
_SEOUL_METRO_REFS: Final[frozenset[str]] = frozenset({"AREX"})
# station=train 역은 포함된 노선이 이 거리 안에 있을 때만 남긴다
STATION_LINE_M: Final[float] = 150.0
_LAT_M: Final[float] = 110540.0
_LNG_M_AT_EQUATOR: Final[float] = 111320.0
_EARTH_R_M: Final[float] = 6371000.0

Point = tuple[float, float]  # (위도, 경도)
Element = dict[str, Any]
Fetcher = Callable[[str], dict[str, Any]]


class OverpassError(RuntimeError):
    """Overpass 에서 쓸 수 있는 응답을 받지 못했다."""


def build_query(bbox: tuple[float, float, float, float] = BBOX) -> str:
    """운영 중 지하철 노선 · 역을 받는 Overpass QL 질의문을 만든다.

    Args:
        bbox: (남, 서, 북, 동) 위도·경도.

    Returns:
        질의문. 같은 인자면 같은 문자열.

    Raises:
        ValueError: bbox 가 유한하지 않거나 남 >= 북·서 >= 동 일 때.
    """
    south, west, north, east = bbox
    if not all(math.isfinite(v) for v in bbox) or south >= north or west >= east:
        raise ValueError(f"bbox 는 (남, 서, 북, 동) 이어야 한다: {bbox}")
    box = f"({south},{west},{north},{east})"
    return (
        f"[out:json][timeout:{QUERY_TIMEOUT_S}];\n"
        "(\n"
        f'  relation["type"="route"]["route"~"^(subway|light_rail|train)$"]'
        '[!"construction"][!"proposed"][!"disused"][!"abandoned"]'
        f"{box};\n"
        f'  node["station"~"^(subway|train)$"]["railway"="station"]{box};\n'
        f'  node["station"="subway"]["public_transport"="station"]{box};\n'
        ");\n"
        "out geom;\n"
    )


# 파이썬 공식 설치본은 인증서 묶음이 비어 있을 수 있어 시스템 묶음을 쓴다 (fetch.py 와 같은 방식)
SYSTEM_CA_BUNDLE: Final[Path] = Path("/etc/ssl/cert.pem")


def _ssl_context() -> ssl.SSLContext:
    if SYSTEM_CA_BUNDLE.exists():
        return ssl.create_default_context(cafile=str(SYSTEM_CA_BUNDLE))
    return ssl.create_default_context()


def _urlopen(request: urllib.request.Request, timeout_s: float) -> bytes:
    # 기본 받기 — fetch 가 http(s) 주소만 넘긴다
    context = _ssl_context()
    with urllib.request.urlopen(request, timeout=timeout_s, context=context) as response:
        body: bytes = response.read()
    return body


def fetch(
    query: str,
    *,
    endpoint: str = ENDPOINT,
    retries: int = 3,
    timeout_s: float = 200.0,
    backoff_s: float = 5.0,
    opener: Callable[[urllib.request.Request, float], bytes] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """질의문을 Overpass 에 보내 응답 JSON 을 받는다.

    과부하(429·5xx)·연결 오류·시간 초과·JSON 이 아닌 본문·한도에 걸린 잘린 응답이면
    기다렸다가 다시 한다. 기다리는 시간은 backoff_s 에서 시작해 두 배씩 늘어난다.

    Args:
        query: Overpass QL 질의문.
        endpoint: Overpass interpreter 주소. http·https 만.
        retries: 첫 시도 뒤 다시 해 보는 횟수.
        timeout_s: 한 번 받을 때의 제한 시간(초).
        backoff_s: 첫 재시도 전 기다리는 시간(초).
        opener: 요청을 보내 본문 바이트를 돌려주는 함수. 테스트에서 가짜로 바꾼다.
        sleep: 기다리는 함수. 테스트에서 가짜로 바꾼다.

    Returns:
        응답 JSON (elements 리스트 포함).

    Raises:
        ValueError: endpoint 가 http·https 가 아니거나 retries 가 음수일 때.
        OverpassError: 다시 해도 받지 못했거나 다시 해 볼 수 없는 HTTP 오류일 때.
    """
    if urllib.parse.urlsplit(endpoint).scheme not in ("http", "https"):
        raise ValueError(f"endpoint 는 http·https 주소여야 한다: {endpoint!r}")
    if retries < 0:
        raise ValueError(f"retries 는 0 이상이어야 한다: {retries}")
    send = opener if opener is not None else _urlopen
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    attempts = retries + 1
    last_error = ""
    for attempt in range(attempts):
        if attempt > 0:
            sleep(backoff_s * 2 ** (attempt - 1))
        request = urllib.request.Request(
            endpoint, data=data, headers={"User-Agent": USER_AGENT}, method="POST"
        )
        try:
            body = send(request, timeout_s)
        except urllib.error.HTTPError as exc:
            if exc.code not in _RETRY_STATUS:
                raise OverpassError(f"Overpass HTTP {exc.code}") from exc
            last_error = f"HTTP {exc.code}"
            continue
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            continue
        try:
            payload = json.loads(body)
        except ValueError:
            last_error = "본문이 JSON 이 아니다"
            continue
        if not (isinstance(payload, dict) and isinstance(payload.get("elements"), list)):
            last_error = "응답에 elements 가 없다"
            continue
        remark = payload.get("remark")
        if isinstance(remark, str) and _RUNTIME_ERROR in remark:
            # 한도에 걸려 elements 가 잘린 응답 — 그대로 쓰면 노선이 빠진다
            last_error = remark
            continue
        result: dict[str, Any] = payload
        return result
    raise OverpassError(f"Overpass 응답을 받지 못했다 ({attempts}번 시도, 마지막: {last_error})")


def load_or_fetch(cache_path: Path, *, refresh: bool, fetcher: Fetcher) -> dict[str, Any]:
    """캐시 파일이 있으면 그것을 쓰고, 없거나 refresh 면 받아서 캐시에 남긴다.

    Args:
        cache_path: 원본 응답을 저장할 경로(저장소 밖).
        refresh: True 면 캐시를 무시하고 다시 받는다.
        fetcher: 질의문을 받아 응답을 돌려주는 함수.

    Returns:
        Overpass 응답 JSON.
    """
    if cache_path.exists() and not refresh:
        loaded: dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8"))
        return loaded
    payload = fetcher(build_query())
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(cache_path)
    return payload


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """두 좌표 사이의 큰원 거리(m).

    Args:
        lat1: 첫 점 위도.
        lng1: 첫 점 경도.
        lat2: 둘째 점 위도.
        lng2: 둘째 점 경도.

    Returns:
        거리(m).
    """
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * _EARTH_R_M * math.asin(min(1.0, math.sqrt(a)))


def _perp_distance_m(p: Point, a: Point, b: Point, lat0: float) -> float:
    # 짧은 구간용 평면 근사 — 한 노선 안에서 위도 차이가 작다
    cos0 = math.cos(math.radians(lat0))
    px, py = p[1] * cos0 * _LNG_M_AT_EQUATOR, p[0] * _LAT_M
    ax, ay = a[1] * cos0 * _LNG_M_AT_EQUATOR, a[0] * _LAT_M
    bx, by = b[1] * cos0 * _LNG_M_AT_EQUATOR, b[0] * _LAT_M
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0.0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def simplify(points: Sequence[Point], epsilon_m: float = SIMPLIFY_M) -> list[Point]:
    """Douglas-Peucker 로 선을 줄인다. 양 끝점은 남는다.

    Args:
        points: (위도, 경도) 목록.
        epsilon_m: 허용 거리(m). 이보다 가까운 점은 뺀다.

    Returns:
        단순화한 (위도, 경도) 목록.
    """
    if len(points) <= 2:
        return list(points)
    lat0 = points[0][0]
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        worst_index, worst_dist = -1, -1.0
        for i in range(first + 1, last):
            dist = _perp_distance_m(points[i], points[first], points[last], lat0)
            if dist > worst_dist:
                worst_index, worst_dist = i, dist
        if worst_index >= 0 and worst_dist > epsilon_m:
            keep[worst_index] = True
            stack.append((first, worst_index))
            stack.append((worst_index, last))
    return [p for p, k in zip(points, keep, strict=True) if k]


def _round_point(p: Point) -> list[float]:
    return [round(p[1], COORD_DECIMALS), round(p[0], COORD_DECIMALS)]


def _most_common(values: Sequence[str]) -> str:
    # 가장 많이 나온 값. 같으면 사전순으로 앞선 것 (결정적)
    if not values:
        return ""
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return min(counts, key=lambda v: (-counts[v], v))


def _is_operating(tags: dict[str, str]) -> bool:
    return not any(key in tags for key in _NOT_OPERATING_KEYS)


def _is_included_route(tags: dict[str, str]) -> bool:
    # 지하철·경전철은 모두, route=train 은 수도권 전철 network 또는 공항철도 직통만
    route = tags.get("route", "")
    if route in ("subway", "light_rail"):
        return True
    if route == "train":
        network = tags.get("network", "")
        return network in _SEOUL_METRO_NETWORKS or tags.get("ref", "").strip() in _SEOUL_METRO_REFS
    return False


def _line_name(name: str) -> str:
    # "서울 지하철 7호선: 도봉산 → 석남" 처럼 방향·구간이 붙은 이름에서 노선 이름만 남긴다
    return name.split(":", 1)[0].strip()


def parse_lines(elements: Sequence[Element]) -> list[dict[str, Any]]:
    """운영 중 노선 관계를 호선(ref, 없으면 이름) 단위 Feature 로 합친다.

    OSM 은 방향·구간마다 관계를 따로 두므로 같은 호선의 관계를 한 Feature 로 모으고,
    같은 way 는 한 번만 쓴다. 승강장·정류 구간은 뺀다.

    Args:
        elements: Overpass 응답 elements.

    Returns:
        LineString 또는 MultiLineString Feature 목록. 호선 순으로 정렬.
    """
    segments_by_key: dict[str, dict[int, list[Point]]] = {}
    names_by_key: dict[str, list[str]] = {}
    colours_by_key: dict[str, list[str]] = {}
    has_ref: dict[str, bool] = {}
    relations = sorted((e for e in elements if e.get("type") == "relation"), key=lambda e: int(e["id"]))
    for relation in relations:
        tags: dict[str, str] = relation.get("tags", {})
        if not _is_operating(tags) or not _is_included_route(tags):
            continue
        name = _line_name(tags.get("name", ""))
        ref = tags.get("ref", "").strip()
        key = ref or name
        segments = segments_by_key.setdefault(key, {})
        names_by_key.setdefault(key, []).append(name)
        has_ref[key] = bool(ref)
        if tags.get("colour"):
            colours_by_key.setdefault(key, []).append(tags["colour"])
        for member in relation.get("members", []):
            role = str(member.get("role", ""))
            if member.get("type") != "way" or role.startswith(_STOP_ROLE_PREFIXES):
                continue
            member_geometry = member.get("geometry")
            if not member_geometry or len(member_geometry) < 2:
                continue
            way_id = int(member["ref"])
            if way_id in segments:
                continue
            segments[way_id] = [(float(g["lat"]), float(g["lon"])) for g in member_geometry]

    features: list[dict[str, Any]] = []
    for key in sorted(segments_by_key):
        parts: list[list[list[float]]] = []
        for way_id in sorted(segments_by_key[key]):
            line = simplify(segments_by_key[key][way_id], SIMPLIFY_M)
            if len(line) >= 2:
                parts.append([_round_point(p) for p in line])
        if not parts:
            continue
        geometry: dict[str, Any] = (
            {"type": "LineString", "coordinates": parts[0]}
            if len(parts) == 1
            else {"type": "MultiLineString", "coordinates": parts}
        )
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "name": _most_common(names_by_key[key]),
                    "ref": key if has_ref[key] else None,
                    "colour": _most_common(colours_by_key.get(key, [])) or None,
                },
                "geometry": geometry,
            }
        )
    return features


def _near_line(lat: float, lng: float, line_features: Sequence[dict[str, Any]]) -> bool:
    # 포함된 노선 선분 가운데 STATION_LINE_M 안에 드는 것이 있는지
    for feature in line_features:
        geometry = feature["geometry"]
        coords = geometry["coordinates"]
        parts = coords if geometry["type"] == "MultiLineString" else [coords]
        for part in parts:
            for a, b in zip(part, part[1:], strict=False):
                # 좌표는 [경도, 위도]
                if _perp_distance_m((lat, lng), (a[1], a[0]), (b[1], b[0]), lat) <= STATION_LINE_M:
                    return True
    return False


def parse_stations(
    elements: Sequence[Element], line_features: Sequence[dict[str, Any]] = ()
) -> list[dict[str, Any]]:
    """운영 역을 뽑아 같은 이름 150 m 안은 하나로 합친다.

    station=subway 역은 그대로 받는다. station=train 역(수도권 전철 등)은
    포함된 노선 150 m 안에 있을 때만 받는다 — KTX 전용 역을 빼기 위해서다.

    Args:
        elements: Overpass 응답 elements.
        line_features: parse_lines 가 낸 노선 Feature 목록.

    Returns:
        Point Feature 목록. 이름·위도·경도 순으로 정렬.
    """
    candidates: list[tuple[str, float, float]] = []
    for e in elements:
        if e.get("type") != "node" or "lat" not in e or "lon" not in e:
            continue
        tags: dict[str, str] = e.get("tags", {})
        if tags.get("station") not in ("subway", "train"):
            continue
        if tags.get("railway") != "station" and tags.get("public_transport") != "station":
            continue
        if tags["station"] == "train" and not _near_line(float(e["lat"]), float(e["lon"]), line_features):
            continue
        name = tags.get("name", "").strip()
        if not name:
            continue
        candidates.append((name, float(e["lat"]), float(e["lon"])))
    candidates.sort()

    kept: list[tuple[str, float, float]] = []
    for name, lat, lng in candidates:
        duplicate = any(
            k_name == name and haversine_m(k_lat, k_lng, lat, lng) <= STATION_DEDUPE_M
            for k_name, k_lat, k_lng in kept
        )
        if not duplicate:
            kept.append((name, lat, lng))

    return [
        {
            "type": "Feature",
            "properties": {"name": name, "kind": "station"},
            "geometry": {
                "type": "Point",
                "coordinates": [round(lng, COORD_DECIMALS), round(lat, COORD_DECIMALS)],
            },
        }
        for name, lat, lng in kept
    ]


def build_collection(elements: Sequence[Element]) -> dict[str, Any]:
    """노선과 역을 합쳐 FeatureCollection 을 만든다.

    Args:
        elements: Overpass 응답 elements.

    Returns:
        attribution 을 가진 FeatureCollection. 노선 다음에 역.
    """
    return {
        "type": "FeatureCollection",
        "attribution": ATTRIBUTION,
        "features": (lines := parse_lines(elements)) + parse_stations(elements, lines),
    }


def serialize(collection: dict[str, Any]) -> bytes:
    """같은 내용이면 같은 바이트가 나오도록 직렬화한다.

    Args:
        collection: FeatureCollection.

    Returns:
        UTF-8 바이트(끝 줄바꿈 포함).
    """
    text = json.dumps(collection, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (text + "\n").encode("utf-8")


def _iter_positions(geometry: dict[str, Any]) -> list[list[float]]:
    coords = geometry["coordinates"]
    if geometry["type"] == "Point":
        return [coords]
    if geometry["type"] == "LineString":
        return list(coords)
    return [p for part in coords for p in part]


def check_output(path: Path) -> list[str]:
    """커밋된 GeoJSON 을 점검한다 (스키마 · 출처 · 범위 · 크기 · 바이트 재현).

    Args:
        path: 점검할 파일.

    Returns:
        문제 목록. 비어 있으면 통과.
    """
    if not path.exists():
        return [f"파일이 없다: {path}"]
    raw = path.read_bytes()
    problems: list[str] = []
    if len(raw) > MAX_BYTES:
        problems.append(f"크기 초과: {len(raw)} > {MAX_BYTES}")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return [f"JSON 이 아니다: {exc}"]
    if data.get("type") != "FeatureCollection":
        problems.append("최상위 type 이 FeatureCollection 이 아니다")
    if data.get("attribution") != ATTRIBUTION:
        problems.append(f"attribution 이 다르다: {data.get('attribution')!r}")
    if serialize(data) != raw:
        problems.append("바이트 재현 실패 (정렬·직렬화가 다르다)")

    south, west, north, east = SANITY_BBOX
    routes = stations = 0
    for feature in data.get("features", []):
        geometry = feature.get("geometry", {})
        kind = geometry.get("type")
        if kind in ("LineString", "MultiLineString"):
            routes += 1
            if set(feature.get("properties", {})) != {"name", "ref", "colour"}:
                problems.append(f"노선 속성 키가 다르다: {feature.get('properties')}")
        elif kind == "Point":
            stations += 1
            props = feature.get("properties", {})
            if props.get("kind") != "station" or not props.get("name"):
                problems.append(f"역 속성이 잘못됐다: {props}")
        else:
            problems.append(f"알 수 없는 geometry: {kind}")
            continue
        for lng, lat in (tuple(p[:2]) for p in _iter_positions(geometry)):
            if not (south <= lat <= north and west <= lng <= east):
                problems.append(f"범위 밖 좌표: {lat},{lng}")
                break
    if routes == 0 or stations == 0:
        problems.append(f"노선 {routes} · 역 {stations} — 비어 있으면 안 된다")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    """OSM 운영 지하철을 받아 data/subway.geojson 을 쓰거나 점검한다.

    Args:
        argv: 명령행 인자. None 이면 sys.argv.

    Returns:
        종료 코드. 0 정상, 1 점검 실패.
    """
    parser = argparse.ArgumentParser(description="OSM 운영 지하철 노선 · 역 (F27)")
    parser.add_argument("--refresh", action="store_true", help="캐시를 무시하고 다시 받는다")
    parser.add_argument("--check", action="store_true", help="커밋된 출력만 점검한다")
    args = parser.parse_args(argv)

    if args.check:
        problems = check_output(OUTPUT_PATH)
        if problems:
            print("점검 실패:")
            for problem in problems:
                print(f"  - {problem}")
            return 1
        print(f"점검 통과: {OUTPUT_PATH} ({OUTPUT_PATH.stat().st_size} bytes)")
        return 0

    payload = load_or_fetch(CACHE_PATH, refresh=args.refresh, fetcher=fetch)
    collection = build_collection(payload["elements"])
    data = serialize(collection)
    if len(data) > MAX_BYTES:
        print(f"크기 초과: {len(data)} bytes > {MAX_BYTES}", file=sys.stderr)
        return 1
    OUTPUT_PATH.write_bytes(data)
    routes = sum(1 for f in collection["features"] if f["geometry"]["type"] != "Point")
    stations = len(collection["features"]) - routes
    print(f"노선 {routes} · 역 {stations} · {len(data)} bytes → {OUTPUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
