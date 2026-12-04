"""공공데이터포털 전국초중등학교위치표준데이터(15021148)에서 서울 초·중·고 운영 학교만 뽑는다 (F28).

입력은 손으로 내려받은 CSV 한 파일이다(인코딩은 UTF-8 또는 CP949 를 자동으로 알아본다).
파일은 저장소 밖 ~/.cache/seoul-redev-progress/raw/schools/ 에 둔다 — 커밋하지 않는다.
이 모듈은 네트워크를 쓰지 않는다. 파일을 읽는 것은 load_csv, 쓰는 것은 main 뿐이다.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

SOURCE: Final[str] = "공공데이터포털 전국초중등학교위치표준데이터 (15021148, 한국교육시설안전원)"
# 남, 서, 북, 동 — 서울 (SPEC F28 · AC9)
SEOUL_BBOX: Final[tuple[float, float, float, float]] = (37.40, 126.75, 37.72, 127.20)
MAX_BYTES: Final[int] = 1_200_000
REQUIRED_COLUMNS: Final[tuple[str, ...]] = (
    "학교ID",
    "학교명",
    "학교급구분",
    "운영상태",
    "소재지지번주소",
    "소재지도로명주소",
    "위도",
    "경도",
    "변경일자",
)
LEVELS: Final[dict[str, str]] = {"초등학교": "elem", "중학교": "middle", "고등학교": "high"}
OPERATING: Final[str] = "운영"
SEOUL_PREFIX: Final[str] = "서울특별시"
CACHE_CSV: Final[Path] = Path.home() / ".cache" / "seoul-redev-progress" / "raw" / "schools" / "standard.csv"
OUTPUT_PATH: Final[Path] = Path(__file__).resolve().parent.parent / "data" / "schools.json"
COORD_DECIMALS: Final[int] = 6


def decode_csv(raw: bytes) -> str:
    """CSV 바이트를 글자로 바꾼다. UTF-8(BOM 허용)을 먼저 시도하고 안 되면 CP949.

    Args:
        raw: 파일 내용.

    Returns:
        디코딩한 글자열.

    Raises:
        UnicodeDecodeError: UTF-8 도 CP949 도 아닐 때.
    """
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp949")


def _address(row: dict[str, str]) -> str:
    return (row.get("소재지지번주소") or "").strip() or (row.get("소재지도로명주소") or "").strip()


def _parse_float(text: str | None) -> float | None:
    if text is None or not text.strip():
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _scan(raw: bytes) -> tuple[list[dict[str, Any]], list[str], dict[str, int]]:
    """CSV 를 한 번 훑어 학교 목록 · 포함된 행의 변경일자 · 집계를 낸다.

    Raises:
        ValueError: 필수 열이 없거나, 포함된 학교 좌표가 서울 범위 밖일 때.
    """
    reader = csv.DictReader(io.StringIO(decode_csv(raw)))
    fields = reader.fieldnames or []
    missing = [c for c in REQUIRED_COLUMNS if c not in fields]
    if missing:
        raise ValueError(f"필수 열이 없다: {missing}")

    south, west, north, east = SEOUL_BBOX
    schools: list[dict[str, Any]] = []
    changed: list[str] = []
    stats = {"rows": 0, "included": 0, "no_coordinates": 0}
    for row in reader:
        stats["rows"] += 1
        level = LEVELS.get((row.get("학교급구분") or "").strip())
        if level is None or (row.get("운영상태") or "").strip() != OPERATING:
            continue
        if not _address(row).startswith(SEOUL_PREFIX):
            continue
        lat = _parse_float(row.get("위도"))
        lng = _parse_float(row.get("경도"))
        if lat is None or lng is None:
            stats["no_coordinates"] += 1
            continue
        if not (south <= lat <= north and west <= lng <= east):
            raise ValueError(f"서울 범위 밖 좌표: {row.get('학교ID')} {lat},{lng}")
        schools.append(
            {
                "id": (row.get("학교ID") or "").strip(),
                "name": (row.get("학교명") or "").strip(),
                "level": level,
                "lat": round(lat, COORD_DECIMALS),
                "lng": round(lng, COORD_DECIMALS),
            }
        )
        stats["included"] += 1
        if (row.get("변경일자") or "").strip():
            changed.append((row.get("변경일자") or "").strip())
    schools.sort(key=lambda s: s["id"])
    return schools, changed, stats


def parse_schools(raw: bytes) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """CSV 에서 서울 운영 초·중·고만 골라 학교 목록을 만든다.

    Args:
        raw: CSV 파일 내용(UTF-8 또는 CP949).

    Returns:
        (학교 목록, 집계). 학교 목록은 {"id","name","level","lat","lng"} 이고
        id 오름차순. 집계는 {"rows", "included", "no_coordinates"}.

    Raises:
        ValueError: 필수 열이 없거나, 포함된 학교 좌표가 서울 범위 밖일 때.
    """
    schools, _, stats = _scan(raw)
    return schools, stats


def build_document(raw: bytes) -> dict[str, Any]:
    """학교 목록을 data/schools.json 꼴로 만든다.

    as_of 는 포함된 학교 행의 변경일자 가운데 가장 늦은 날짜다(없으면 빈 문자열).

    Args:
        raw: CSV 파일 내용.

    Returns:
        {"source", "as_of", "schools"} 사전.
    """
    schools, changed, _ = _scan(raw)
    return {"source": SOURCE, "as_of": max(changed) if changed else "", "schools": schools}


def serialize(document: dict[str, Any]) -> bytes:
    """같은 내용이면 같은 바이트가 나오도록 직렬화한다.

    Args:
        document: build_document 가 만든 사전.

    Returns:
        UTF-8 바이트(끝 줄바꿈 포함).
    """
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=1)
    return (text + "\n").encode("utf-8")


def check_output(path: Path) -> list[str]:
    """커밋된 학교 파일을 점검한다 (스키마 · 범위 · 정렬 · 크기 · 바이트 재현).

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
    if set(data) != {"source", "as_of", "schools"}:
        problems.append(f"최상위 키가 다르다: {sorted(data)}")
    schools = data.get("schools", [])
    if not schools:
        problems.append("학교가 없다")
    ids = [s.get("id") for s in schools]
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        problems.append("정렬·중복 점검 실패 (id 오름차순, 중복 없음이어야 한다)")
    south, west, north, east = SEOUL_BBOX
    for s in schools:
        if set(s) != {"id", "name", "level", "lat", "lng"}:
            problems.append(f"학교 키가 다르다: {sorted(s)}")
            break
        if s["level"] not in LEVELS.values():
            problems.append(f"level 이 잘못됐다: {s['level']}")
            break
        if not (south <= s["lat"] <= north and west <= s["lng"] <= east):
            problems.append(f"서울 범위 밖: {s['id']}")
            break
        if round(s["lat"], COORD_DECIMALS) != s["lat"] or round(s["lng"], COORD_DECIMALS) != s["lng"]:
            problems.append(f"좌표 자릿수 초과: {s['id']}")
            break
    if serialize(data) != raw:
        problems.append("바이트 재현 실패 (정렬·직렬화가 다르다)")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    """학교 CSV 를 읽어 data/schools.json 을 쓰거나 점검한다.

    Args:
        argv: 명령행 인자. None 이면 sys.argv.

    Returns:
        종료 코드. 0 정상, 1 실패.
    """
    parser = argparse.ArgumentParser(description="서울 초·중·고 위치 (F28)")
    parser.add_argument("--csv", type=Path, default=CACHE_CSV, help="내려받은 표준데이터 CSV 경로")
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

    if not args.csv.exists():
        print(
            f"CSV 가 없다: {args.csv}\n"
            "공공데이터포털(15021148)의 CSV 파일을 손으로 내려받아 이 경로에 두거나 --csv 로 지정한다.",
            file=sys.stderr,
        )
        return 1
    raw = args.csv.read_bytes()
    document = build_document(raw)
    stats = _scan(raw)[2]
    data = serialize(document)
    if len(data) > MAX_BYTES:
        print(f"크기 초과: {len(data)} bytes > {MAX_BYTES}", file=sys.stderr)
        return 1
    OUTPUT_PATH.write_bytes(data)
    by_level = {
        lv: sum(1 for s in document["schools"] if s["level"] == lv) for lv in ("elem", "middle", "high")
    }
    print(
        f"학교 {len(document['schools'])} (초 {by_level['elem']} · 중 {by_level['middle']} · "
        f"고 {by_level['high']}) · 좌표 없음 {stats['no_coordinates']} · "
        f"기준일 {document['as_of']} · {len(data)} bytes → {OUTPUT_PATH}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
