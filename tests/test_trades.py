"""pipeline.trades 테스트: 페이지 넘김 · 오류 응답 · 캐시 · 행 읽기 · 구역 요약 · 키 읽기.

가짜 transport · 가짜 지오코더 · 손으로 만든 정사각형 도형만 쓴다. 네트워크와 실제 키는 쓰지 않는다.
"""

from __future__ import annotations

import datetime
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from pipeline.trades import (
    PAGE,
    SyncReport,
    Trade,
    TradesError,
    fetch_year_gu,
    load_key,
    parse_row,
    summarize,
    sync,
)

TODAY = datetime.date(2026, 12, 4)
CODE = "1147010100"  # 양천구 신정동 법정동 코드(시군구 5 + 읍면동 5)
KEY = "SECRETKEY123"


def _row(**over: Any) -> dict[str, Any]:
    """공개 표본과 같은 모양의 실거래 행 한 건. 덮어쓸 칸만 넘긴다."""
    row: dict[str, Any] = {
        "RCPT_YR": "2026",
        "CGG_CD": "11470",
        "CGG_NM": "양천구",
        "STDG_CD": "10100",
        "STDG_NM": "신정동",
        "LOTNO_SE": "1",
        "LOTNO_SE_NM": "대지",
        "MNO": "1012",
        "SNO": "0022",
        "BLDG_NM": "세광주택",
        "CTRT_DAY": "20261203",
        "THING_AMT": "21500",
        "ARCH_AREA": 63.75,
        "LAND_AREA": 32.0,
        "FLR": -1.0,
        "RGHT_SE": "",
        "RTRCN_DAY": "",
        "ARCH_YR": "2002",
        "BLDG_USG": "연립다세대",
        "DCLR_SE": "직거래",
        "OPBIZ_RESTAGNT_SGG_NM": "",
    }
    row.update(over)
    return row


def _trade(**over: Any) -> Trade:
    """행을 만들어 Trade 로 읽는다(읽히지 않으면 테스트 실패)."""
    trade = parse_row(_row(**over))
    assert trade is not None
    return trade


def _square(lng0: float, lat0: float, size: float = 0.01) -> list[list[float]]:
    """정사각형 고리(닫힌 고리, [lng, lat])."""
    return [
        [lng0, lat0],
        [lng0 + size, lat0],
        [lng0 + size, lat0 + size],
        [lng0, lat0 + size],
        [lng0, lat0],
    ]


def _zones_geojson(*shapes: tuple[str, list[list[float]]]) -> dict[str, Any]:
    """(id, 고리) 목록으로 zones.geojson 모양의 문서를 만든다."""
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"id": zid},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
            for zid, ring in shapes
        ],
    }


# 구역 A: (127.00~127.01, 37.50~37.51). 구역 B 는 A 와 겹친다.
ZONE_A = ("zA", _square(127.00, 37.50))
ZONE_B = ("zB", _square(127.005, 37.505))
INSIDE_A = (127.002, 37.502)  # A 안, B 밖
INSIDE_BOTH = (127.006, 37.506)  # A 와 B 둘 다 안
OUTSIDE = (127.50, 37.90)


class FakeGeo:
    """(bon, bu, san) → 좌표를 돌려주는 가짜 지오코더. 호출 기록을 남긴다."""

    def __init__(self, points: dict[tuple[int, int, bool], tuple[float, float]]) -> None:
        self.points = points
        self.calls: list[tuple[str, bool, int, int]] = []

    def __call__(self, code: str, san: bool, bon: int, bu: int) -> tuple[float, float] | None:
        self.calls.append((code, san, bon, bu))
        return self.points.get((bon, bu, san))


def _geo_for(*pairs: tuple[tuple[int, int, bool], tuple[float, float]]) -> FakeGeo:
    """여러 지번의 좌표를 한 번에 가진 가짜 지오코더."""
    return FakeGeo(dict(pairs))


