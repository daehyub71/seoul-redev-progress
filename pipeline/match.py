"""엑셀 구역(Zone)을 경계 도형(Polygon)에 맞추는 모듈.

맞춤은 구역마다 사다리(alias → name → lot → name_partial)를 위에서부터 한 번씩 본다.
같은 도형을 여러 구역이 원하면 alias 로 정해진 것만 남기고 나머지는 빼서 conflict 로 보고한다.
지오코더는 선택 사항이다. 주소 색인이 없으면 지번 좌표 없이 이름 단계만 돈다.
"""

from __future__ import annotations

import importlib
import os
import re
import sys
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from pipeline.boundary import Polygon, contains, overlap_ratio
from pipeline.zones import Lot, Zone, parse_lot

# 서울 자치구 시군구 코드 → 이름(25개). 11000 은 "서울시 전체"(자치구 모름)라 여기 없다.
SGG_CODES: Final[dict[str, str]] = {
    "11110": "종로구",
    "11140": "중구",
    "11170": "용산구",
    "11200": "성동구",
    "11215": "광진구",
    "11230": "동대문구",
    "11260": "중랑구",
    "11290": "성북구",
    "11305": "강북구",
    "11320": "도봉구",
    "11350": "노원구",
    "11380": "은평구",
    "11410": "서대문구",
    "11440": "마포구",
    "11470": "양천구",
    "11500": "강서구",
    "11530": "구로구",
    "11545": "금천구",
    "11560": "영등포구",
    "11590": "동작구",
    "11620": "관악구",
    "11650": "서초구",
    "11680": "강남구",
    "11710": "송파구",
    "11740": "강동구",
}
CITY_WIDE_SGG: Final = "11000"
TARGET_KINDS: Final = ("redev", "rebuild")
LINK_KINDS: Final = ("sintong", "moatown")
LINK_MIN_RATIO: Final = 0.1
SIDO_NAME: Final = "서울특별시"
# 주소 색인 코드는 옆 저장소(sudogwon-onbid)에 있다. 다른 위치면 환경 변수로 알려 준다.
ONBID_DIR: Final = Path(
    os.environ.get("SUDOGWON_ONBID_DIR", str(Path(__file__).resolve().parents[2] / "sudogwon-onbid"))
)
DEFAULT_INDEX_PATH: Final = Path.home() / ".cache" / "sudogwon-onbid" / "addr_index.sqlite"

_DASHES: Final = "‐‑‒–—―−－"
_DOTS: Final = "·・･‧∙•ㆍ．.,/"
_BRACKETS_RE: Final = re.compile(r"[()\[\]{}<>]")
_DROP_WORDS: Final = ("구역", "일대", "번지")
_SPACE_RE: Final = re.compile(r"\s+")


@dataclass(frozen=True)
class Point:
    """지오코딩 결과 한 점.

    Attributes:
        lng: 경도.
        lat: 위도.
        geo: "building"(건물 좌표) 또는 "dong_center"(동 중심).
    """

    lng: float
    lat: float
    geo: str


Geocoder = Callable[[str, Lot], Point | None]


@dataclass(frozen=True)
class MatchResult:
    """맞춤 결과.

    Attributes:
        pid_by_code: 엑셀 code → 경계 pid.
        method_by_code: 엑셀 code → "alias" | "name" | "lot" | "name_partial".
        point_by_code: 엑셀 code → 지오코딩 점(있으면).
        unmatched: 맞추지 못한 구역 {code, sgg, name, reason}.
        conflicts: 한 도형을 여러 구역이 원한 경우 {pid, name, codes}.
    """

    pid_by_code: dict[int, str]
    method_by_code: dict[int, str]
    point_by_code: dict[int, Point]
    unmatched: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)


