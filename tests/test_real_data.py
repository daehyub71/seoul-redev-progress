"""실제 추진현황 엑셀로 하는 통합 테스트. 원본 파일이 없으면 건너뛴다(저장소에 원본을 두지 않는다)."""

from __future__ import annotations

import datetime
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from pipeline.boundary import centroid, contains, scope_report, select_scope, simplify_rings
from pipeline.match import SGG_CODES
from pipeline.shp import load_bundle
from pipeline.xlsx import read_sheet
from pipeline.zones import Zone, dump_json, parse_as_of, parse_lot, parse_zones, zones_document

RAW_XLSX = Path.home() / ".cache" / "seoul-redev-progress" / "raw" / "redev_status_202606.xlsx"


@pytest.fixture(scope="module")
def zones() -> list[Zone]:
    if not RAW_XLSX.exists():
        pytest.skip(f"원본 없음: {RAW_XLSX}")
    return parse_zones(read_sheet(RAW_XLSX))


def test_real_zone_count_and_as_of(zones: list[Zone]) -> None:
    assert len(zones) == 496
    assert parse_as_of(read_sheet(RAW_XLSX).name) == datetime.date(2026, 6, 30)


def test_real_stage_counts(zones: list[Zone]) -> None:
    counts = Counter(z.stage for z in zones)
    assert counts == {
        "association": 124,
        "disposal": 75,
        "committee": 73,
        "project": 66,
        "construction": 62,
        "designated": 52,
        "design_review": 44,
    }


def test_real_kind_and_flags(zones: list[Zone]) -> None:
    kinds = Counter(z.kind for z in zones)
    assert kinds == {"redev": 302, "rebuild": 194}
    assert sum(1 for z in zones if z.public) == 35
    assert sum(1 for z in zones if z.promo) == 99


def test_real_known_zone_jongno(zones: list[Zone]) -> None:
    zone = next(z for z in zones if z.code == 1460)
    assert zone.sgg == "종로구"
    assert zone.name == "수송1-2"
    assert zone.stage == "design_review"
    assert zone.dates["zone_first"] == "2010-12-30"


def test_real_known_zone_hongje4(zones: list[Zone]) -> None:
    zone = next(z for z in zones if z.name == "홍제4" and z.sgg == "서대문구")
    assert zone.stage == "committee"
    assert zone.dates["zone_first"] == "2025-12-26"
    assert zone.dates["committee"] == "2025-12-19"
    assert zone.lot_text == "홍제동267-1"


def test_real_lot_parse_coverage(zones: list[Zone]) -> None:
    parsed = sum(1 for z in zones if parse_lot(z.lot_text) is not None)
    assert parsed >= 490


def test_real_dump_json_is_byte_stable(zones: list[Zone]) -> None:
    as_of = parse_as_of(read_sheet(RAW_XLSX).name)
    first = dump_json(zones_document(zones, as_of, RAW_XLSX.name))
    second = dump_json(zones_document(zones, as_of, RAW_XLSX.name))
    assert first == second


# ---------------------------------------------------------------- 서울플랜+ 경계 자료 (T2 통합)

BOUNDARY_ZIP = Path.home() / ".cache" / "seoul-redev-progress" / "raw" / "boundary_20260910.zip"
ZONES_JSON = Path(__file__).resolve().parent.parent / "data" / "zones_status.json"
ONBID_DIR = Path("/Users/sunchulkim/youtube_src/sudogwon-onbid")
ADDR_INDEX = Path.home() / ".cache" / "sudogwon-onbid" / "addr_index.sqlite"
# 다른 사업군 코드(PP0802 역세권 장기전세 사전검토)가 붙은 재개발 도형 — 표에 「입안 중」으로 명시했다.
CROSS_FAMILY_PID: str = "11215UQ120PS202609020004"


@pytest.fixture(scope="module")
def boundary_records() -> list:
    if not BOUNDARY_ZIP.exists():
        pytest.skip(f"원본 없음: {BOUNDARY_ZIP}")
    records, _book, _prj = load_bundle(BOUNDARY_ZIP)
    return records


@pytest.fixture(scope="module")
def scope_polygons(boundary_records: list) -> list:
    return select_scope(boundary_records)


def test_real_boundary_record_and_scope_counts(boundary_records: list) -> None:
    assert len(boundary_records) == 2776
    report = scope_report(boundary_records)
    assert report["sintong"] == 231
    assert report["redev"] == 297
    assert report["rebuild"] == 198
    assert report["moatown"] == 107
    assert report["sintong"] + report["redev"] + report["rebuild"] + report["moatown"] == 833


