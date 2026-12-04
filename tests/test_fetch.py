"""pipeline.fetch 테스트. 네트워크는 쓰지 않고 가짜 transport 를 쓴다."""

from __future__ import annotations

import datetime
import json
import urllib.request
from collections.abc import Mapping
from pathlib import Path

import pytest

from pipeline import fetch
from pipeline.fetch import FetchError, RemoteFile, parse_file_list, pick_latest, sync

XLSX_BODY = b"PK\x03\x04" + b"fake xlsx body"
ERROR_BODY = "<html><script>alert('잘못된 접근입니다.');</script></html>".encode()
LIST_URL = "https://data.seoul.go.kr/dataList/OA-22856/F/1/datasetView.do"
DOWNLOAD_URL = "https://datafile.seoul.go.kr/bigfile/iot/inf/nio_download.do?&useCache=false"


def listing_html(inf_seq: str, files: list[tuple[str, int, str]]) -> str:
    """목록 페이지 조각을 만든다. files 는 (이름, 번호, 수정일 'YYYY.MM.DD.') 목록.

    다른 form 에도 infSeq 가 있는 함정을 일부러 넣는다(앞쪽 form 의 값 9).
    """
    rows = "".join(
        f'<tr><td><span title="{name}" onclick="javascript:downloadFile(\'{seq}\')">{name}</span></td>'
        f"<td>3.2MB</td><td>{modified}</td>"
        f"<td><button onclick=\"javascript:downloadFile('{seq}')\">다운로드</button></td></tr>"
        for name, seq, modified in files
    )
    return (
        "<html><body>"
        '<form name="other" id="other"><input type="hidden" name="infSeq" value="9"/></form>'
        f"<table>{rows}</table>"
        '<form name="frmFile" id="frmFile">'
        '<input type="hidden" name="infId" value="OA-22856"/>'
        f'<input type="hidden" name="infSeq" value="{inf_seq}"/>'
        "</form></body></html>"
    )


class FakeSeoul:
    """목록 페이지와 내려받기 응답을 흉내 낸다. 호출 기록을 남긴다."""

    def __init__(self, html: str, download: bytes = XLSX_BODY) -> None:
        self.html = html
        self.download = download
        self.calls: list[tuple[str, dict[str, str] | None]] = []

    def __call__(self, url: str, form: Mapping[str, str] | None) -> bytes:
        self.calls.append((url, dict(form) if form is not None else None))
        if form is None:
            return self.html.encode("utf-8")
        return self.download

    def downloads(self) -> list[dict[str, str] | None]:
        return [form for url, form in self.calls if url == DOWNLOAD_URL]


STATUS_FILES = [
    ("(25년 12월기준) 서울시 정비사업 추진현황.xlsx", 1, "2025.12.10."),
    ("★(26년 6월기준) 서울시 정비사업 추진현황.xlsx", 2, "2026.09.10."),
    ("안내문.pdf", 3, "2026.10.01."),
]


def test_parse_file_list_reads_form_and_files() -> None:
    flist = parse_file_list(listing_html("2", STATUS_FILES), "OA-22856")
    assert flist.inf_id == "OA-22856"
    assert flist.inf_seq == "2"
    assert [f.seq for f in flist.files] == [1, 2, 3]
    assert flist.files[1].name == "★(26년 6월기준) 서울시 정비사업 추진현황.xlsx"
    assert flist.files[1].modified == datetime.date(2026, 9, 10)


def test_parse_file_list_without_form_raises() -> None:
    with pytest.raises(FetchError):
        parse_file_list("<html><body>목록 없음</body></html>", "OA-22856")


def test_parse_file_list_without_files_raises() -> None:
    with pytest.raises(FetchError):
        parse_file_list(listing_html("2", []), "OA-22856")


def test_pick_latest_filters_by_suffix_and_picks_newest() -> None:
    files = (
        RemoteFile(1, "a.xlsx", datetime.date(2026, 3, 1)),
        RemoteFile(2, "b.xlsx", datetime.date(2026, 9, 10)),
        RemoteFile(3, "c.pdf", datetime.date(2026, 12, 1)),
    )
    assert pick_latest(files, ".xlsx").seq == 2


def test_pick_latest_tie_prefers_larger_seq() -> None:
    files = (
        RemoteFile(4, "x.xlsx", datetime.date(2026, 9, 10)),
        RemoteFile(7, "y.xlsx", datetime.date(2026, 9, 10)),
    )
    assert pick_latest(files, ".xlsx").seq == 7


def test_pick_latest_none_matching_raises() -> None:
    with pytest.raises(FetchError):
        pick_latest((RemoteFile(1, "a.pdf", None),), ".xlsx")