def _page_body(rows: list[dict[str, Any]], total: int) -> str:
    """정상 응답 본문(JSON)."""
    return json.dumps(
        {
            "tbLnOpendataRtmsV": {
                "list_total_count": total,
                "RESULT": {"CODE": "INFO-000", "MESSAGE": "정상 처리되었습니다."},
                "row": rows,
            }
        }
    )


def _start_of(url: str) -> int:
    """요청 주소에서 시작 행 번호(start) 를 꺼낸다."""
    parts = url.split("/")
    # .../{KEY}/json/{SERVICE}/{start}/{end}/{year}/{cgg}
    return int(parts[-4])


# ---------- 페이지 넘김 · 오류 응답 ----------


def test_trades_fetch_pages_through_all_rows() -> None:
    all_rows = [_row(MNO=str(i)) for i in range(2500)]
    calls: list[str] = []

    def transport(url: str) -> str:
        calls.append(url)
        start = _start_of(url)
        return _page_body(all_rows[start - 1 : start - 1 + PAGE], total=len(all_rows))

    rows = fetch_year_gu(KEY, 2026, "11470", transport, sleep=lambda _s: None)

    assert len(rows) == 2500
    assert len(calls) == 3
    assert [_start_of(u) for u in calls] == [1, 1001, 2001]
    assert calls[0].startswith(f"http://openapi.seoul.go.kr:8088/{KEY}/json/tbLnOpendataRtmsV/1/1000/2026/11470")


def test_trades_fetch_info200_returns_empty_list() -> None:
    body = json.dumps(
        {
            "tbLnOpendataRtmsV": {
                "list_total_count": 0,
                "RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."},
            }
        }
    )

    assert fetch_year_gu(KEY, 2026, "11470", lambda _u: body, sleep=lambda _s: None) == []


def test_trades_fetch_info100_xml_body_raises_without_key() -> None:
    xml = "<RESULT><CODE>INFO-100</CODE><MESSAGE>인증키가 유효하지 않습니다.</MESSAGE></RESULT>"

    with pytest.raises(TradesError) as caught:
        fetch_year_gu(KEY, 2026, "11470", lambda _u: xml, sleep=lambda _s: None)

    assert KEY not in str(caught.value)
    assert "INFO-100" in str(caught.value)


def test_trades_transport_exception_hides_key() -> None:
    def transport(url: str) -> str:
        raise OSError(f"연결 실패: {url}")

    with pytest.raises(TradesError) as caught:
        fetch_year_gu(KEY, 2026, "11470", transport, sleep=lambda _s: None)

    assert KEY not in str(caught.value)


def test_trades_fetch_error_code_raises() -> None:
    body = json.dumps(
        {
            "tbLnOpendataRtmsV": {
                "list_total_count": 0,
                "RESULT": {"CODE": "ERROR-500", "MESSAGE": "서버 오류"},
            }
        }
    )

    with pytest.raises(TradesError):
        fetch_year_gu(KEY, 2026, "11470", lambda _u: body, sleep=lambda _s: None)


# ---------- 캐시 ----------


