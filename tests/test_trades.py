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
    MolitInput,
    SyncReport,
    Trade,
    TradesError,
    _check,
    age_band,
    build_document,
    fetch_year_gu,
    load_key,
    lot_text,
    parse_row,
    ppp,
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


# ---------- 행 읽기: 새 칸 ----------


def test_trades_parse_row_reads_land_built_dong_source() -> None:
    trade = _trade()

    assert trade.land == 32.0
    assert trade.built == 2002
    assert trade.dong == "신정동"
    assert trade.source == "seoul"


def test_trades_parse_row_zero_or_blank_built_and_land_are_none() -> None:
    assert _trade(ARCH_YR="0").built is None
    assert _trade(ARCH_YR="").built is None
    assert _trade(LAND_AREA="").land is None


# ---------- 도움 함수 ----------


def test_trades_lot_text_plain_and_bu_zero() -> None:
    assert lot_text(_trade()) == "신정동 1012-22"
    assert lot_text(_trade(SNO="")) == "신정동 1012"


def test_trades_lot_text_san() -> None:
    assert lot_text(_trade(LOTNO_SE="2", MNO="12", SNO="3")) == "신정동 산 12-3"


def test_trades_ppp_uses_land_in_pyeong() -> None:
    # 대지 33.058㎡ = 10평 → 10000만원 / 10평 = 1000만원/평
    assert ppp(_trade(LAND_AREA=33.058, THING_AMT="10000")) == 1000


def test_trades_ppp_none_without_land() -> None:
    assert ppp(_trade(LAND_AREA="")) is None
    assert ppp(_trade(LAND_AREA=0)) is None


def test_trades_age_band_multi_family_by_age() -> None:
    # 계약 2026년 기준: 나이 = 2026 - 준공 연도
    assert age_band(_trade(ARCH_YR="2016")) == "new10"  # 10년
    assert age_band(_trade(ARCH_YR="2000")) == "mid11_30"  # 26년
    assert age_band(_trade(ARCH_YR="1995")) == "old31"  # 31년
    assert age_band(_trade(ARCH_YR="")) is None


def test_trades_age_band_detached_and_other_uses() -> None:
    assert age_band(_trade(BLDG_USG="단독다가구")) == "detached"
    assert age_band(_trade(BLDG_USG="아파트")) is None


# ---------- 요약 · 출력 ----------


def _run(
    trades: list[Trade], geo: FakeGeo, end: datetime.date | None = None
) -> tuple[dict[str, str], dict[str, Any]]:
    """기본 구역 A 하나로 요약을 만든다."""
    return summarize(trades, _zones_geojson(ZONE_A), geo, end=end, fetched_through="2026-12-04")


def _index(outputs: dict[str, str]) -> dict[str, Any]:
    """trades_index.json 을 읽는다."""
    return json.loads(outputs["trades_index.json"])


def _zone(outputs: dict[str, str], zid: str) -> dict[str, Any]:
    """구역 파일 하나를 읽는다."""
    return json.loads(outputs[f"trades/{zid}.json"])


def test_trades_index_count_and_latest_exclude_cancelled() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))

    outputs, _ = _run([_trade(), _trade(RTRCN_DAY="20261210")], geo)

    zone = _index(outputs)["zones"]["zA"]
    assert zone["count_24m"] == 1
    assert zone["latest"] == {"date": "2026-12-03", "amount": 21500}
    assert _index(outputs)["as_of"] == "2026-12-03"
    assert _index(outputs)["sources"][0]["fetched_through"] == "2026-12-04"


def test_trades_count_24m_excludes_older_rows_but_keeps_them_listed() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A), ((13, 0, False), INSIDE_A))

    outputs, _ = _run([_trade(CTRT_DAY="20241231"), _trade(CTRT_DAY="20261203", MNO="13", SNO="")], geo)

    assert _index(outputs)["zones"]["zA"]["count_24m"] == 1
    assert len(_zone(outputs, "zA")["rows"]) == 2


