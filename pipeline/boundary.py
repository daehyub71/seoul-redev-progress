"""경계 자료(Record)를 범위 도형(Polygon)으로 고치고, 포함·넓이·중심·겹침·단순화를 계산하는 모듈.

좌표 규약: Record 의 고리는 EPSG:5174(미터), Polygon 의 고리는 WGS84 (lng, lat) 도 단위다.
넓이는 5174 미터 좌표로 잰다. 포함·중심·겹침·단순화는 WGS84 를 국소 평면(근사)으로 본다.
"""

from __future__ import annotations

import datetime
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from pipeline.proj import epsg5174_to_wgs84
from pipeline.shp import Record

Point = tuple[float, float]
Rings = tuple[tuple[Point, ...], ...]

SCOPE_SCLAS: Final = {
    "BZ101": "sintong",
    "BZ102": "redev",
    "BZ103": "redev",
    "BZ104": "rebuild",
    "BZ105": "rebuild",
    "BZ201": "moatown",
}
# 경계 자료의 추진 단계 코드 → 단계 (재개발·재건축 단계는 zones.STAGES 와 같은 이름)
PROPEL_STAGE: Final = {
    "PP0101": "selected",
    "PP0102": "selected",
    "PP0103": "planned",
    "PP0104": "on_hold",  # 신속통합기획
    "PP0201": "proposed",
    "PP0202": "proposed",
    "PP0203": "proposed",
    "PP0204": "designated",
    "PP0205": "committee",
    "PP0206": "association",
    "PP0207": "design_review",
    "PP0208": "project",
    "PP0209": "disposal",
    "PP0210": "construction",
    "PP0211": "completed",  # 재개발·재건축
    "PP0401": "planning",
    "PP0402": "selected",
    "PP0403": "notified",
    "PP0404": "planning",
    "PP0405": "planning",
    "PP0406": "notified",  # 모아타운
    # 다른 사업군의 코드가 붙은 경우 — 뜻을 확인한 것만 하나씩 적는다(2026-12-04, SPEC §1.2 v0.2.1).
    # 중곡2구역 역세권 장기전세주택 재개발사업: 유형은 재개발(도시정비형), 단계는 역세권 장기전세 「사전검토」
    # → 구역지정 전이므로 「입안 중」.
    "PP0802": "proposed",
}

# 소규모 정비(가로주택 · 자율주택 · 소규모재건축 · 소규모재개발). 대형 구역과 따로 다룬다(SPEC §소규모).
SMALL_SCLAS: Final = {
    "BZ202": "garo",
    "BZ203": "jayul",
    "BZ204": "small_rebuild",
    "BZ205": "small_redev",
}
# 소규모 정비 추진 단계 코드 → 단계(유형과 무관하게 한 표). 「완료」는 산출물에서 뺀다.
SMALL_PROPEL_STAGE: Final = {
    "PP0500": "prep",
    "PP0501": "association",
    "PP0502": "design_review",
    "PP0503": "project",
    "PP0504": "construction",
    "PP0505": "completed",
    "PP0601": "prep",
    "PP0602": "design_review",
    "PP0603": "project",
    "PP0604": "construction",
    "PP0605": "completed",
    "PP0701": "prep",
    "PP0702": "association",
    "PP0703": "design_review",
    "PP0704": "project",
    "PP0705": "construction",
    "PP0706": "completed",
}

_EARTH_R: Final = 6371008.8
_M_PER_DEG_LAT: Final = 110574.0
_M_PER_DEG_LNG_EQ: Final = 111320.0
_ROUND_COORD: Final = 7
_ROUND_SIMPLE: Final = 5


class BoundaryError(ValueError):
    """경계 자료를 해석할 수 없을 때 던지는 오류(알 수 없는 추진 단계 코드 등)."""