def test_real_scope_cross_family_code_is_proposed(scope_polygons: list) -> None:
    """다른 사업군 코드가 붙은 도형도 명시한 단계로 실린다."""
    found = [p for p in scope_polygons if p.pid == CROSS_FAMILY_PID]
    assert len(found) == 1 and found[0].propel == "PP0802" and found[0].stage == "proposed"


def test_real_scope_polygons_centers_inside_seoul(scope_polygons: list) -> None:
    assert len(scope_polygons) == 833
    for poly in scope_polygons:
        lng, lat = centroid(poly.rings)
        assert 37.4 <= lat <= 37.7, poly.pid
        assert 126.76 <= lng <= 127.19, poly.pid


def test_real_geojson_size_after_simplify(scope_polygons: list) -> None:
    features = []
    for poly in scope_polygons:
        rings = simplify_rings(poly.rings, tolerance_m=5.0)
        features.append(
            {
                "type": "Feature",
                "properties": {"pid": poly.pid, "kind": poly.kind, "stage": poly.stage},
                "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in r] for r in rings]},
            }
        )
    collection = {"type": "FeatureCollection", "features": features}
    text = json.dumps(collection, ensure_ascii=False, separators=(",", ":"))
    assert len(text.encode("utf-8")) <= 600_000


def test_real_zone_lots_fall_inside_boundary_polygons(scope_polygons: list) -> None:
    """교차 검사: 구역 지번을 주소 색인으로 좌표화해 같은 이름 도형 안에 드는 비율 ≥ 0.90.

    M0 실측은 310건 중 292건(94.2%). 크게 다르면 테스트를 고치지 말고 보고한다.
    """
    from pipeline.zones import parse_lot

    if not ADDR_INDEX.exists():
        pytest.skip(f"주소 색인 없음: {ADDR_INDEX}")
    sys.path.insert(0, str(ONBID_DIR))
    try:
        from feed.addr_index import DEFAULT_INDEX_PATH, AddrIndex
        from feed.coords import utmk_to_wgs84
    except ImportError as exc:
        pytest.skip(f"sudogwon-onbid 모듈 없음: {exc}")

    zones = json.loads(ZONES_JSON.read_text(encoding="utf-8"))["zones"]
    by_key: dict[tuple[str, str], list] = {}
    for poly in scope_polygons:
        if poly.kind in ("redev", "rebuild"):
            by_key.setdefault((SGG_CODES[poly.sgg_code], poly.name), []).append(poly)

    resolved = inside = 0
    with AddrIndex(DEFAULT_INDEX_PATH) as index:
        for zone in zones:
            if zone["kind"] not in ("redev", "rebuild"):
                continue
            cands = by_key.get((zone["sgg"], zone["name"]), [])
            if len(cands) != 1:
                continue
            lot = parse_lot(zone["lot_text"])
            if lot is None:
                continue
            xy = None
            for code in index.codes_for("서울특별시", zone["sgg"], lot.dong):
                xy = index.lot_building(code, lot.san, lot.bon, lot.bu)
                if xy is not None:
                    break
            if xy is None:
                continue
            lng, lat = utmk_to_wgs84(*xy)
            resolved += 1
            inside += int(contains(cands[0].rings, lng, lat))

    assert resolved >= 250
    assert inside / resolved >= 0.90


# ---------------------------------------------------------------- T2-6 빌드 통합 (원본 없으면 건너뜀)

BUILD_OUT = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> dict[str, object]:
    """빌드를 임시 폴더에 한 번 돌리고 결과 문서를 돌려준다."""
    if not BOUNDARY_ZIP.exists() or not RAW_XLSX.exists():
        pytest.skip("원본 캐시 없음")
    from pipeline.build import build_outputs

    out = build_outputs(RAW_XLSX.parent, 0.5)
    return {"outputs": out, "dir": tmp_path_factory.mktemp("build")}


def test_real_build_has_all_496_excel_zones(built: dict[str, object]) -> None:
    from pipeline.build import Outputs

    out = built["outputs"]
    assert isinstance(out, Outputs)
    excel = [d for d in out.zones_doc["zones"] if d["source"] == "status"]
    removed = out.report["verify"]["completed_confirmed"]
    assert len(excel) + len(removed) == 496
    assert {d["id"] for d in excel} == {f"x{d['id'][1:]}" for d in excel}