def norm_name(text: str) -> str:
    """구역 이름을 비교용으로 정규화한다.

    NFKC → 대시·구분점을 "-" 로 → 괄호 문자만 지움 → "구역"·"일대"·"번지" 지움 → 공백 지움.

    Args:
        text: 원래 이름.

    Returns:
        정규화된 이름. 예: "홍제3(재촉)" → "홍제3재촉".
    """
    out = unicodedata.normalize("NFKC", text)
    for ch in _DASHES + _DOTS:
        out = out.replace(ch, "-")
    out = _BRACKETS_RE.sub("", out)
    for word in _DROP_WORDS:
        out = out.replace(word, "")
    return _SPACE_RE.sub("", out)


def dong_variants(dong: str) -> list[str]:
    """지번의 동 이름과, 행정동 표기면 법정동 이름을 차례로 돌려준다.

    엑셀 지번에 행정동("독산2동", "면목5동")이 적힌 경우가 있어 숫자를 뗀 법정동("독산동")도 찾는다.

    Args:
        dong: 지번에서 읽은 동 이름.

    Returns:
        찾아볼 동 이름 목록(원래 이름이 먼저).
    """
    legal = re.sub(r"\d+동$", "동", dong)
    return [dong] if legal == dong else [dong, legal]


def make_geocoder(index_path: Path | None = None) -> tuple[Geocoder | None, str | None]:
    """주소 색인으로 (자치구, 지번) → 좌표 함수를 만든다.

    건물 좌표를 먼저 찾고, 없으면 같은 이름 동의 중심을 쓴다. 색인 파일이 없거나
    sudogwon-onbid 모듈을 불러오지 못하면 (None, None).

    Args:
        index_path: 색인 파일 경로. None 이면 기본 경로.

    Returns:
        (지오코더, 색인 기준 달 YYYY-MM).
    """
    path = DEFAULT_INDEX_PATH if index_path is None else index_path
    if not path.is_file():
        return None, None
    if str(ONBID_DIR) not in sys.path:
        sys.path.insert(0, str(ONBID_DIR))
    try:
        addr_mod = importlib.import_module("feed.addr_index")
        coords_mod = importlib.import_module("feed.coords")
    except ImportError:
        return None, None
    index: Any = addr_mod.AddrIndex(path)
    to_wgs: Callable[[float, float], tuple[float, float]] = coords_mod.utmk_to_wgs84

    def geocode(sgg: str, lot: Lot) -> Point | None:
        names = dong_variants(lot.dong)
        for name in names:
            for code in index.codes_for(SIDO_NAME, sgg, name):
                xy = index.lot_building(code, lot.san, lot.bon, lot.bu)
                if xy is not None:
                    lng, lat = to_wgs(float(xy[0]), float(xy[1]))
                    return Point(lng, lat, "building")
        for name in names:
            center = index.emd_name_center(SIDO_NAME, sgg, name)
            if center is not None:
                lng, lat = to_wgs(float(center[0]), float(center[1]))
                return Point(lng, lat, "dong_center")
        return None

    return geocode, str(index.month())


def _sgg_ok(poly: Polygon, zone_sgg: str) -> bool:
    """도형의 자치구가 구역의 자치구와 맞는지(11000 도형은 일단 통과 — 호출부가 좌표로 거른다)."""
    return poly.sgg_code == CITY_WIDE_SGG or SGG_CODES.get(poly.sgg_code) == zone_sgg


def _related(a: str, b: str) -> bool:
    """두 정규화 이름이 포함관계(같음 포함)이고 둘 다 2자 이상인지."""
    if len(a) < 2 or len(b) < 2:
        return False
    return a in b or b in a


def _building_point(point: Point | None) -> Point | None:
    """건물 좌표만 돌려준다(동 중심은 포함 판정에 쓰지 않는다)."""
    return point if point is not None and point.geo == "building" else None


def _covers(poly: Polygon, point: Point) -> bool:
    """점이 도형 안에 있는지."""
    return contains(poly.rings, point.lng, point.lat)