def test_trades_periods_36_counts_trade_30_months_back_but_24m_does_not() -> None:
    """30개월 전 거래는 24개월 건수에서 빠지고 36개월 건수에는 들어간다(장기 기간 색인)."""
    geo = _geo_for(((1012, 22, False), INSIDE_A))

    outputs, _ = _run([_trade(), _trade(CTRT_DAY="20240615")], geo)

    zone = _index(outputs)["zones"]["zA"]
    assert zone["count_24m"] == 1
    assert zone["periods"]["36"]["count"] == 2
    assert zone["periods"]["60"]["count"] == 2
    assert zone["periods"]["120"]["count"] == 2


def test_trades_periods_band_needs_min_band_n_in_that_period() -> None:
    """36개월 구간 밴드는 그 기간 안 거래가 MIN_BAND_N(5)건 이상일 때만 생긴다."""
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    recent = _trade()

    # 36개월 안 4건(최근 1 + 옛 3)은 밴드 기준(5건) 미만 → 밴드 없음
    three_old = [_trade(CTRT_DAY=f"2024061{i}") for i in range(3)]
    outputs, _ = _run([recent, *three_old], geo)
    zone = _index(outputs)["zones"]["zA"]
    assert zone["periods"]["36"]["count"] == 4
    assert all(band is None for band in zone["periods"]["36"]["land_ppp"].values())

    # 36개월 안 5건(최근 1 + 옛 4) → 밴드 생김, 24개월 밴드는 여전히 없음(1건)
    four_old = [_trade(CTRT_DAY=f"2024061{i}") for i in range(4)]
    outputs, _ = _run([recent, *four_old], geo)
    zone = _index(outputs)["zones"]["zA"]
    bands = {k: v for k, v in zone["periods"]["36"]["land_ppp"].items() if v is not None}
    assert len(bands) == 1
    assert list(bands.values())[0]["n"] == 5
    assert zone["count_24m"] == 1
    assert all(band is None for band in zone["land_ppp"].values())


def test_trades_zone_file_lists_cancelled_rows_newest_first() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    trades = [_trade(CTRT_DAY="20261001"), _trade(CTRT_DAY="20261203", RTRCN_DAY="20261210")]

    outputs, _ = _run(trades, geo)

    rows = _zone(outputs, "zA")["rows"]
    assert [r["date"] for r in rows] == ["2026-12-03", "2026-10-01"]
    assert [r["cancelled"] for r in rows] == [True, False]
    assert rows[0]["lot"] == "신정동 1012-22"
    expected_keys = {"date", "use", "built", "lot", "floor", "amount", "area", "land", "ppp", "cancelled"}
    assert set(rows[0]) == expected_keys


def test_trades_lots_one_per_lot_with_live_trade_and_rounded_point() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A), ((13, 0, False), INSIDE_A))
    trades = [
        _trade(CTRT_DAY="20261001"),
        _trade(CTRT_DAY="20261203", THING_AMT="30000"),
        _trade(MNO="13", SNO="", RTRCN_DAY="20261210"),  # 해제뿐인 지번은 뺀다
    ]

    outputs, _ = _run(trades, geo)

    lots = _zone(outputs, "zA")["lots"]
    assert len(lots) == 1
    assert lots[0] == {
        "lot": "신정동 1012-22",
        "lat": 37.502,
        "lng": 127.002,
        "last_amount": 30000,
        "last_date": "2026-12-03",
    }


def test_trades_monthly_is_contiguous_with_ppp_by_use() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    trades = [
        _trade(CTRT_DAY="20260803", THING_AMT="10000", LAND_AREA=33.058),  # 연립 1000
        _trade(CTRT_DAY="20260815", THING_AMT="6000", LAND_AREA=33.058, BLDG_USG="단독다가구"),  # 단독 600
        _trade(CTRT_DAY="20261005"),
    ]

    outputs, _ = _run(trades, geo)

    monthly = _zone(outputs, "zA")["monthly"]
    assert [m["ym"] for m in monthly] == ["2026-08", "2026-09", "2026-10"]
    assert monthly[0] == {"ym": "2026-08", "n": 2, "ppp_multi": 1000, "ppp_detached": 600}
    assert monthly[1] == {"ym": "2026-09", "n": 0, "ppp_multi": None, "ppp_detached": None}


