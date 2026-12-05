"""학교위치표준데이터(15021148)를 공공데이터포털 오픈API로 받아 표준 CSV 꼴로 캐시에 쓴다 (F28).

포털 파일 내려받기는 로그인이 필요해 API(`tn_pubr_public_elesch_mskul_lc_api`)로 받는다.
결과는 pipeline.schools 가 읽는 CSV(저장소 밖 캐시)다. 인증키는 `.env.local` 의 DATA_GO_KR_KEY.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import ssl
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from pipeline.schools import CACHE_CSV

ENDPOINT: Final[str] = "https://api.data.go.kr/openapi/tn_pubr_public_elesch_mskul_lc_api"
KEY_ENV: Final[str] = "DATA_GO_KR_KEY"
ENV_FILE: Final[Path] = Path(__file__).resolve().parent.parent / ".env.local"
PAGE_ROWS: Final[int] = 1000
# 표준 CSV 열 이름 ← API 항목 이름
COLUMNS: Final[tuple[tuple[str, str], ...]] = (
    ("학교ID", "schoolId"),
    ("학교명", "schoolNm"),
    ("학교급구분", "schoolSe"),
    ("설립일자", "fondDate"),
    ("설립형태", "fondType"),
    ("본교분교구분", "bnhhSe"),
    ("운영상태", "operSttus"),
    ("소재지지번주소", "lnmadr"),
    ("소재지도로명주소", "rdnmadr"),
    ("시도교육청코드", "cddcCode"),
    ("시도교육청명", "cddcNm"),
    ("교육지원청코드", "edcSport"),
    ("교육지원청명", "edcSportNm"),
    ("생성일자", "creatDate"),
    ("변경일자", "changeDate"),
    ("위도", "latitude"),
    ("경도", "longitude"),
)


def items_to_csv(items: Sequence[Mapping[str, Any]]) -> str:
    """API 항목 목록을 표준데이터 CSV 문자열로 바꾼다.

    Args:
        items: API 응답의 item 목록.

    Returns:
        머리글이 있는 CSV 문자열(학교ID 순).
    """
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([name for name, _ in COLUMNS])
    for item in sorted(items, key=lambda i: str(i.get("schoolId", ""))):
        writer.writerow(["" if item.get(src) is None else str(item.get(src)) for _, src in COLUMNS])
    return buf.getvalue()


def _load_key(env_file: Path) -> str:
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if line.startswith(KEY_ENV + "="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError(f"{KEY_ENV} 가 {env_file} 에 없다")


def _http_get(url: str) -> str:
    ctx = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    with urllib.request.urlopen(url, context=ctx, timeout=60) as resp:
        body: bytes = resp.read()
    return body.decode("utf-8")


def fetch_all(
    key: str, http_get: Callable[[str], str] = _http_get, pause_s: float = 0.2
) -> list[dict[str, Any]]:
    """전 쪽을 받아 item 목록을 돌려준다. 오류 메시지에 키를 넣지 않는다."""
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        params = {"serviceKey": key, "pageNo": page, "numOfRows": PAGE_ROWS, "type": "json"}
        query = urllib.parse.urlencode(params)
        try:
            data = json.loads(http_get(f"{ENDPOINT}?{query}"))
        except Exception as exc:  # noqa: BLE001 — 키가 든 URL 을 내보내지 않으려고 감싼다
            raise RuntimeError(f"{page}쪽 받기 실패: {type(exc).__name__}") from None
        header = data.get("header", {})
        if header.get("resultCode") != "00":
            raise RuntimeError(f"{page}쪽 응답 오류: {header.get('resultCode')} {header.get('resultMsg')}")
        body = data.get("body", {})
        raw_items = body.get("items", [])
        got = raw_items.get("item", []) if isinstance(raw_items, dict) else raw_items
        items.extend(got)
        total = int(body.get("totalCount", 0))
        if not got or len(items) >= total:
            return items
        page += 1
        time.sleep(pause_s)


def main(argv: Sequence[str] | None = None) -> int:
    """API 로 받아 캐시 CSV 를 쓴다."""
    parser = argparse.ArgumentParser(description="학교위치표준데이터 API → 캐시 CSV (F28)")
    parser.add_argument("--out", type=Path, default=CACHE_CSV)
    args = parser.parse_args(argv)
    try:
        items = fetch_all(_load_key(ENV_FILE))
    except RuntimeError as exc:
        print(f"실패: {exc}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(items_to_csv(items), encoding="utf-8")
    print(f"학교 {len(items)}행 → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