def test_sync_downloads_first_time_and_skips_second(tmp_path: Path) -> None:
    cache = tmp_path / "raw"
    fake = FakeSeoul(listing_html("2", STATUS_FILES))
    first = sync("status", cache, fake)
    assert first.changed is True
    assert first.name == "★(26년 6월기준) 서울시 정비사업 추진현황.xlsx"
    assert first.modified == datetime.date(2026, 9, 10)
    assert first.path == cache / "status_20260910.xlsx"
    assert first.path.read_bytes() == XLSX_BODY

    assert fake.downloads() == [{"infId": "OA-22856", "seq": "2", "infSeq": "2"}]
    record = json.loads((cache / "versions.json").read_text(encoding="utf-8"))
    assert record["status"]["file"] == "status_20260910.xlsx"
    assert record["status"]["seq"] == 2

    second = sync("status", cache, fake)
    assert second.changed is False
    assert second.path == first.path
    assert len(fake.downloads()) == 1


def test_sync_downloads_again_when_listed_date_changes(tmp_path: Path) -> None:
    cache = tmp_path / "raw"
    sync("status", cache, FakeSeoul(listing_html("2", STATUS_FILES)))

    updated = [
        ("★(26년 6월기준) 서울시 정비사업 추진현황.xlsx", 2, "2026.12.01."),
    ]
    fake = FakeSeoul(listing_html("2", updated))
    result = sync("status", cache, fake)
    assert result.changed is True
    assert result.path == cache / "status_20261201.xlsx"
    assert result.path.read_bytes() == XLSX_BODY
    assert len(fake.downloads()) == 1


def test_sync_error_response_keeps_existing_file_and_record(tmp_path: Path) -> None:
    cache = tmp_path / "raw"
    good = sync("status", cache, FakeSeoul(listing_html("2", STATUS_FILES)))
    before = (cache / "versions.json").read_text(encoding="utf-8")

    updated = [("★(26년 6월기준) 서울시 정비사업 추진현황.xlsx", 2, "2026.12.01.")]
    with pytest.raises(FetchError):
        sync("status", cache, FakeSeoul(listing_html("2", updated), download=ERROR_BODY))

    assert good.path.read_bytes() == XLSX_BODY
    assert (cache / "versions.json").read_text(encoding="utf-8") == before
    assert not (cache / "status_20261201.xlsx").exists()


def test_urllib_transport_sends_referer_and_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class FakeResponse:
        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return b"ok"

    def fake_urlopen(req: urllib.request.Request, timeout: float, context: object = None) -> FakeResponse:
        captured["context"] = context
        captured["url"] = req.full_url
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["data"] = req.data
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(fetch.urllib.request, "urlopen", fake_urlopen)
    body = fetch.urllib_transport(DOWNLOAD_URL, {"infId": "OA-22856", "seq": "2"})
    assert body == b"ok"
    headers = captured["headers"]
    assert isinstance(headers, dict)
    assert headers["referer"] == "https://data.seoul.go.kr/"
    assert "mozilla" in headers["user-agent"].lower()
    assert captured["timeout"] == 120
    assert captured["data"] == b"infId=OA-22856&seq=2"


def test_main_syncs_both_datasets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_transport(url: str, form: Mapping[str, str] | None) -> bytes:
        if form is None:
            inf_id = url.split("/dataList/")[1].split("/")[0]
            if inf_id == "OA-22856":
                return listing_html("2", STATUS_FILES).encode("utf-8")
            return listing_html("5", [("서울시 행정경계.zip", 4, "2026.06.01.")]).encode("utf-8")
        return XLSX_BODY if form["infId"] == "OA-22856" else b"PK\x03\x04zip"

    monkeypatch.setattr(fetch, "urllib_transport", fake_transport)
    code = fetch.main(["--cache", str(tmp_path / "raw")])
    out = capsys.readouterr().out
    assert code == 0
    assert "status" in out and "boundary" in out
    assert (tmp_path / "raw" / "boundary_20260601.zip").exists()


def test_fetch_ssl_context_keeps_verification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """시스템 묶음을 쓰든 기본을 쓰든 인증서 검증은 늘 켜져 있다."""
    import ssl

    from pipeline.fetch import ssl_context

    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    missing = ssl_context(tmp_path / "none.pem")
    assert missing.verify_mode == ssl.CERT_REQUIRED and missing.check_hostname
    system = Path("/etc/ssl/cert.pem")
    if system.is_file():
        ctx = ssl_context(system)
        assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
        assert ctx.cert_store_stats()["x509_ca"] > 0