def test_trades_land_ppp_band_null_below_five_and_median_at_five() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    trades = [
        _trade(CTRT_DAY=f"202601{d:02d}", THING_AMT=str(v * 10000), LAND_AREA=33.058, ARCH_YR="2020")
        for d, v in zip(range(1, 6), range(1, 6), strict=True)
    ]

    outputs, _ = _run(trades[:4], geo)
    assert _index(outputs)["zones"]["zA"]["land_ppp"]["new10"] is None

    outputs, _ = _run(trades, geo)
    band = _index(outputs)["zones"]["zA"]["land_ppp"]
    assert band["new10"] == {"median": 3000, "n": 5}
    assert band["mid11_30"] is None
    assert band["detached"] is None


def test_trades_outside_zone_writes_only_index() -> None:
    geo = _geo_for(((1012, 22, False), OUTSIDE))

    outputs, report = _run([_trade()], geo)

    assert set(outputs) == {"trades_index.json"}
    assert _index(outputs)["zones"] == {}
    assert report["outside"] == 1


def test_trades_overlap_writes_both_zone_files() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_BOTH))

    outputs, report = summarize([_trade()], _zones_geojson(ZONE_A, ZONE_B), geo, fetched_through=None)

    assert {"trades/zA.json", "trades/zB.json"} <= set(outputs)
    assert report["multi_zone"] == 1


def test_trades_output_has_no_building_name_or_dong_unit() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))

    outputs, _ = _run([_trade()], geo)

    for text in outputs.values():
        assert "세광주택" not in text
        assert "BLDG_NM" not in text


def test_trades_same_input_same_bytes_in_any_order() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A), ((2, 22, False), INSIDE_BOTH))
    trades = [_trade(MNO="1012"), _trade(MNO="2", CTRT_DAY="20260301")]

    first, _ = summarize(trades, _zones_geojson(ZONE_A, ZONE_B), geo, fetched_through="2026-12-04")
    second, _ = summarize(
        list(reversed(trades)), _zones_geojson(ZONE_A, ZONE_B), geo, fetched_through="2026-12-04"
    )

    assert first == second
    assert all(text.endswith("}\n") for text in first.values())


def test_trades_zone_file_truncates_rows_but_keeps_monthly(monkeypatch: pytest.MonkeyPatch) -> None:
    import pipeline.trades as trades_mod

    monkeypatch.setattr(trades_mod, "ZONE_LIMIT_BYTES", 1000)
    geo = _geo_for(((1012, 22, False), INSIDE_A), ((13, 0, False), INSIDE_A))
    trades = [_trade(CTRT_DAY="20150301"), _trade(CTRT_DAY="20260101", MNO="13", SNO="")]

    outputs, _ = _run(trades, geo)

    zone = _zone(outputs, "zA")
    assert zone["rows_truncated"] is True
    assert [r["date"] for r in zone["rows"]] == ["2026-01-01"]
    assert zone["monthly"][0]["ym"] == "2015-03"


def test_trades_check_flags_building_name_leak(tmp_path: Path) -> None:
    (tmp_path / "zones.json").write_text(json.dumps({"zones": []}), encoding="utf-8")
    leaked = json.dumps({"as_of": "세광주택", "zones": {}}, ensure_ascii=False) + "\n"

    failures = _check({"trades_index.json": leaked}, {"zones": 0}, tmp_path, [_row()])

    assert any("건물명" in line for line in failures)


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


def test_trades_parse_row_zero_land_is_none() -> None:
    """아파트처럼 대지지분이 0으로 오면 값 없음으로 둔다."""
    t = parse_row(_row(LAND_AREA=0))
    assert t is not None and t.land is None