@dataclass(frozen=True)
class Polygon:
    """범위 도형 한 개.

    Attributes:
        pid: PRESENT_SN.
        name: DGM_NM.
        sgg_code: SIGNGU_SE (시군구 5자리).
        kind: SCOPE_SCLAS 값(sintong · redev · rebuild · moatown).
        sclas: SCLAS 코드(예 BZ103).
        propel: 추진 단계 코드(예 PP0206).
        stage: PROPEL_STAGE 값.
        created: 생성일 ISO 날짜(YYYY-MM-DD).
        area_m2: 5174 미터 좌표로 잰 넓이(구멍 뺀 값).
        rings: WGS84 (lng, lat) 고리들, 단순화 전, 소수 7자리.
        small_type: 소규모 정비면 SMALL_SCLAS 값(garo · jayul · small_rebuild · small_redev), 아니면 빈 값.
    """

    pid: str
    name: str
    sgg_code: str
    kind: str
    sclas: str
    propel: str
    stage: str
    created: str
    area_m2: float
    rings: Rings
    small_type: str = ""


def _ring_signed_area(ring: Sequence[Point]) -> float:
    """평면 좌표 고리의 부호 있는 넓이(신발끈 공식). 닫힘 여부와 무관하다."""
    pts = list(ring)
    if len(pts) < 3:
        return 0.0
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    total = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:], strict=False):
        total += x1 * y2 - x2 * y1
    return total / 2.0


def _planar_area(rings: Sequence[Sequence[Point]]) -> float:
    """평면 좌표 도형의 넓이. 가장 큰 고리와 방향이 같은 고리는 더하고, 반대 방향(구멍)은 뺀다.

    Args:
        rings: 평면 좌표(미터) 고리들.

    Returns:
        넓이(제곱미터).
    """
    areas = [_ring_signed_area(r) for r in rings]
    if not areas:
        return 0.0
    outer = max(areas, key=abs)
    if outer == 0.0:
        return 0.0
    outer_sign = 1.0 if outer > 0 else -1.0
    total = 0.0
    for a in areas:
        if a == 0.0:
            continue
        total += abs(a) if (a > 0) == (outer_sign > 0) else -abs(a)
    return abs(total)


def _to_local(ring: Sequence[Point], lng0: float, lat0: float) -> list[Point]:
    """WGS84 고리를 (lng0, lat0) 기준 국소 평면 미터 좌표로 바꾼다."""
    kx = _M_PER_DEG_LNG_EQ * math.cos(math.radians(lat0))
    return [((x - lng0) * kx, (y - lat0) * _M_PER_DEG_LAT) for x, y in ring]


def _from_local(pts: Sequence[Point], lng0: float, lat0: float) -> list[Point]:
    """국소 평면 미터 좌표를 WGS84 로 되돌린다(_to_local 의 역)."""
    kx = _M_PER_DEG_LNG_EQ * math.cos(math.radians(lat0))
    return [(lng0 + x / kx, lat0 + y / _M_PER_DEG_LAT) for x, y in pts]


def _bbox(rings: Sequence[Sequence[Point]]) -> tuple[float, float, float, float]:
    """고리들 전체의 (minx, miny, maxx, maxy)."""
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    return min(xs), min(ys), max(xs), max(ys)


def _inside(
    rings: Sequence[Sequence[Point]],
    bbox: tuple[float, float, float, float],
    lng: float,
    lat: float,
) -> bool:
    """짝-홀 규칙으로 점이 도형 안에 있는지 본다(모든 고리 합산 → 구멍 반영)."""
    minx, miny, maxx, maxy = bbox
    if not (minx <= lng <= maxx and miny <= lat <= maxy):
        return False
    inside = False
    for ring in rings:
        pts = list(ring)
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > lat) != (yj > lat) and lng < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
    return inside