def _match_one(
    zone: Zone,
    pool: Sequence[Polygon],
    all_names: Sequence[tuple[int, str]],
    building: Point | None,
) -> tuple[str | None, str | None, bool]:
    """구역 하나를 name → lot → name_partial 순으로 맞춘다(alias 는 호출부에서 처리).

    Args:
        zone: 엑셀 구역.
        pool: 자치구가 맞는(또는 11000) 맞춤 대상 도형.
        all_names: 모든 엑셀 구역의 (code, 정규화 이름).
        building: 지번 건물 좌표(없으면 None).

    Returns:
        (pid 또는 None, method 또는 None, 여러 후보가 나온 단계가 있었는지).
    """
    zname = norm_name(zone.name)
    ambiguous = False

    # 2. name — 11000 도형은 건물 좌표가 있어야 한다.
    if zname:
        exact = [
            p
            for p in pool
            if norm_name(p.name) == zname
            and (p.sgg_code != CITY_WIDE_SGG or (building is not None and _covers(p, building)))
        ]
        if len(exact) == 1:
            return exact[0].pid, "name", ambiguous
        if len(exact) > 1:
            ambiguous = True

    # 3. lot — 건물 좌표가 드는 도형이 정확히 하나.
    if building is not None:
        hits = [p for p in pool if _covers(p, building)]
        if len(hits) == 1:
            return hits[0].pid, "lot", ambiguous
        if len(hits) > 1:
            ambiguous = True

    # 4. name_partial — 포함관계, 다른 구역이 같은 이름 관계를 갖지 않을 것, 좌표가 있으면 안이어야.
    if len(zname) >= 2:
        partial: list[Polygon] = []
        for p in pool:
            pname = norm_name(p.name)
            if not _related(zname, pname):
                continue
            if p.sgg_code == CITY_WIDE_SGG or building is not None:
                # 11000 도형은 좌표가 반드시 있어야 하고, 좌표가 있으면 항상 그 안이어야 한다.
                if building is None or not _covers(p, building):
                    continue
            if any(code != zone.code and _related(other, pname) for code, other in all_names):
                continue
            partial.append(p)
        if len(partial) == 1:
            return partial[0].pid, "name_partial", ambiguous
        if len(partial) > 1:
            ambiguous = True

    return None, None, ambiguous