# ---------- 국토부 합치기 · 단독/다가구 동 참고값 ----------

DETACHED = {"BLDG_USG": "단독다가구", "LAND_AREA": 33.0, "THING_AMT": "21500"}


def _molit_trade(**over: Any) -> Trade:
    """국토부 거래 한 건(연립 · 아파트 칸만 쓴다)."""
    base: dict[str, Any] = {
        "date": "2006-01-09",
        "use": "아파트",
        "amount": 30000,
        "area": 59.9,
        "floor": 5,
        "right": "",
        "code": "1147010100",
        "san": False,
        "bon": 1012,
        "bu": 22,
        "cancelled": False,
        "lot_kind": "1",
        "land": None,
        "built": 2005,
        "dong": "신정동",
        "source": "molit",
    }
    base.update(over)
    return Trade(**base)


def test_trades_build_document_merges_molit_before_2024_only() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    molit = MolitInput(
        trades=[
            _molit_trade(),
            _molit_trade(date="2024-06-01", amount=31000),
        ],
        failures={"동 코드 없음": 2},
        no_lot={"지번 가림": 3},
        fetched_through="2026-12-05",
    )

    outputs, report = build_document(
        [_row(), _row(CTRT_DAY="20231231")],
        _zones_geojson(ZONE_A),
        geo,
        None,
        fetched_through="2026-12-04",
        molit=molit,
    )

    index = _index(outputs)
    assert [s["name"] for s in index["sources"]] == [
        "서울 열린데이터광장 OA-21275",
        "국토교통부 실거래가 오픈API(2006~2023년)",
    ]
    assert index["sources"][1]["fetched_through"] == "2026-12-05"
    assert report["overlap_dropped"] == {"seoul_before_2024": 1, "molit_from_2024": 1}
    assert report["by_source"] == {"molit": 1, "seoul": 1}
    assert report["parse_fail"]["국토부 동 코드 없음"] == 2
    assert report["molit_no_lot"] == {"지번 가림": 3}
    dates = [r["date"] for r in _zone(outputs, "zA")["rows"]]
    assert dates == ["2026-12-03", "2006-01-09"]


def test_trades_detached_pool_uses_dong_not_only_zone_lots() -> None:
    """구역 안 단독 거래 1건 + 같은 법정동의 구역 밖(지번 없음) 단독 거래 4건 → n=5."""
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    others = [_trade(**DETACHED, MNO=str(20 + i)) for i in range(4)]
    inside = _trade(**DETACHED)

    outputs, _ = _run([inside, *others], geo)

    detached = _index(outputs)["zones"]["zA"]["land_ppp"]["detached"]
    expected = ppp(inside)
    assert detached == {"median": expected, "n": 5, "scope": "dong", "dongs": ["신정동"]}
    zone = _zone(outputs, "zA")
    assert zone["detached_scope"] == "dong"
    assert zone["monthly"][-1]["ppp_detached"] == expected


def test_trades_detached_dong_null_below_five() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))

    outputs, _ = _run([_trade(**DETACHED), _trade(**DETACHED, MNO="20")], geo)

    assert _index(outputs)["zones"]["zA"]["land_ppp"]["detached"] is None


def test_trades_check_flags_molit_building_name(tmp_path: Path) -> None:
    (tmp_path / "zones.json").write_text(json.dumps({"zones": []}), encoding="utf-8")
    leaked = json.dumps({"as_of": "테스트아파트", "zones": {}}, ensure_ascii=False) + "\n"

    failures = _check({"trades_index.json": leaked}, {"zones": 0}, tmp_path, [], extra_names=["테스트아파트"])

    assert any("건물명" in line for line in failures)


# ---------- 단독/다가구: 지번 없는 서울시 행 · 동 참고값 · 긴 구역 줄이기 ----------

UNLOTTED_DETACHED = {**DETACHED, "MNO": "", "SNO": "", "LOTNO_SE": "", "LOTNO_SE_NM": ""}


