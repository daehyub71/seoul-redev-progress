"""서울 열린데이터광장 파일을 내려받아 캐시에 두는 모듈.

목록 페이지(HTML)에서 최신 파일을 고르고, 수정일과 이름이 기록과 같으면 내려받지 않는다.
네트워크 호출은 Transport 를 통해서만 한다. 테스트는 가짜 transport 를 넣는다.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import ssl
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

Transport = Callable[[str, Mapping[str, str] | None], bytes]
"""(url, form 또는 None) -> 응답 본문. form 이 있으면 POST."""

LIST_URL_TEMPLATE: Final = "https://data.seoul.go.kr/dataList/{inf_id}/F/1/datasetView.do"
DOWNLOAD_URL: Final = "https://datafile.seoul.go.kr/bigfile/iot/inf/nio_download.do?&useCache=false"
REFERER: Final = "https://data.seoul.go.kr/"
USER_AGENT: Final = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
TIMEOUT_SECONDS: Final = 120
XLSX_MAGIC: Final = b"PK\x03\x04"
DATASETS: Final = {"status": ("OA-22856", ".xlsx"), "boundary": ("OA-22712", ".zip")}
DEFAULT_CACHE: Final = Path.home() / ".cache" / "seoul-redev-progress" / "raw"
VERSIONS_FILE: Final = "versions.json"
SYSTEM_CA_BUNDLE: Final = Path("/etc/ssl/cert.pem")

_INPUT_RE: Final = re.compile(r"<input\b[^>]*>", re.IGNORECASE)
_ATTR_RE: Final = re.compile(r'([\w-]+)\s*=\s*"([^"]*)"')
_FILE_RE: Final = re.compile(
    r"""title="(?P<name>[^"]+)"[^>]*?onclick="javascript:downloadFile\('(?P<seq>\d+)'\)""",
    re.DOTALL,
)
_DATE_RE: Final = re.compile(r"(\d{4})\.(\d{1,2})\.(\d{1,2})\.")


class FetchError(RuntimeError):
    """목록을 읽지 못했거나 내려받기가 실패했을 때 던지는 오류."""


@dataclass(frozen=True)
class RemoteFile:
    """목록에 있는 파일 한 개.

    Attributes:
        seq: 내려받기 번호(downloadFile 인자).
        name: 파일 이름.
        modified: 목록에 적힌 수정일. 없으면 None.
    """

    seq: int
    name: str
    modified: datetime.date | None


@dataclass(frozen=True)
class FileList:
    """목록 페이지를 읽은 결과.

    Attributes:
        inf_id: 자료 ID (예: OA-22856).
        inf_seq: 내려받기 요청에 넣는 infSeq 값(frmFile 안의 값).
        files: 파일 목록.
    """

    inf_id: str
    inf_seq: str
    files: tuple[RemoteFile, ...]


@dataclass(frozen=True)
class SyncResult:
    """sync 결과.

    Attributes:
        path: 캐시에 있는 파일 경로.
        name: 원본 파일 이름.
        modified: 수정일. 없으면 None.
        changed: 이번 실행에서 새로 내려받았으면 True.
    """

    path: Path
    name: str
    modified: datetime.date | None
    changed: bool


def _form_inputs(html: str) -> dict[str, str]:
    """frmFile 폼 안의 hidden input 값을 읽는다. 폼이 없으면 FetchError."""
    start = html.find('name="frmFile"')
    if start < 0:
        start = html.find('id="frmFile"')
    if start < 0:
        raise FetchError("목록 페이지에서 frmFile 폼을 찾지 못했다")
    end = html.find("</form>", start)
    segment = html[start:end] if end >= 0 else html[start:]
    values: dict[str, str] = {}
    for tag in _INPUT_RE.findall(segment):
        attrs = dict(_ATTR_RE.findall(tag))
        if "name" in attrs and "value" in attrs:
            values[attrs["name"]] = attrs["value"]
    return values


def _parse_date(text: str) -> datetime.date | None:
    """'2026.09.10.' 형식을 날짜로 바꾼다. 못 읽으면 None."""
    match = _DATE_RE.search(text)
    if match is None:
        return None
    try:
        return datetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def parse_file_list(html: str, inf_id: str) -> FileList:
    """목록 페이지 HTML 에서 infSeq 와 파일 목록을 읽는다.

    Args:
        html: 목록 페이지 본문(UTF-8 로 디코드한 문자열).
        inf_id: 자료 ID.

    Returns:
        FileList.

    Raises:
        FetchError: frmFile 의 infSeq 를 못 읽거나 파일이 하나도 없는 경우.
    """
    inputs = _form_inputs(html)
    inf_seq = inputs.get("infSeq")
    if not inf_seq:
        raise FetchError("frmFile 폼에서 infSeq 를 읽지 못했다")

    files: list[RemoteFile] = []
    seen: set[int] = set()
    matches = list(_FILE_RE.finditer(html))
    for index, match in enumerate(matches):
        seq = int(match.group("seq"))
        if seq in seen:
            continue
        seen.add(seq)
        end = matches[index + 1].start() if index + 1 < len(matches) else len(html)
        modified = _parse_date(html[match.end() : end])
        files.append(RemoteFile(seq=seq, name=match.group("name"), modified=modified))
    if not files:
        raise FetchError(f"목록 페이지에서 파일을 찾지 못했다 ({inf_id})")
    return FileList(inf_id=inf_id, inf_seq=inf_seq, files=tuple(files))


def pick_latest(files: Sequence[RemoteFile], suffix: str) -> RemoteFile:
    """확장자가 맞는 파일 가운데 수정일이 가장 늦은 것을 고른다(같으면 번호가 큰 것).

    Args:
        files: 파일 목록.
        suffix: 확장자 (예: ".xlsx").

    Returns:
        고른 파일.

    Raises:
        FetchError: 맞는 파일이 없는 경우.
    """
    candidates = [f for f in files if f.name.lower().endswith(suffix.lower())]
    if not candidates:
        raise FetchError(f"목록에 {suffix} 파일이 없다")
    return max(candidates, key=lambda f: (f.modified or datetime.date.min, f.seq))


def _load_versions(cache_dir: Path) -> dict[str, dict[str, object]]:
    """versions.json 을 읽는다. 없으면 빈 기록."""
    path = cache_dir / VERSIONS_FILE
    if not path.exists():
        return {}
    data: dict[str, dict[str, object]] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _write_atomic(path: Path, data: bytes) -> None:
    """임시 파일에 쓴 뒤 이름을 바꾼다."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def sync(key: str, cache_dir: Path, transport: Transport) -> SyncResult:
    """자료 하나를 캐시와 맞춘다. 목록의 최신 파일이 기록과 같으면 내려받지 않는다.

    Args:
        key: DATASETS 의 키 ("status" 또는 "boundary").
        cache_dir: 캐시 디렉토리.
        transport: 네트워크 호출 함수.

    Returns:
        SyncResult.

    Raises:
        FetchError: 목록 읽기 실패, 내려받기 응답이 xlsx/zip 이 아닌 경우.
    """
    inf_id, suffix = DATASETS[key]
    listing = transport(LIST_URL_TEMPLATE.format(inf_id=inf_id), None)
    flist = parse_file_list(listing.decode("utf-8", errors="replace"), inf_id)
    chosen = pick_latest(flist.files, suffix)

    cache_dir.mkdir(parents=True, exist_ok=True)
    versions = _load_versions(cache_dir)
    modified_iso = chosen.modified.isoformat() if chosen.modified else None
    record = versions.get(key)
    if record is not None and record.get("name") == chosen.name and record.get("modified") == modified_iso:
        cached = cache_dir / str(record.get("file", ""))
        if record.get("file") and cached.is_file():
            return SyncResult(path=cached, name=chosen.name, modified=chosen.modified, changed=False)

    body = transport(DOWNLOAD_URL, {"infId": inf_id, "seq": str(chosen.seq), "infSeq": flist.inf_seq})
    if not body.startswith(XLSX_MAGIC):
        raise FetchError(f"내려받기 응답이 파일이 아니다 ({chosen.name}): 목록 번호·infSeq 를 확인한다")

    stamp = chosen.modified.strftime("%Y%m%d") if chosen.modified else "unknown"
    filename = f"{key}_{stamp}{suffix}"
    _write_atomic(cache_dir / filename, body)
    versions[key] = {
        "name": chosen.name,
        "modified": modified_iso,
        "seq": chosen.seq,
        "file": filename,
    }
    _write_atomic(
        cache_dir / VERSIONS_FILE,
        (json.dumps(versions, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode("utf-8"),
    )
    return SyncResult(path=cache_dir / filename, name=chosen.name, modified=chosen.modified, changed=True)


def ssl_context(system_bundle: Path = SYSTEM_CA_BUNDLE) -> ssl.SSLContext:
    """인증서 검증을 켠 SSL 문맥을 만든다.

    python.org 배포판 파이썬은 자체 인증서 묶음이 비어 있어 기본 문맥으로는 검증에 실패한다.
    `SSL_CERT_FILE` 이 없고 시스템 묶음이 있으면 시스템 묶음을 쓴다. 검증을 끄지는 않는다.

    Args:
        system_bundle: 시스템 인증서 묶음 경로.

    Returns:
        검증이 켜진 SSL 문맥.
    """
    if not os.environ.get("SSL_CERT_FILE") and system_bundle.is_file():
        return ssl.create_default_context(cafile=str(system_bundle))
    return ssl.create_default_context()


def urllib_transport(url: str, form: Mapping[str, str] | None) -> bytes:
    """표준 라이브러리 urllib 으로 요청한다. 기본 transport.

    Args:
        url: 요청 주소.
        form: 있으면 POST 본문(form 필드).

    Returns:
        응답 본문.

    Raises:
        FetchError: 네트워크 오류.
    """
    data = urllib.parse.urlencode(form).encode("ascii") if form is not None else None
    headers = {"User-Agent": USER_AGENT, "Referer": REFERER}
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=ssl_context()) as response:
            body: bytes = response.read()
            return body
    except OSError as exc:
        raise FetchError(f"네트워크 오류: {url}: {exc}") from exc


def main(argv: Sequence[str] | None = None) -> int:
    """두 자료를 캐시와 맞춘다. 자료마다 한 줄씩 출력한다.

    Args:
        argv: 명령행 인자. None 이면 sys.argv 를 쓴다.

    Returns:
        종료 코드(성공 0, 실패 1).
    """
    parser = argparse.ArgumentParser(description="서울 열린데이터광장 원본 내려받기")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE, help="캐시 디렉토리")
    args = parser.parse_args(argv)
    status = 0
    for key in DATASETS:
        try:
            result = sync(key, args.cache, urllib_transport)
        except FetchError as exc:
            print(f"{key}: 실패 — {exc}", file=sys.stderr)
            status = 1
            continue
        action = "내려받음" if result.changed else "변경 없음"
        modified = result.modified.isoformat() if result.modified else "수정일 없음"
        print(f"{key}: {action} — {result.name} ({modified}) -> {result.path}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