def contains(rings: Sequence[Sequence[Point]], lng: float, lat: float) -> bool:
    """점이 도형(고리 목록) 안에 있는지 본다. 구멍 안이면 False.

    Args:
        rings: WGS84 (lng, lat) 고리들. 첫 고리는 바깥, 나머지는 구멍일 수 있다.
        lng: 경도.
        lat: 위도.

    Returns:
        안에 있으면 True.
    """
    if not rings:
        return False
    return _inside(rings, _bbox(rings), lng, lat)


def centroid(rings: Sequence[Sequence[Point]]) -> tuple[float, float]:
    """가장 넓은 고리의 면적 중심을 (lng, lat) 로 준다.

    Args:
        rings: WGS84 고리들.

    Returns:
        (lng, lat). 넓이가 0이면 꼭짓점 평균.

    Raises:
        BoundaryError: 고리가 없을 때.
    """
    candidates = [r for r in rings if len(r) > 0]
    if not candidates:
        raise BoundaryError("중심을 구할 고리가 없다")
    ring = max(candidates, key=lambda r: abs(_ring_signed_area(_to_local(r, *_mean(r)))))
    lng0, lat0 = _mean(ring)
    pts = _to_local(ring, lng0, lat0)
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    area2 = 0.0
    cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:], strict=False):
        cr = x1 * y2 - x2 * y1
        area2 += cr
        cx += (x1 + x2) * cr
        cy += (y1 + y2) * cr
    if abs(area2) < 1e-9:
        return lng0, lat0
    cx /= 3 * area2
    cy /= 3 * area2
    lng, lat = _from_local([(cx, cy)], lng0, lat0)[0]
    return lng, lat


def _mean(ring: Sequence[Point]) -> tuple[float, float]:
    """고리 꼭짓점의 평균 (lng, lat)."""
    n = len(ring)
    return sum(p[0] for p in ring) / n, sum(p[1] for p in ring) / n


def overlap_ratio(
    a_rings: Sequence[Sequence[Point]],
    b_rings: Sequence[Sequence[Point]],
    grid_m: float = 10.0,
) -> float:
    """두 도형의 겹침 비율 = 교집합 넓이 / 작은 쪽 넓이. 격자 표본으로 근사한다.

    두 도형의 bbox 교집합을 grid_m 격자로 나눠 셀 중심이 두 도형 모두에 드는 셀을 센다.

    Args:
        a_rings: WGS84 고리들.
        b_rings: WGS84 고리들.
        grid_m: 격자 간격(m). 작을수록 정확하고 느리다.

    Returns:
        0.0 ~ 1.0 의 비율. 어느 쪽이든 넓이가 0이면 0.0.
    """
    if not a_rings or not b_rings:
        return 0.0
    ba, bb = _bbox(a_rings), _bbox(b_rings)
    minx, miny = max(ba[0], bb[0]), max(ba[1], bb[1])
    maxx, maxy = min(ba[2], bb[2]), min(ba[3], bb[3])
    if minx >= maxx or miny >= maxy:
        return 0.0
    lat0 = (miny + maxy) / 2
    d_lat = grid_m / _M_PER_DEG_LAT
    d_lng = grid_m / (_M_PER_DEG_LNG_EQ * math.cos(math.radians(lat0)))
    hits = 0
    lat = miny + d_lat / 2
    while lat < maxy:
        lng = minx + d_lng / 2
        while lng < maxx:
            if _inside(a_rings, ba, lng, lat) and _inside(b_rings, bb, lng, lat):
                hits += 1
            lng += d_lng
        lat += d_lat
    inter = hits * grid_m * grid_m
    area_a = _area_wgs(a_rings)
    area_b = _area_wgs(b_rings)
    smaller = min(area_a, area_b)
    if smaller <= 0.0:
        return 0.0
    return min(1.0, inter / smaller)


def _area_wgs(rings: Sequence[Sequence[Point]]) -> float:
    """WGS84 고리들의 넓이(m²). 첫 고리 bbox 중심을 기준으로 국소 평면에 놓는다."""
    lng0, lat0 = _mean(rings[0]) if rings and rings[0] else (0.0, 0.0)
    local = [_to_local(r, lng0, lat0) for r in rings]
    return _planar_area(local)