def test_real_build_match_counts(built: dict[str, object]) -> None:
    from pipeline.build import Outputs

    out = built["outputs"]
    assert isinstance(out, Outputs)
    counts = out.report["counts"]
    print("\n맞춤 method:", counts["matched"], "unmatched:", counts["unmatched"])
    print("conflicts:", counts["conflicts"], "geo:", counts["geo"])
    assert counts["matched_total"] >= 440
    assert counts["conflicts"] >= 0


def test_real_build_known_zone_hongje4(built: dict[str, object]) -> None:
    from pipeline.build import Outputs

    out = built["outputs"]
    assert isinstance(out, Outputs)
    zone = next(d for d in out.zones_doc["zones"] if d["id"] == "x2439")
    assert zone["pid"] == "11410UQ120PS202605210002"
    assert zone["stage"] == "committee"


def test_real_build_sintong_9_81_is_not_hongje4(built: dict[str, object]) -> None:
    from pipeline.build import Outputs

    out = built["outputs"]
    assert isinstance(out, Outputs)
    sintong_pid = "11000UQ120PS202502050006"
    for d in out.zones_doc["zones"]:
        if d.get("pid") == sintong_pid:
            assert d["id"] != "x2439"


def test_real_build_excluded_completed_is_ten(built: dict[str, object]) -> None:
    from pipeline.build import Outputs

    out = built["outputs"]
    assert isinstance(out, Outputs)
    assert len(out.report["excluded_completed"]) == 10
    assert out.report["counts"]["excluded_completed"] == 10


def test_real_build_is_byte_stable(built: dict[str, object]) -> None:
    from pipeline.build import Outputs, build_outputs

    out = built["outputs"]
    assert isinstance(out, Outputs)
    again = build_outputs(RAW_XLSX.parent, 0.5)
    assert again.zones_text == out.zones_text
    assert again.geojson_text == out.geojson_text
    assert again.report_text == out.report_text


def test_real_build_check_passes_on_data_dir() -> None:
    from pipeline.build import build_outputs, check_outputs

    if not BOUNDARY_ZIP.exists() or not RAW_XLSX.exists():
        pytest.skip("원본 캐시 없음")
    outputs = build_outputs(RAW_XLSX.parent, 0.5)
    assert check_outputs(outputs, BUILD_OUT) == []


def test_real_build_main_writes_twice_identical(tmp_path: Path) -> None:
    from pipeline.build import main

    if not BOUNDARY_ZIP.exists() or not RAW_XLSX.exists():
        pytest.skip("원본 캐시 없음")
    args = ["--cache", str(RAW_XLSX.parent), "--out", str(tmp_path)]
    assert main(args) == 0
    names = ("zones.json", "zones.geojson", "build_report.json")
    first = {n: (tmp_path / n).read_bytes() for n in names}
    assert main(args) == 0
    assert {n: (tmp_path / n).read_bytes() for n in names} == first
    assert main([*args, "--check"]) == 0  # 방금 쓴 폴더와 같은 내용이면 검사 통과


def test_real_build_sintong_merged_into_partner(built: dict[str, object]) -> None:
    """F5: 재개발 · 재건축과 겹치는 신통 도형은 따로 싣지 않고 상대 구역의 sintong 표식이 된다."""
    from pipeline.build import Outputs

    out = built["outputs"]
    assert isinstance(out, Outputs)
    docs = out.zones_doc["zones"]
    by_id = {d["id"]: d for d in docs}
    merged = out.report["merged_sintong"]
    counts = out.report["counts"]
    alias_sintong = sum(
        1
        for d in docs
        if d["source"] == "status"
        and d["match"] == "alias"
        and any(e["pid"] == d["pid"] for e in d["sintong"])
    )
    # 신통 231 = 경계만 + 합침 + 엑셀 구역에 직접 맞춤
    assert counts["boundary_only"]["sintong"] + len(merged) + alias_sintong == 231
    assert len(merged) >= 120
    for m in merged:
        assert f"b{m['pid']}" not in by_id
        for into in m["into"]:
            assert m["pid"] in {e["pid"] for e in by_id[into]["sintong"]}
    # 홍제4 는 같은 이름 신통 도형과 합쳐지고, 홍제동 9-81 신통과는 섞이지 않는다
    assert [e["pid"] for e in by_id["x2439"]["sintong"]] == ["11000UQ120PS202407010943"]