def test_trades_parse_row_keeps_unlotted_detached() -> None:
    """서울시 단독/다가구 행은 지번이 비어 있어도 동 참고값용으로 읽는다(좌표는 없음)."""
    trade = parse_row(_row(**UNLOTTED_DETACHED))

    assert trade is not None
    assert trade.use == "단독다가구"
    assert trade.lot_kind == ""
    assert trade.code == CODE
    assert trade.land == 33.0


def test_trades_parse_row_missing_lot_still_rejected_for_other_uses() -> None:
    assert parse_row(_row(MNO="")) is None


def test_trades_detached_pool_from_unlotted_seoul_rows() -> None:
    """실제 자료 모양: 구역 안 연립 1건 + 같은 동의 지번 없는 서울시 단독 5건 → 동 참고값 n=5."""
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    rows = [_row()] + [_row(**UNLOTTED_DETACHED, CTRT_DAY=f"2026{m:02d}15") for m in (5, 6, 7, 8, 9)]

    outputs, report = build_document(rows, _zones_geojson(ZONE_A), geo, None)

    assert report["parse_fail"] == {}
    detached = _index(outputs)["zones"]["zA"]["land_ppp"]["detached"]
    assert detached is not None
    assert detached["n"] == 5
    assert detached["dongs"] == ["신정동"]
    assert detached["median"] == ppp(_trade(**UNLOTTED_DETACHED))


def test_trades_detached_pool_includes_molit_before_2024_monthly() -> None:
    """국토부 2006~2023 단독/다가구(지번 가림)도 동 참고값 · 월별 ppp_detached 에 들어간다."""
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    molit_sh = [
        _molit_trade(use="단독다가구", lot_kind="", bon=0, bu=0, land=33.0, amount=21500, date="2010-03-05")
        for _ in range(5)
    ]
    molit = MolitInput(trades=molit_sh, failures={}, no_lot={}, fetched_through="2026-12-05")

    outputs, _ = build_document([_row()], _zones_geojson(ZONE_A), geo, None, molit=molit)

    zone = _zone(outputs, "zA")
    march = [m for m in zone["monthly"] if m["ym"] == "2010-03"]
    assert march and march[0]["ppp_detached"] == ppp(molit_sh[0])
    assert march[0]["n"] == 0  # 구역 안 거래 수는 그대로 0


def _zone_bytes(zone_trades: list[Trade], cutoff: str | None) -> int:
    """구역 파일 한 개의 바이트 수(테스트에서 줄이기 기준을 정하려고 같은 함수로 만든다)."""
    from pipeline.trades import _dump, _Placed, _zone_file

    items = [_Placed(t, 127.002, 37.502) for t in zone_trades]
    return len(_dump(_zone_file("zA", items, [], cutoff)).encode("utf-8"))


def _yearly_trades() -> list[Trade]:
    """2014~2026년 매달 한 건씩(같은 모양이라 행 수에 따라 크기가 자란다)."""
    trades: list[Trade] = []
    for year in range(2014, 2027):
        for month in range(1, 13):
            trades.append(_trade(CTRT_DAY=f"{year}{month:02d}15", MNO="1012", SNO=""))
    return trades


def _cutoff(end: str, months: int) -> str:
    """끝 날짜 기준 months 달 전 달의 1일(구현과 같은 규칙)."""
    from pipeline.trades import _shift_months

    return _shift_months(datetime.date.fromisoformat(end), months - 1).isoformat()


def test_trades_truncation_steps_down_to_seven_years(monkeypatch: pytest.MonkeyPatch) -> None:
    import pipeline.trades as trades_mod

    trades = _yearly_trades()
    end = "2026-12-15"
    seven = _zone_bytes(trades, _cutoff(end, 7 * 12))
    ten = _zone_bytes(trades, _cutoff(end, 10 * 12))
    assert seven < ten
    monkeypatch.setattr(trades_mod, "ZONE_LIMIT_BYTES", seven)
    geo = _geo_for(((1012, 0, False), INSIDE_A))

    outputs, _ = summarize(trades, _zones_geojson(ZONE_A), geo, end=datetime.date(2026, 12, 15))

    zone = _zone(outputs, "zA")
    assert zone["rows_from"] == _cutoff(end, 7 * 12)
    assert zone["rows_truncated"] is True
    assert min(r["date"] for r in zone["rows"]) >= zone["rows_from"]
    assert len(outputs["trades/zA.json"].encode("utf-8")) <= seven
    assert zone["monthly"][0]["ym"] == "2014-01"