def match_zones(
    zones: Sequence[Zone],
    polygons: Sequence[Polygon],
    aliases: Mapping[str, str | None],
    geocoder: Geocoder | None,
) -> MatchResult:
    """엑셀 구역을 경계 도형에 맞춘다. 결과는 code·pid 순으로 결정적이다.

    Args:
        zones: 엑셀 구역 목록.
        polygons: 범위 도형 목록(kind 가 redev · rebuild 인 것만 맞춤 대상).
        aliases: 엑셀 code 문자열 → pid(또는 None: 경계 없음).
        geocoder: 지오코더. None 이면 좌표 없이 맞춘다.

    Returns:
        MatchResult.

    Raises:
        ValueError: alias 의 pid 가 경계 도형에 없을 때.
    """
    targets = [p for p in polygons if p.kind in TARGET_KINDS]
    pids = {p.pid for p in polygons}
    all_names = [(z.code, norm_name(z.name)) for z in zones]
    pid_by_code: dict[int, str] = {}
    method_by_code: dict[int, str] = {}
    point_by_code: dict[int, Point] = {}
    unmatched: list[dict[str, Any]] = []

    def fail(zone: Zone, reason: str) -> None:
        unmatched.append({"code": zone.code, "sgg": zone.sgg, "name": zone.name, "reason": reason})

    for zone in sorted(zones, key=lambda z: z.code):
        lot = parse_lot(zone.lot_text) if geocoder is not None else None
        point = geocoder(zone.sgg, lot) if geocoder is not None and lot is not None else None
        if point is not None:
            point_by_code[zone.code] = point

        key = str(zone.code)
        if key in aliases:
            pid = aliases[key]
            if pid is None:
                fail(zone, "alias_none")
            else:
                if pid not in pids:
                    raise ValueError(f"alias 의 pid 가 경계 자료에 없다: code {zone.code} → {pid!r}")
                pid_by_code[zone.code] = pid
                method_by_code[zone.code] = "alias"
            continue

        pool = [p for p in targets if _sgg_ok(p, zone.sgg)]
        pid, method, ambiguous = _match_one(zone, pool, all_names, _building_point(point))
        if pid is not None and method is not None:
            pid_by_code[zone.code] = pid
            method_by_code[zone.code] = method
        else:
            fail(zone, "ambiguous" if ambiguous else "no_candidate")

    # 같은 도형을 여러 구역이 가져가면 alias 로 정해진 것만 남긴다.
    claims: dict[str, list[int]] = {}
    for code, pid in pid_by_code.items():
        claims.setdefault(pid, []).append(code)
    names = {p.pid: p.name for p in polygons}
    conflicts: list[dict[str, Any]] = []
    by_code = {z.code: z for z in zones}
    for pid in sorted(claims):
        codes = sorted(claims[pid])
        if len(codes) < 2:
            continue
        conflicts.append({"pid": pid, "name": names[pid], "codes": codes})
        for code in codes:
            if method_by_code[code] != "alias":
                del pid_by_code[code]
                del method_by_code[code]
                fail(by_code[code], "conflict")

    unmatched.sort(key=lambda u: (u["code"], u["reason"]))
    conflicts.sort(key=lambda c: c["pid"])
    return MatchResult(
        pid_by_code=dict(sorted(pid_by_code.items())),
        method_by_code=dict(sorted(method_by_code.items())),
        point_by_code=dict(sorted(point_by_code.items())),
        unmatched=unmatched,
        conflicts=conflicts,
    )


def _bbox_overlaps(a: Polygon, b: Polygon) -> bool:
    """두 도형의 bbox 가 겹치는지(경계 접촉 포함 아님)."""
    a_xs = [p[0] for r in a.rings for p in r]
    a_ys = [p[1] for r in a.rings for p in r]
    b_xs = [p[0] for r in b.rings for p in r]
    b_ys = [p[1] for r in b.rings for p in r]
    return min(a_xs) < max(b_xs) and min(b_xs) < max(a_xs) and min(a_ys) < max(b_ys) and min(b_ys) < max(a_ys)


def link_overlaps(polygons: Sequence[Polygon], threshold: float) -> list[dict[str, Any]]:
    """신통·모아타운 도형과 재개발·재건축 도형의 겹침을 구한다(비율 0.1 이상인 쌍).

    Args:
        polygons: 범위 도형 목록.
        threshold: 연결로 볼 겹침 비율 기준.

    Returns:
        {pid, kind, other_pid, ratio, linked} 목록, pid · other_pid 순 정렬.
    """
    anchors = [p for p in polygons if p.kind in LINK_KINDS]
    targets = [p for p in polygons if p.kind in TARGET_KINDS]
    rows: list[dict[str, Any]] = []
    for a in anchors:
        for b in targets:
            if not _bbox_overlaps(a, b):
                continue
            ratio = round(overlap_ratio(a.rings, b.rings), 3)
            if ratio < LINK_MIN_RATIO:
                continue
            rows.append(
                {
                    "pid": a.pid,
                    "kind": a.kind,
                    "other_pid": b.pid,
                    "ratio": ratio,
                    "linked": ratio >= threshold,
                }
            )
    rows.sort(key=lambda r: (r["pid"], r["other_pid"]))
    return rows


__all__ = [
    "SGG_CODES",
    "Geocoder",
    "MatchResult",
    "Point",
    "link_overlaps",
    "make_geocoder",
    "match_zones",
    "norm_name",
]