def test_real_build_main_stops_without_geocoder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """주소 색인을 못 읽으면 결과가 조용히 달라지지 않게 멈춘다(--allow-no-geocoder 로만 진행)."""
    if not BOUNDARY_ZIP.exists() or not RAW_XLSX.exists():
        pytest.skip("원본 캐시 없음")
    import pipeline.build as build

    monkeypatch.setattr(build, "make_geocoder", lambda *a, **k: (None, None))
    assert build.main(["--out", str(tmp_path)]) == 2
    assert not (tmp_path / "zones.json").exists()
    assert build.main(["--out", str(tmp_path), "--allow-no-geocoder"]) == 0


# ---- T3: 소식 · 영상 파일럿 원문 (research/*-pilot-2026-12-04.*, 저장소에 들어 있다) ----

PILOT_NEWS = Path(__file__).resolve().parent.parent / "research" / "news-pilot-2026-12-04.md"
PILOT_YOUTUBE = Path(__file__).resolve().parent.parent / "research" / "youtube-pilot-2026-12-04.json"
DATA_ZONES = Path(__file__).resolve().parent.parent / "data" / "zones.json"


@pytest.fixture(scope="module")
def pilot_zones() -> list[dict[str, object]]:
    if not DATA_ZONES.exists() or not PILOT_NEWS.exists():
        pytest.skip("데이터 또는 파일럿 원문 없음")
    doc = json.loads(DATA_ZONES.read_text(encoding="utf-8"))
    return list(doc["zones"])


@pytest.fixture(scope="module")
def pilot_leads() -> list[object]:
    from pipeline.items import parse_news_markdown

    if not PILOT_NEWS.exists():
        pytest.skip(f"파일럿 원문 없음: {PILOT_NEWS}")
    return list(parse_news_markdown(PILOT_NEWS.read_text(encoding="utf-8"), PILOT_NEWS.name))


def test_pilot_news_reads_at_least_25_leads(pilot_leads: list[object]) -> None:
    assert len(pilot_leads) >= 25


def test_pilot_key_leads_resolve_to_one_zone(
    pilot_leads: list[object], pilot_zones: list[dict[str, object]]
) -> None:
    from pipeline.items import resolve_zone

    wanted = {
        "하월곡1구역": "하월곡1",
        "북아현4재정비촉진구역": "북아현4",
        "홍제3구역": "홍제3",
        "불광미성아파트": "불광미성",
    }
    for prefix, label in wanted.items():
        lead = next(lead for lead in pilot_leads if lead.zone_name.startswith(prefix))  # type: ignore[attr-defined]
        zid = resolve_zone(lead.zone_name, lead.sgg, pilot_zones)  # type: ignore[attr-defined]
        print(f"{label} -> {zid}")
        assert zid is not None, label


def test_pilot_hongje4_sintong_name_does_not_resolve_to_x2439(
    pilot_leads: list[object], pilot_zones: list[dict[str, object]]
) -> None:
    from pipeline.items import resolve_zone

    lead = next(lead for lead in pilot_leads if lead.zone_name.startswith("홍제동 9-81"))  # type: ignore[attr-defined]
    assert resolve_zone(lead.zone_name, lead.sgg, pilot_zones) != "x2439"  # type: ignore[attr-defined]


def test_pilot_hongje4_name_resolves_to_x2439(
    pilot_leads: list[object], pilot_zones: list[dict[str, object]]
) -> None:
    from pipeline.items import resolve_zone

    lead = next(lead for lead in pilot_leads if lead.zone_name.startswith("홍제4구역"))  # type: ignore[attr-defined]
    assert resolve_zone(lead.zone_name, lead.sgg, pilot_zones) == "x2439"  # type: ignore[attr-defined]


def test_pilot_hongje_video_not_attached_to_x2439(pilot_zones: list[dict[str, object]]) -> None:
    from pipeline.items import video_zone

    if not PILOT_YOUTUBE.exists():
        pytest.skip("파일럿 영상 원문 없음")
    doc = json.loads(PILOT_YOUTUBE.read_text(encoding="utf-8"))
    target = "홍제동 신통기획 재개발｜2,520세대 30층인데 아직 시작 전?"
    videos = [
        v for result in doc["results"].values() for v in result.get("videos", []) if v["title"] == target
    ]
    assert videos, "파일럿 영상이 바뀌었다"
    assert video_zone(videos[0]["title"], videos[0].get("description", ""), pilot_zones) != "x2439"


def test_pilot_jaegebal_link_is_rejected_as_domain() -> None:
    from pipeline.items import host_allowed

    assert host_allowed("https://jaegebal.com/gnotices/seoul-gs-2026-644") is False