def distance_m(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    """두 WGS84 점 사이의 대원 거리(m, haversine, R=6371008.8).

    Args:
        lng1: 첫 점 경도.
        lat1: 첫 점 위도.
        lng2: 둘째 점 경도.
        lat2: 둘째 점 위도.

    Returns:
        거리(m).
    """
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _EARTH_R * math.asin(min(1.0, math.sqrt(h)))


def _dp(points: list[Point], eps: float) -> list[Point]:
    """Douglas-Peucker 단순화(반복 구현). 양 끝점은 유지한다."""
    n = len(points)
    if n < 3:
        return points
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        x1, y1 = points[i]
        x2, y2 = points[j]
        dx, dy = x2 - x1, y2 - y1
        seg = math.hypot(dx, dy)
        best, best_k = -1.0, -1
        for k in range(i + 1, j):
            px, py = points[k]
            if seg == 0:
                d = math.hypot(px - x1, py - y1)
            else:
                d = abs(dy * px - dx * py + x2 * y1 - y2 * x1) / seg
            if d > best:
                best, best_k = d, k
        if best > eps and best_k >= 0:
            keep[best_k] = True
            stack.append((i, best_k))
            stack.append((best_k, j))
    return [p for p, k in zip(points, keep, strict=True) if k]


def simplify_rings(
    rings: Sequence[Sequence[Point]],
    tolerance_m: float = 5.0,
) -> tuple[tuple[Point, ...], ...]:
    """고리마다 Douglas-Peucker 로 단순화한다(국소 평면 근사, 허용 오차 m).

    고리가 4점 미만으로 줄면 그 고리는 원래 것을 쓴다. 결과는 소수 5자리로 반올림한다.
    입력이 닫힌 고리면 출력도 닫힌 고리다(양 끝점을 유지하므로).

    Args:
        rings: WGS84 (lng, lat) 고리들.
        tolerance_m: 허용 오차(m).

    Returns:
        단순화된 고리들.
    """
    out: list[tuple[Point, ...]] = []
    for ring in rings:
        if len(ring) < 4:
            out.append(tuple((round(x, _ROUND_SIMPLE), round(y, _ROUND_SIMPLE)) for x, y in ring))
            continue
        lng0, lat0 = _mean(ring)
        local = _to_local(ring, lng0, lat0)
        simp = _dp(local, tolerance_m)
        if len(simp) < 4:
            chosen = list(ring)
        else:
            chosen = _from_local(simp, lng0, lat0)
        out.append(tuple((round(x, _ROUND_SIMPLE), round(y, _ROUND_SIMPLE)) for x, y in chosen))
    return tuple(out)


def _iso_date(text: str) -> str:
    """YYYYMMDD 문자열을 YYYY-MM-DD 로 바꾼다. 빈 문자열은 빈 문자열."""
    if not text:
        return ""
    try:
        return datetime.datetime.strptime(text, "%Y%m%d").date().isoformat()
    except ValueError as exc:
        raise BoundaryError(f"날짜를 읽을 수 없다: {text!r}") from exc


def _is_empty(rec: Record) -> bool:
    """도형이 비어 있는지(고리가 없거나 점이 없는지)."""
    return not any(len(ring) > 0 for ring in rec.rings)


def select_scope(records: Sequence[Record]) -> list[Polygon]:
    """범위 SCLAS 도형만 골라 Polygon 으로 바꾼다. 빈 도형은 건너뛴다.

    Args:
        records: 경계 자료 레코드(EPSG:5174).

    Returns:
        범위 도형 목록(입력 순서 유지).

    Raises:
        BoundaryError: 추진 단계 코드가 표에 없거나 날짜가 잘못됐을 때.
    """
    polys: list[Polygon] = []
    for rec in records:
        sclas = rec.attrs.get("SCLAS_CL", "")
        kind = SCOPE_SCLAS.get(sclas)
        if kind is None or _is_empty(rec):
            continue
        propel = rec.attrs.get("PROPEL_CD", "")
        stage = PROPEL_STAGE.get(propel)
        if stage is None:
            pid = rec.attrs.get("PRESENT_SN")
            raise BoundaryError(f"알 수 없는 추진 단계 코드: {propel!r} (PRESENT_SN={pid})")
        polys.append(_make_polygon(rec, kind, sclas, propel, stage))
    return polys


def select_small(records: Sequence[Record]) -> list[Polygon]:
    """소규모 정비(BZ202~BZ205) 도형만 골라 Polygon 으로 바꾼다. 빈 도형은 건너뛴다.

    완료(PP0505 · PP0605 · PP0706)도 포함해 돌려준다. 산출물에서 뺄지는 호출하는 쪽이 정한다.

    Args:
        records: 경계 자료 레코드(EPSG:5174).

    Returns:
        소규모 도형 목록(입력 순서 유지). kind 는 "small", small_type 은 유형이다.

    Raises:
        BoundaryError: 추진 단계 코드가 소규모 표에 없을 때.
    """
    polys: list[Polygon] = []
    for rec in records:
        sclas = rec.attrs.get("SCLAS_CL", "")
        small_type = SMALL_SCLAS.get(sclas)
        if small_type is None or _is_empty(rec):
            continue
        propel = rec.attrs.get("PROPEL_CD", "")
        stage = SMALL_PROPEL_STAGE.get(propel)
        if stage is None:
            pid = rec.attrs.get("PRESENT_SN")
            raise BoundaryError(f"알 수 없는 소규모 추진 단계 코드: {propel!r} (PRESENT_SN={pid})")
        polys.append(_make_polygon(rec, "small", sclas, propel, stage, small_type))
    return polys


def _make_polygon(
    rec: Record, kind: str, sclas: str, propel: str, stage: str, small_type: str = ""
) -> Polygon:
    """경계 레코드 하나를 Polygon 으로 바꾼다(넓이는 5174, 고리는 WGS84 소수 7자리)."""
    rings_5174 = [[(x, y) for x, y in ring] for ring in rec.rings if ring]
    area = _planar_area(rings_5174)
    rings_wgs: list[tuple[Point, ...]] = []
    for ring in rings_5174:
        converted = []
        for x, y in ring:
            lng, lat = epsg5174_to_wgs84(x, y)
            converted.append((round(lng, _ROUND_COORD), round(lat, _ROUND_COORD)))
        rings_wgs.append(tuple(converted))
    return Polygon(
        pid=rec.attrs.get("PRESENT_SN", ""),
        name=rec.attrs.get("DGM_NM", ""),
        sgg_code=rec.attrs.get("SIGNGU_SE", ""),
        kind=kind,
        sclas=sclas,
        propel=propel,
        stage=stage,
        created=_iso_date(rec.attrs.get("CREATE_DAT", "")),
        area_m2=area,
        rings=tuple(rings_wgs),
        small_type=small_type,
    )


def scope_report(records: Sequence[Record]) -> dict[str, int]:
    """레코드를 종류별로 센다. 합은 len(records) 와 같다.

    키: sintong · redev · rebuild · moatown(범위 안, 빈 도형 제외),
    empty(모든 종류의 빈 도형), out_of_scope(빈 도형이 아닌 범위 밖).

    Args:
        records: 경계 자료 레코드.

    Returns:
        종류 → 개수.
    """
    report = {"sintong": 0, "redev": 0, "rebuild": 0, "moatown": 0, "empty": 0, "out_of_scope": 0}
    for rec in records:
        if _is_empty(rec):
            report["empty"] += 1
            continue
        kind = SCOPE_SCLAS.get(rec.attrs.get("SCLAS_CL", ""))
        if kind is None:
            report["out_of_scope"] += 1
        else:
            report[kind] += 1
    return report