def test_trades_truncation_keeps_ten_years_when_it_fits(monkeypatch: pytest.MonkeyPatch) -> None:
    import pipeline.trades as trades_mod

    trades = _yearly_trades()
    end = "2026-12-15"
    monkeypatch.setattr(trades_mod, "ZONE_LIMIT_BYTES", _zone_bytes(trades, _cutoff(end, 10 * 12)))
    geo = _geo_for(((1012, 0, False), INSIDE_A))

    outputs, _ = summarize(trades, _zones_geojson(ZONE_A), geo, end=datetime.date(2026, 12, 15))

    assert _zone(outputs, "zA")["rows_from"] == _cutoff(end, 10 * 12)


def test_trades_full_zone_file_has_no_rows_from() -> None:
    geo = _geo_for(((1012, 22, False), INSIDE_A))

    outputs, _ = _run([_trade()], geo)

    zone = _zone(outputs, "zA")
    assert zone["rows_from"] is None
    assert zone["rows_truncated"] is False


def test_trades_truncation_stops_at_three_years(monkeypatch: pytest.MonkeyPatch) -> None:
    import pipeline.trades as trades_mod

    trades = _yearly_trades()
    end = "2026-12-15"
    monkeypatch.setattr(trades_mod, "ZONE_LIMIT_BYTES", 1)
    geo = _geo_for(((1012, 0, False), INSIDE_A))

    outputs, _ = summarize(trades, _zones_geojson(ZONE_A), geo, end=datetime.date(2026, 12, 15))

    assert _zone(outputs, "zA")["rows_from"] == _cutoff(end, 3 * 12)


# ---------- 빠른 검사(출력 파일만 본다) ----------


def _write_outputs(tmp_path: Path, outputs: dict[str, str], zone_ids: list[str]) -> None:
    """출력 텍스트와 zones.json 을 임시 폴더에 쓴다(data/ 모양)."""
    (tmp_path / "zones.json").write_text(
        json.dumps({"zones": [{"id": z} for z in zone_ids]}), encoding="utf-8"
    )
    for name, text in outputs.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _valid_outputs() -> dict[str, str]:
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    outputs, _ = _run([_trade()], geo)
    return outputs


def test_trades_fast_check_passes_valid_output(tmp_path: Path) -> None:
    from pipeline.trades import _check_fast

    _write_outputs(tmp_path, _valid_outputs(), ["zA"])

    assert _check_fast(tmp_path) == []


def test_trades_fast_check_flags_orphan_zone_file(tmp_path: Path) -> None:
    from pipeline.trades import _check_fast

    _write_outputs(tmp_path, _valid_outputs(), ["zA"])
    (tmp_path / "trades" / "zZ.json").write_text("{}", encoding="utf-8")

    failures = _check_fast(tmp_path)

    assert any("zZ" in line for line in failures)


def test_trades_fast_check_flags_building_name_key(tmp_path: Path) -> None:
    from pipeline.trades import _check_fast

    outputs = _valid_outputs()
    zone = json.loads(outputs["trades/zA.json"])
    zone["rows"][0]["BLDG_NM"] = "세광주택"
    outputs["trades/zA.json"] = json.dumps(zone, ensure_ascii=False) + "\n"
    _write_outputs(tmp_path, outputs, ["zA"])

    failures = _check_fast(tmp_path)

    assert any("BLDG_NM" in line or "허용되지" in line for line in failures)


