"""pipeline.molit 테스트: 쪽 나눔 · 한도 · 예산 · gzip 캐시 · 행 정규화 · 동 코드 표 · 키.

가짜 transport · 손으로 만든 XML 픽스처만 쓴다. 네트워크와 실제 키는 쓰지 않는다.
"""

from __future__ import annotations

import datetime
import gzip
import json
import urllib.error
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

import pipeline.molit as molit
from pipeline.molit import (
    MolitError,
    MolitQuotaError,
    _normalize,
    _Skip,
    build_input,
    cache_path,
    dong_table,
    fetch_month,
    load_key,
    mask,
    month_range,
    parse_body,
    sync,
)

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = datetime.date(2026, 12, 5)
KEY = "MOLITSECRET64" * 5  # 가짜 키(64자 안팎). 출력에 나오면 실패해야 한다.


def _read(name: str) -> str:
    """픽스처 XML 본문."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def _page(items: int, total: int, code: str = "000") -> str:
    """item 개수와 전체 건수만 다른 최소 XML 본문."""
    body = "".join(
        f"<item><sggCd>11590</sggCd><umdNm>신림동</umdNm><dealYear>2006</dealYear>"
        f"<dealMonth>1</dealMonth><dealDay>{n % 28 + 1}</dealDay><dealAmount>100</dealAmount></item>"
        for n in range(items)
    )
    return (
        f"<response><header><resultCode>{code}</resultCode><resultMsg>OK</resultMsg></header>"
        f"<body><items>{body}</items><totalCount>{total}</totalCount></body></response>"
    )


class FakeHttp:
    """URL 마다 준비된 본문을 돌려주는 가짜 transport. 호출 기록을 남긴다."""

    def __init__(self, responder: Any) -> None:
        self.responder = responder
        self.urls: list[str] = []

    def __call__(self, url: str) -> str:
        self.urls.append(url)
        return self.responder(url)


def _no_sleep(_: float) -> None:
    """테스트에서 기다리지 않는다."""


def _param(url: str, name: str) -> str:
    """요청 주소의 질의 값 한 개."""
    from urllib.parse import parse_qs, urlparse

    return parse_qs(urlparse(url).query)[name][0]


# ---------- 응답 읽기 ----------


def test_molit_parse_body_reads_items_and_total() -> None:
    items, total = parse_body(_read("molit_apt.xml"))

    assert total == 2
    assert len(items) == 2
    assert items[0]["umdNm"] == "신림동"
    assert items[1]["cdealType"] == "O"


def test_molit_parse_body_no_data_is_empty() -> None:
    assert parse_body(_page(0, 0, code="03")) == ([], 0)


def test_molit_parse_body_quota_code_raises_quota_error() -> None:
    with pytest.raises(MolitQuotaError):
        parse_body(_read("molit_quota.xml"))


def test_molit_parse_body_other_code_raises_molit_error() -> None:
    with pytest.raises(MolitError) as info:
        parse_body(_page(0, 0, code="30"))
    assert "30" in str(info.value)
    assert not isinstance(info.value, MolitQuotaError)


def test_molit_parse_body_non_xml_raises_molit_error() -> None:
    with pytest.raises(MolitError):
        parse_body("<html>점검 중</html")


# ---------- 받기: 쪽 나눔 · 오류 ----------


def test_molit_fetch_month_pages_until_total(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(molit, "PAGE", 2)

    def respond(url: str) -> str:
        return _page(2, 3) if _param(url, "pageNo") == "1" else _page(1, 3)

    http = FakeHttp(respond)
    rows = fetch_month("apt", "11590", "200601", KEY, http)

    assert len(rows) == 3
    assert [_param(u, "pageNo") for u in http.urls] == ["1", "2"]
    assert all(_param(u, "numOfRows") == "2" for u in http.urls)
    assert all(_param(u, "LAWD_CD") == "11590" and _param(u, "DEAL_YMD") == "200601" for u in http.urls)


def test_molit_fetch_month_hides_key_in_transport_error() -> None:
    def boom(url: str) -> str:
        raise OSError(f"연결 실패 {url}")

    with pytest.raises(MolitError) as info:
        fetch_month("rh", "11590", "200601", KEY, FakeHttp(boom))

    assert KEY not in str(info.value)


def test_molit_fetch_month_http_429_is_quota_error() -> None:
    def limited(url: str) -> str:
        raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)  # type: ignore[arg-type]

    with pytest.raises(MolitQuotaError):
        fetch_month("sh", "11590", "200601", KEY, FakeHttp(limited))


def test_molit_mask_hides_key() -> None:
    assert mask(f"키={KEY}&x", KEY) == "키=***&x"
    assert mask("그대로", "") == "그대로"


def test_molit_load_key_reads_file_and_strips_quotes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DATA_GO_KR_KEY", raising=False)
    env = tmp_path / ".env.local"
    env.write_text(f"OTHER=1\nDATA_GO_KR_KEY='{KEY}'\n", encoding="utf-8")

    assert load_key(env) == KEY


def test_molit_load_key_missing_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DATA_GO_KR_KEY", raising=False)

    with pytest.raises(MolitError):
        load_key(tmp_path / "none.env")


# ---------- 기간 ----------


def test_molit_month_range_inclusive_across_year() -> None:
    assert month_range("202211", "202302")[0] == "202211"
    assert month_range("202211", "202302")[-1] == "202302"
    assert len(month_range("202211", "202302")) == 4
    assert len(month_range("200601", "200601")) == 1


def test_molit_month_range_rejects_outside_2006_2023() -> None:
    with pytest.raises(ValueError):
        month_range("200512", "200601")
    with pytest.raises(ValueError):
        month_range("202401", "202401")


# ---------- 동기화 · 캐시 ----------


def test_molit_sync_writes_deterministic_gzip_and_resumes(tmp_path: Path) -> None:
    http = FakeHttp(lambda url: _page(1, 1))

    first = sync(["sh"], ["11590"], "200601", "200602", KEY, http, TODAY, tmp_path, _no_sleep)
    second = sync(["sh"], ["11590"], "200601", "200602", KEY, http, TODAY, tmp_path, _no_sleep)

    assert first.fetched == {"sh": 2}
    assert second.fetched == {"sh": 0}
    assert second.cached == {"sh": 2}
    assert len(http.urls) == 2
    path = cache_path(tmp_path, "sh", "11590", "200601")
    assert path.name == "11590_200601.json.gz"
    assert path.read_bytes()[4:8] == b"\x00\x00\x00\x00"  # gzip mtime 0
    stored = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
    assert stored["fetched"] == "2026-12-05"
    assert len(stored["rows"]) == 1
    assert KEY not in gzip.decompress(path.read_bytes()).decode("utf-8")


def test_molit_sync_stops_on_quota_and_keeps_cache(tmp_path: Path) -> None:
    def respond(url: str) -> str:
        return _read("molit_quota.xml") if "200602" in url else _page(1, 1)

    report = sync(["apt"], ["11590"], "200601", "200603", KEY, FakeHttp(respond), TODAY, tmp_path, _no_sleep)

    assert report.fetched == {"apt": 1}
    assert "한도" in report.stopped["apt"]
    assert cache_path(tmp_path, "apt", "11590", "200601").is_file()
    assert not cache_path(tmp_path, "apt", "11590", "200603").exists()


def test_molit_sync_budget_stops_without_caching_partial_month(tmp_path: Path) -> None:
    http = FakeHttp(lambda url: _page(1, 1))

    report = sync(
        ["rh"], ["11590", "11620"], "200601", "200601", KEY, http, TODAY, tmp_path, _no_sleep, max_calls=1
    )

    assert report.calls == {"rh": 1}
    assert report.fetched == {"rh": 1}
    assert "예산" in report.stopped["rh"]
    assert cache_path(tmp_path, "rh", "11590", "200601").is_file()
    assert not cache_path(tmp_path, "rh", "11620", "200601").exists()


def test_molit_sync_budget_is_per_kind(tmp_path: Path) -> None:
    http = FakeHttp(lambda url: _page(0, 0, code="03"))

    report = sync(
        ["apt", "sh"],
        ["11590", "11620"],
        "200601",
        "200601",
        KEY,
        http,
        TODAY,
        tmp_path,
        _no_sleep,
        max_calls=1,
    )

    assert report.calls == {"apt": 1, "sh": 1}
    assert report.stopped == {"apt": "호출 예산 1 도달", "sh": "호출 예산 1 도달"}


def test_molit_sync_error_message_never_contains_key(tmp_path: Path) -> None:
    def boom(url: str) -> str:
        raise OSError(f"실패 {url}")

    report = sync(["apt"], ["11590"], "200601", "200601", KEY, FakeHttp(boom), TODAY, tmp_path, _no_sleep)

    assert KEY not in report.stopped["apt"]


# ---------- 정규화 ----------


def _table() -> dict[tuple[str, str], str | None]:
    """아파트 행에서 만든 동 코드 표(신림동 → 1159010400)."""
    apt_rows, _ = parse_body(_read("molit_apt.xml"))
    return dong_table([], apt_rows)


def test_molit_normalize_apt_fields_and_cancel() -> None:
    apt_rows, _ = parse_body(_read("molit_apt.xml"))
    no_lot: Counter[str] = Counter()

    first = _normalize("apt", apt_rows[0], _table(), no_lot)
    second = _normalize("apt", apt_rows[1], _table(), no_lot)

    assert first.use == "아파트"
    assert first.source == "molit"
    assert first.code == "1159010400"
    assert first.date == "2006-01-09"
    assert first.amount == 30000
    assert (first.bon, first.bu, first.san, first.lot_kind) == (710, 0, False, "1")
    assert first.area == 59.9
    assert first.floor == 5
    assert first.cancelled is False
    assert first.land is None
    assert first.built == 2005
    assert first.dong == "신림동"
    assert (second.bon, second.bu, second.san) == (12, 3, True)
    assert second.amount == 25500
    assert second.cancelled is True
    assert not no_lot


def test_molit_normalize_apt_without_lot_kind_is_counted() -> None:
    row = dict(parse_body(_read("molit_apt.xml"))[0][0])
    row["landCd"] = " "
    no_lot: Counter[str] = Counter()

    trade = _normalize("apt", row, _table(), no_lot)

    assert trade.lot_kind == ""
    assert no_lot["지번구분 없음"] == 1


def test_molit_normalize_rh_jibun_masked_and_dong_miss() -> None:
    rows, _ = parse_body(_read("molit_rh.xml"))
    table = _table()
    no_lot: Counter[str] = Counter()

    plain = _normalize("rh", rows[0], table, no_lot)
    masked = _normalize("rh", rows[1], table, no_lot)
    with pytest.raises(_Skip) as miss:
        _normalize("rh", rows[2], table, no_lot)

    assert plain.use == "연립다세대"
    assert plain.code == "1159010400"
    assert (plain.bon, plain.bu, plain.lot_kind, plain.land) == (392, 9, "1", 12.4)
    assert plain.built == 1998
    assert masked.lot_kind == "" and masked.bon == 0
    assert no_lot["지번 가림"] == 1
    assert str(miss.value) == "동 코드 없음"


def test_molit_normalize_sh_is_detached_without_lot() -> None:
    sh_rows, _ = parse_body(_read("molit_sh.xml"))
    no_lot: Counter[str] = Counter()

    trade = _normalize("sh", sh_rows[0], _table(), no_lot)

    assert trade.use == "단독다가구"
    assert trade.code == "1159010400"
    assert trade.lot_kind == ""
    assert trade.land == 150.0
    assert trade.area == 180.5
    assert trade.amount == 12000
    assert no_lot["지번 가림"] == 1


def test_molit_normalize_rejects_bad_date() -> None:
    row = dict(parse_body(_read("molit_apt.xml"))[0][0])
    row["dealDay"] = "31"
    row["dealMonth"] = "2"

    with pytest.raises(_Skip) as info:
        _normalize("apt", row, _table(), Counter())

    assert str(info.value) == "날짜"


# ---------- 동 코드 표 ----------


def test_molit_dong_table_marks_ambiguous_names_none() -> None:
    seoul = [{"CGG_CD": "11590", "STDG_CD": "10400", "STDG_NM": "신림동"}]
    apt = [{"sggCd": "11590", "umdCd": "10500", "umdNm": "신림동"}]

    table = dong_table(seoul, apt)

    assert table[("11590", "신림동")] is None


def test_molit_dong_table_from_seoul_rows() -> None:
    seoul = [{"CGG_CD": "11590", "STDG_CD": "10400", "STDG_NM": " 신림동 "}]

    assert dong_table(seoul, [])[("11590", "신림동")] == "1159010400"


# ---------- 캐시 → 거래 ----------


def test_molit_build_input_reads_cache_and_collects_names(tmp_path: Path) -> None:
    apt_rows, _ = parse_body(_read("molit_apt.xml"))
    rh_rows, _ = parse_body(_read("molit_rh.xml"))
    sh_rows, _ = parse_body(_read("molit_sh.xml"))
    molit._write_cache(cache_path(tmp_path, "apt", "11590", "200601"), "2026-12-05", apt_rows)
    molit._write_cache(cache_path(tmp_path, "rh", "11590", "200601"), "2026-12-04", rh_rows)
    molit._write_cache(cache_path(tmp_path, "sh", "11590", "200601"), "2026-12-05", sh_rows)

    result = build_input(tmp_path, [])

    assert len(result.trades) == 5  # apt 2 + rh 2 + sh 1 (동 코드 없는 rh 1건은 버린다)
    assert result.failures == {"동 코드 없음": 1}
    assert result.fetched_through == "2026-12-05"
    assert "테스트아파트" in result.names and "테스트빌라" in result.names
    assert result.no_lot == {"지번 가림": 2}