def _write_cache(cache_dir: Path, name: str, fetched: str, rows: list[dict[str, Any]]) -> None:
    """캐시 파일 한 개를 만든다."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / name).write_text(json.dumps({"fetched": fetched, "rows": rows}), encoding="utf-8")


def _ok_transport(rows: list[dict[str, Any]]) -> tuple[Callable[[str], str], list[str]]:
    """항상 같은 행을 돌려주는 가짜 transport 와 호출 기록."""
    calls: list[str] = []

    def transport(url: str) -> str:
        calls.append(url)
        return _page_body(rows, total=len(rows))

    return transport, calls


def test_trades_cache_reuses_past_year_file(tmp_path: Path) -> None:
    # 그 전 해(2024)는 오래돼도 다시 받지 않는다(지난해는 31일 규칙 — 아래 테스트).
    _write_cache(tmp_path, "2024_11470.json", "2025-01-02", [_row()])
    transport, calls = _ok_transport([])

    report = sync(KEY, [2024], ["11470"], transport, TODAY, tmp_path, sleep=lambda _s: None)

    assert calls == []
    assert "2024_11470" in report.cached


def test_trades_cache_refetches_current_year_after_six_days(tmp_path: Path) -> None:
    _write_cache(tmp_path, "2026_11470.json", "2026-11-27", [_row()])  # 7일 지남
    transport, calls = _ok_transport([_row(MNO="9")])

    sync(KEY, [2026], ["11470"], transport, TODAY, tmp_path, sleep=lambda _s: None)

    assert len(calls) == 1
    saved = json.loads((tmp_path / "2026_11470.json").read_text(encoding="utf-8"))
    assert saved["fetched"] == TODAY.isoformat()
    assert saved["rows"][0]["MNO"] == "9"


def test_trades_cache_keeps_current_year_file_within_six_days(tmp_path: Path) -> None:
    _write_cache(tmp_path, "2026_11470.json", "2026-11-28", [_row()])  # 6일
    transport, calls = _ok_transport([])

    report = sync(KEY, [2026], ["11470"], transport, TODAY, tmp_path, sleep=lambda _s: None)

    assert calls == []
    assert "2026_11470" in report.cached


def test_trades_failed_gu_uses_previous_cache(tmp_path: Path) -> None:
    _write_cache(tmp_path, "2026_11470.json", "2026-11-20", [_row(MNO="7")])

    def transport(_url: str) -> str:
        raise TradesError("일시 오류")

    report = sync(KEY, [2026], ["11470"], transport, TODAY, tmp_path, sleep=lambda _s: None)

    assert "2026_11470" in report.stale
    assert report.failed == []
    saved = json.loads((tmp_path / "2026_11470.json").read_text(encoding="utf-8"))
    assert saved["rows"][0]["MNO"] == "7"


def test_trades_failed_gu_without_cache_is_listed(tmp_path: Path) -> None:
    def transport(_url: str) -> str:
        raise TradesError("일시 오류")

    report = sync(KEY, [2026], ["11470"], transport, TODAY, tmp_path, sleep=lambda _s: None)

    assert isinstance(report, SyncReport)
    assert report.failed == ["2026_11470"]
    assert not (tmp_path / "2026_11470.json").exists()


# ---------- 행 읽기 ----------


def test_trades_parse_row_reads_fields() -> None:
    trade = _trade()

    assert trade.date == "2026-12-03"
    assert trade.use == "연립다세대"
    assert trade.amount == 21500
    assert trade.area == 63.75
    assert trade.floor == -1
    assert trade.code == CODE
    assert trade.san is False
    assert (trade.bon, trade.bu) == (1012, 22)
    assert trade.cancelled is False


def test_trades_parse_row_accepts_mixed_number_types() -> None:
    trade = _trade(THING_AMT=21500, ARCH_AREA="63.75", FLR="3", MNO=1012, SNO="")

    assert trade is not None
    assert trade.amount == 21500
    assert trade.area == 63.75
    assert trade.floor == 3
    assert trade.bu == 0


def test_trades_parse_row_bad_date_returns_none() -> None:
    assert parse_row(_row(CTRT_DAY="2026-13-40")) is None


def test_trades_parse_row_missing_required_field_returns_none() -> None:
    row = _row()
    del row["THING_AMT"]

    assert parse_row(row) is None


def test_trades_parse_row_marks_cancelled() -> None:
    assert _trade(RTRCN_DAY="20270101").cancelled is True


# ---------- 요약 ----------


def test_trades_summarize_excludes_cancelled() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    trades = [_trade(), _trade(RTRCN_DAY="20261210")]

    doc, report = summarize(trades, _zones_geojson(ZONE_A), geo)

    assert report["cancelled"] == 1
    assert doc["zones"]["zA"]["count"] == 1


def test_trades_summarize_period_starts_on_first_day_23_months_back() -> None:
    # 끝 2026-12 에서 23달 앞 = 2025-01 → 기간 2025-01-01 ~ 2026-12-03(24개월)
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    trades = [
        _trade(CTRT_DAY="20250101"),  # 첫 달 1일: 포함
        _trade(CTRT_DAY="20241231", MNO="2"),  # 그 전날: 제외
        _trade(CTRT_DAY="20261203", MNO="3"),
    ]
    geo.points[(2, 22, False)] = INSIDE_A
    geo.points[(3, 22, False)] = INSIDE_A

    doc, report = summarize(trades, _zones_geojson(ZONE_A), geo)

    assert doc["period"] == {"from": "2025-01-01", "to": "2026-12-03"}
    assert report["out_of_period"] == 1
    assert doc["zones"]["zA"]["count"] == 2


def test_trades_summarize_san_lot_is_geocoded_as_san() -> None:
    geo = _geo_for(((1012, 22, True), INSIDE_A))

    doc, _ = summarize([_trade(LOTNO_SE="2")], _zones_geojson(ZONE_A), geo)

    assert geo.calls == [(CODE, True, 1012, 22)]
    assert doc["zones"]["zA"]["count"] == 1


def test_trades_summarize_unknown_lot_kind_is_geocode_fail() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))

    doc, report = summarize([_trade(LOTNO_SE="3")], _zones_geojson(ZONE_A), geo)

    assert geo.calls == []
    assert report["geocode_fail"] == {"지번구분": 1}
    assert doc["zones"] == {}


def test_trades_summarize_missing_index_entry_is_geocode_fail() -> None:
    geo = _geo_for()

    _, report = summarize([_trade()], _zones_geojson(ZONE_A), geo)

    assert report["geocode_fail"] == {"색인에 없음": 1}
    assert report["outside"] == 0


def test_trades_summarize_memoizes_same_lot() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))

    doc, _ = summarize([_trade(), _trade(CTRT_DAY="20261101")], _zones_geojson(ZONE_A), geo)

    assert len(geo.calls) == 1
    assert doc["zones"]["zA"]["count"] == 2


def test_trades_summarize_overlap_counts_in_both_zones() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_BOTH))

    doc, report = summarize([_trade()], _zones_geojson(ZONE_A, ZONE_B), geo)

    assert doc["zones"]["zA"]["count"] == 1
    assert doc["zones"]["zB"]["count"] == 1
    assert report["multi_zone"] == 1
    assert report["inside"] == 1


def test_trades_summarize_outside_zones_counted() -> None:
    geo = _geo_for(((1012, 22, False), OUTSIDE))

    doc, report = summarize([_trade()], _zones_geojson(ZONE_A), geo)

    assert report["outside"] == 1
    assert report["inside"] == 0
    assert doc["zones"] == {}
    assert doc["count"] == 0


def test_trades_summarize_median_and_per_m2() -> None:
    geo = _geo_for(
        ((1, 22, False), INSIDE_A),
        ((2, 22, False), INSIDE_A),
        ((3, 22, False), INSIDE_A),
    )
    trades = [
        _trade(MNO="1", THING_AMT="10000", ARCH_AREA=50.0),
        _trade(MNO="2", THING_AMT="20000", ARCH_AREA=100.0, CTRT_DAY="20261101"),
        _trade(MNO="3", THING_AMT="30000", ARCH_AREA=60.0, CTRT_DAY="20261002"),
    ]

    doc, _ = summarize(trades, _zones_geojson(ZONE_A), geo)

    use = doc["zones"]["zA"]["by_use"]["연립다세대"]
    assert use["count"] == 3
    assert use["median_amount"] == 20000
    # ㎡당: 200, 200, 500 → 중앙값 200.0
    assert use["median_per_m2"] == 200.0


def test_trades_summarize_per_m2_none_without_area() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))

    doc, _ = summarize([_trade(ARCH_AREA="")], _zones_geojson(ZONE_A), geo)

    use = doc["zones"]["zA"]["by_use"]["연립다세대"]
    assert use["median_per_m2"] is None
    assert use["median_amount"] == 21500


def test_trades_summarize_monthly_sorted_and_only_months_with_trades() -> None:
    geo = _geo_for(
        ((1, 22, False), INSIDE_A),
        ((2, 22, False), INSIDE_A),
        ((3, 22, False), INSIDE_A),
    )
    trades = [
        _trade(MNO="1", CTRT_DAY="20261103"),
        _trade(MNO="2", CTRT_DAY="20260803", THING_AMT="10000"),
        _trade(MNO="3", CTRT_DAY="20260805", THING_AMT="30000"),
    ]

    doc, _ = summarize(trades, _zones_geojson(ZONE_A), geo)

    monthly = doc["zones"]["zA"]["monthly"]
    assert [m["ym"] for m in monthly] == ["2026-08", "2026-11"]
    assert monthly[0] == {"ym": "2026-08", "count": 2, "median_amount": 20000}


def test_trades_summarize_recent_sorted_and_limited() -> None:
    geo = _geo_for(*[((i, 22, False), INSIDE_A) for i in range(1, 13)])
    trades = [_trade(MNO=str(i), CTRT_DAY=f"2026{i:02d}15") for i in range(1, 13)]

    doc, _ = summarize(trades, _zones_geojson(ZONE_A), geo)

    recent = doc["zones"]["zA"]["recent"]
    assert len(recent) == 10
    assert [r["date"] for r in recent] == [f"2026-{m:02d}-15" for m in range(12, 2, -1)]
    assert set(recent[0]) == {"date", "use", "area", "floor", "amount", "right"}


def test_trades_summarize_document_has_no_identifying_fields() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))

    doc, _ = summarize([_trade()], _zones_geojson(ZONE_A), geo)
    text = json.dumps(doc, ensure_ascii=False)

    for token in ("BLDG_NM", "MNO", "SNO", "세광주택", "신정동", "1012", "양천구"):
        assert token not in text
    assert doc["source"] == "서울 열린데이터광장 OA-21275"
    assert doc["unit"] == "만원"


def test_trades_summarize_same_input_same_bytes() -> None:
    geo_points = {(1, 22, False): INSIDE_A, (2, 22, False): INSIDE_BOTH}
    trades = [_trade(MNO="1"), _trade(MNO="2", CTRT_DAY="20260301")]

    first, _ = summarize(trades, _zones_geojson(ZONE_A, ZONE_B), _geo_for(*geo_points.items()))
    second, _ = summarize(
        list(reversed(trades)), _zones_geojson(ZONE_A, ZONE_B), _geo_for(*geo_points.items())
    )

    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


# ---------- 키 ----------


def test_trades_load_key_prefers_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env_file = tmp_path / ".env.local"
    env_file.write_text("SEOUL_OPENAPI_KEY=fromfile\n", encoding="utf-8")
    monkeypatch.setenv("SEOUL_OPENAPI_KEY", "fromenv")

    assert load_key(env_file) == "fromenv"


def test_trades_load_key_reads_file_and_strips_quotes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env_file = tmp_path / ".env.local"
    env_file.write_text('OTHER=1\nSEOUL_OPENAPI_KEY = "abc123"  \n', encoding="utf-8")
    monkeypatch.delenv("SEOUL_OPENAPI_KEY", raising=False)

    assert load_key(env_file) == "abc123"


def test_trades_load_key_missing_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SEOUL_OPENAPI_KEY", raising=False)

    with pytest.raises(TradesError, match="SEOUL_OPENAPI_KEY 가 없다"):
        load_key(tmp_path / "missing.env")


def test_trades_needs_fetch_previous_year_monthly_older_never() -> None:
    """지난해 파일은 해제 신고 때문에 31일마다, 그 전 해는 다시 받지 않는다."""
    import datetime

    from pipeline.trades import _needs_fetch

    today = datetime.date(2026, 12, 4)
    assert _needs_fetch(2026, "2026-11-27", today) is True  # 7일
    assert _needs_fetch(2026, "2026-11-29", today) is False  # 5일
    assert _needs_fetch(2025, "2026-11-01", today) is True  # 33일
    assert _needs_fetch(2025, "2026-11-20", today) is False  # 14일
    assert _needs_fetch(2024, "2025-01-01", today) is False