def test_trades_fast_check_flags_oversize_zone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import pipeline.trades as trades_mod
    from pipeline.trades import _check_fast

    _write_outputs(tmp_path, _valid_outputs(), ["zA"])
    monkeypatch.setattr(trades_mod, "ZONE_LIMIT_BYTES", 10)

    assert any("크기 초과" in line for line in _check_fast(tmp_path))


def test_trades_fast_check_flags_rows_from_mismatch(tmp_path: Path) -> None:
    from pipeline.trades import _check_fast

    outputs = _valid_outputs()
    zone = json.loads(outputs["trades/zA.json"])
    zone["rows_from"] = "2027-01-01"  # 행 날짜(2026-12-03)보다 뒤인데 줄이지 않았다고 표시
    outputs["trades/zA.json"] = json.dumps(zone, ensure_ascii=False) + "\n"
    _write_outputs(tmp_path, outputs, ["zA"])

    assert any("rows_from" in line for line in _check_fast(tmp_path))


def _run_meta(
    trades: list[Trade], geo: FakeGeo, zones_meta: list[dict[str, Any]], end: datetime.date | None = None
) -> tuple[dict[str, str], dict[str, Any]]:
    """구역 A 하나와 구역 메타(대표 지번 · 구 이름)로 요약을 만든다."""
    return summarize(
        trades,
        _zones_geojson(ZONE_A),
        geo,
        end=end,
        fetched_through="2026-12-04",
        zones_meta=zones_meta,
    )


def test_trades_detached_pool_includes_zone_lot_dong_without_trades() -> None:
    """구역 안 거래는 없고 대표 지번(신정동)의 법정동에 단독 거래 5건 → 색인 항목만 생기고 파일은 없다."""
    geo = _geo_for()  # 좌표가 없어 구역 안 거래는 하나도 없다
    others = [_trade(**DETACHED, MNO=str(20 + i)) for i in range(5)]
    meta = [{"id": "zA", "sgg": "양천구", "lot_text": "신정동 1012-22"}]

    outputs, report = _run_meta(others, geo, meta)

    entry = _index(outputs)["zones"]["zA"]
    assert entry["count_24m"] == 0
    assert entry["latest"] is None
    assert entry["land_ppp"]["detached"] == {
        "median": ppp(others[0]),
        "n": 5,
        "scope": "dong",
        "dongs": ["신정동"],
    }
    assert "trades/zA.json" not in outputs
    assert report["zones"] == 1


def test_trades_zone_lot_dong_matches_administrative_dong_number() -> None:
    """지번의 행정동 표기(신정2동)는 법정동(신정동) 코드로 찾는다."""
    geo = _geo_for()
    others = [_trade(**DETACHED, MNO=str(20 + i)) for i in range(5)]
    meta = [{"id": "zA", "sgg": "양천구", "lot_text": "신정2동 1012-22"}]

    outputs, _ = _run_meta(others, geo, meta)

    assert _index(outputs)["zones"]["zA"]["land_ppp"]["detached"]["n"] == 5


def test_trades_zone_without_known_dong_gets_no_index_entry() -> None:
    """대표 지번이 없고 구역 안 거래도 없으면 색인 항목을 만들지 않는다(예전 동작 유지)."""
    outputs, _ = _run_meta([_trade(**DETACHED)], _geo_for(), [{"id": "zA", "sgg": "양천구", "lot_text": ""}])

    assert _index(outputs)["zones"] == {}


def test_trades_report_counts_in_period_inside_trades() -> None:
    """보고서에 최근 24개월 구역 안 거래 수(inside_24m)를 따로 남긴다. inside 는 전 기간이다."""
    geo = _geo_for(((1012, 22, False), INSIDE_A))
    _, report = _run([_trade(), _trade(CTRT_DAY="20200115")], geo)

    assert report["inside"] == 2
    assert report["inside_24m"] == 1


def test_trades_fast_check_accepts_index_entry_without_file(tmp_path: Path) -> None:
    from pipeline.trades import _check_fast

    outputs, _ = _run_meta(
        [_trade(**DETACHED, MNO=str(20 + i)) for i in range(5)],
        _geo_for(),
        [{"id": "zA", "sgg": "양천구", "lot_text": "신정동 1012-22"}],
    )
    _write_outputs(tmp_path, outputs, ["zA"])

    assert _check_fast(tmp_path) == []


def test_trades_fast_check_flags_missing_file_when_trades_in_period(tmp_path: Path) -> None:
    from pipeline.trades import _check_fast

    _write_outputs(tmp_path, _valid_outputs(), ["zA"])
    (tmp_path / "trades" / "zA.json").unlink()

    assert any("zA" in line for line in _check_fast(tmp_path))


# ---------------------------------------------------------------- 소규모 정비 구역(small_zones.*)


def _write_zone_sources(folder: Path, with_small: bool) -> None:
    """data/ 모양의 구역 파일(도형은 자리표시)을 임시 폴더에 쓴다."""

    def feature(zid: str) -> dict[str, Any]:
        return {"type": "Feature", "properties": {"id": zid}, "geometry": None}

    (folder / "zones.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": [feature("zA")]}), encoding="utf-8"
    )
    (folder / "zones.json").write_text(
        json.dumps({"zones": [{"id": "zA", "sgg": "양천구", "lot_text": "신정동 1012-22"}]}), encoding="utf-8"
    )
    if with_small:
        (folder / "small_zones.geojson").write_text(
            json.dumps({"type": "FeatureCollection", "features": [feature("s1")]}), encoding="utf-8"
        )
        (folder / "small_zones.json").write_text(
            json.dumps({"zones": [{"id": "s1", "kind": "small", "sgg": "마포구"}]}), encoding="utf-8"
        )


def test_trades_load_zone_sources_adds_small_features_and_meta(tmp_path: Path) -> None:
    from pipeline.trades import load_zone_sources

    _write_zone_sources(tmp_path, with_small=True)

    geo, meta = load_zone_sources(tmp_path)

    assert [f["properties"]["id"] for f in geo["features"]] == ["zA", "s1"]
    assert [m["id"] for m in meta] == ["zA", "s1"]
    assert meta[1]["kind"] == "small"


def test_trades_load_zone_sources_without_small_files(tmp_path: Path) -> None:
    from pipeline.trades import load_zone_sources

    _write_zone_sources(tmp_path, with_small=False)

    geo, meta = load_zone_sources(tmp_path)

    assert [f["properties"]["id"] for f in geo["features"]] == ["zA"]
    assert [m["id"] for m in meta] == ["zA"]


def _outputs_with_small_zone() -> dict[str, str]:
    """구역 zA 출력에 같은 거래를 가진 소규모 구역 sA 를 더한 출력(색인 · 구역 파일)."""
    outputs = _valid_outputs()
    index = json.loads(outputs["trades_index.json"])
    index["zones"]["sA"] = index["zones"]["zA"]
    zone = json.loads(outputs["trades/zA.json"])
    zone["zone_id"] = "sA"
    outputs["trades_index.json"] = json.dumps(index, ensure_ascii=False) + "\n"
    outputs["trades/sA.json"] = json.dumps(zone, ensure_ascii=False) + "\n"
    return outputs


def test_trades_fast_check_accepts_small_zone_id_in_small_file(tmp_path: Path) -> None:
    from pipeline.trades import _check_fast

    _write_outputs(tmp_path, _outputs_with_small_zone(), ["zA"])
    (tmp_path / "small_zones.json").write_text(json.dumps({"zones": [{"id": "sA"}]}), encoding="utf-8")

    assert _check_fast(tmp_path) == []


def test_trades_fast_check_flags_small_zone_id_missing_from_both(tmp_path: Path) -> None:
    from pipeline.trades import _check_fast

    _write_outputs(tmp_path, _outputs_with_small_zone(), ["zA"])

    assert any("sA" in line and "zones.json" in line for line in _check_fast(tmp_path))
