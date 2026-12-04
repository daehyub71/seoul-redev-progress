"""서울 정비사업 지도 M0 실측 스크립트.

표준 라이브러리만 쓴다. 입력은 모두 로컬 파일이며 네트워크를 쓰지 않는다.
  - 서울시 정비사업 추진현황 엑셀(26년 6월), 서울플랜+ 도시계획사업 SHP(UQ120) 와 코드정의표
  - sudogwon-onbid 의 주소 색인(AddrIndex)·공매 피드, seoul-rail-progress 의 철도 새 역
결과는 ~/.cache/seoul-redev-progress/m0_measure.json 에 쓰고, 측정별 요약을 표준 출력에 낸다.
"""

from __future__ import annotations

import io
import json
import math
import re
import statistics
import struct
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------- 경로
CACHE = Path("/Users/sunchulkim/.cache/seoul-redev-progress")
RAW = CACHE / "raw"
XLSX_PATH = RAW / "redev_status_202606.xlsx"
ZIP_PATH = RAW / "uq120_202609.zip"
ONBID_DIR = Path("/Users/sunchulkim/youtube_src/sudogwon-onbid")
ITEMS_PATH = ONBID_DIR / "data/feed/items.json"
RAIL_PATH = Path("/Users/sunchulkim/youtube_src/seoul-rail-progress/public/data/stations.json")
OUT_PATH = CACHE / "m0_measure.json"
SIDO = "서울특별시"

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
EARTH_R = 6371008.8

# 서울 자치구 행정코드(시군구 5자리) → 이름
SGG_NAME: dict[str, str] = {
    "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구",
    "11215": "광진구", "11230": "동대문구", "11260": "중랑구", "11290": "성북구",
    "11305": "강북구", "11320": "도봉구", "11350": "노원구", "11380": "은평구",
    "11410": "서대문구", "11440": "마포구", "11470": "양천구", "11500": "강서구",
    "11530": "구로구", "11545": "금천구", "11560": "영등포구", "11590": "동작구",
    "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구",
    "11740": "강동구",
}

# 엑셀 열 배치(0부터 세는 열 번호). 머리글 병합(1~4행) 기준으로 확정했다.
XLSX_COLS: dict[int, str] = {
    0: "code", 1: "seq", 2: "gu", 3: "zone", 4: "loc1", 5: "loc2",
    6: "pub", 7: "gen", 8: "biz", 9: "stage", 10: "old_hh",
    11: "d_zone_first", 12: "d_zone_final", 13: "d_committee", 14: "d_union",
    15: "d_arch", 16: "d_plan_first", 17: "d_plan_final", 18: "d_disp_first",
    19: "d_disp_final", 20: "d_move_start", 21: "d_move_end", 22: "d_start",
    23: "hh_total", 24: "hh_sale", 25: "hh_rent",
}
DATE_COLS: list[str] = [
    "d_zone_first", "d_zone_final", "d_committee", "d_union", "d_arch",
    "d_plan_first", "d_plan_final", "d_disp_first", "d_disp_final",
    "d_move_start", "d_move_end", "d_start",
]

# 대상 분류 코드 (SCLAS_CL 기준)
CAT_REDEV_RECON = {"BZ102", "BZ103", "BZ104", "BZ105"}  # 재개발·재건축
CAT_SHINTONG = {"BZ101"}  # 신속통합기획
CAT_MOA_TOWN = {"BZ201"}  # 모아타운
CAT_BROAD = CAT_REDEV_RECON | CAT_SHINTONG | CAT_MOA_TOWN  # 재개발·재건축·신통·모아타운


# ================================================================ 좌표 변환
# Bessel 1841 타원체 + TM (EPSG:5174, Korea 1985 Modified Central Belt)
A_B = 6377397.155
F_B = 1 / 299.1528128
E2_B = F_B * (2 - F_B)
EP2_B = E2_B / (1 - E2_B)
K0 = 1.0
LON0 = math.radians(127.0028902777778)
LAT0 = math.radians(38.0)
FE = 200000.0
FN = 500000.0

# WGS84 타원체
A_W = 6378137.0
F_W = 1 / 298.257223563
E2_W = F_W * (2 - F_W)

# towgs84 = -115.80, 474.99, 674.11, 1.16, -2.31, -1.63, 6.43 (position vector 규약)
DX, DY, DZ = -115.80, 474.99, 674.11
AS_TO_RAD = math.pi / (180 * 3600)
RX, RY, RZ = 1.16 * AS_TO_RAD, -2.31 * AS_TO_RAD, -1.63 * AS_TO_RAD
SCALE = 6.43e-6


def _meridian_arc(phi: float) -> float:
    """Bessel 타원체의 자오선 호장(m)을 구한다.

    Args:
        phi: 위도(라디안).

    Returns:
        자오선 호장(m).
    """
    e2 = E2_B
    return A_B * (
        (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256) * phi
        - (3 * e2 / 8 + 3 * e2**2 / 32 + 45 * e2**3 / 1024) * math.sin(2 * phi)
        + (15 * e2**2 / 256 + 45 * e2**3 / 1024) * math.sin(4 * phi)
        - (35 * e2**3 / 3072) * math.sin(6 * phi)
    )


def tm_inverse(x: float, y: float) -> tuple[float, float]:
    """TM 평면 좌표(EPSG:5174)를 Bessel 위경도(라디안)로 바꾼다.

    Args:
        x: 동쪽 좌표(m).
        y: 북쪽 좌표(m).

    Returns:
        (위도, 경도) 라디안.
    """
    e2 = E2_B
    m = _meridian_arc(LAT0) + (y - FN) / K0
    mu = m / (A_B * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    phi1 = (
        mu
        + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu)
        + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
        + (151 * e1**3 / 96) * math.sin(6 * mu)
        + (1097 * e1**4 / 512) * math.sin(8 * mu)
    )
    sin1, cos1, tan1 = math.sin(phi1), math.cos(phi1), math.tan(phi1)
    n1 = A_B / math.sqrt(1 - e2 * sin1**2)
    r1 = A_B * (1 - e2) / (1 - e2 * sin1**2) ** 1.5
    t1 = tan1**2
    c1 = EP2_B * cos1**2
    d = (x - FE) / (n1 * K0)
    lat = phi1 - (n1 * tan1 / r1) * (
        d**2 / 2
        - (5 + 3 * t1 + 10 * c1 - 4 * c1**2 - 9 * EP2_B) * d**4 / 24
        + (61 + 90 * t1 + 298 * c1 + 45 * t1**2 - 252 * EP2_B - 3 * c1**2) * d**6 / 720
    )
    lon = LON0 + (
        d
        - (1 + 2 * t1 + c1) * d**3 / 6
        + (5 - 2 * c1 + 28 * t1 - 3 * c1**2 + 8 * EP2_B + 24 * t1**2) * d**5 / 120
    ) / cos1
    return lat, lon


def epsg5174_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """EPSG:5174 평면 좌표를 WGS84 (경도, 위도) 도 단위로 바꾼다.

    Args:
        x: 5174 동쪽 좌표(m).
        y: 5174 북쪽 좌표(m).

    Returns:
        (경도 lng, 위도 lat), 도 단위.
    """
    lat_b, lon_b = tm_inverse(x, y)
    sin_b = math.sin(lat_b)
    n_b = A_B / math.sqrt(1 - E2_B * sin_b**2)
    gx = n_b * math.cos(lat_b) * math.cos(lon_b)
    gy = n_b * math.cos(lat_b) * math.sin(lon_b)
    gz = n_b * (1 - E2_B) * sin_b
    # 7 매개변수 (position vector)
    sc = 1 + SCALE
    wx = DX + sc * (gx - RZ * gy + RY * gz)
    wy = DY + sc * (RZ * gx + gy - RX * gz)
    wz = DZ + sc * (-RY * gx + RX * gy + gz)
    # 지심 직교좌표 → WGS84 위경도 (반복)
    p = math.hypot(wx, wy)
    lat = math.atan2(wz, p * (1 - E2_W))
    for _ in range(10):
        n_w = A_W / math.sqrt(1 - E2_W * math.sin(lat) ** 2)
        lat = math.atan2(wz + E2_W * n_w * math.sin(lat), p)
    lon = math.atan2(wy, wx)
    return math.degrees(lon), math.degrees(lat)


def haversine_m(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    """두 WGS84 점 사이 대원 거리(m).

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
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(math.sqrt(a))


# ================================================================ 엑셀
def _col_index(ref: str) -> int:
    """셀 참조(예: 'AB12')의 열 번호를 0부터 센 값으로 준다.

    Args:
        ref: 셀 주소.

    Returns:
        0 기준 열 번호.
    """
    letters = re.match(r"[A-Z]+", ref).group(0)  # type: ignore[union-attr]
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx_grid(data: bytes) -> dict[int, dict[int, str]]:
    """xlsx 첫 시트를 {행: {열: 값}} 으로 읽는다(sharedStrings 사용).

    Args:
        data: xlsx 파일 바이트.

    Returns:
        행 번호(1 기준) → 열 번호(0 기준) → 문자열 값.
    """
    zf = zipfile.ZipFile(io.BytesIO(data))
    sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    sst = ["".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t"))
           for si in sst_root.findall("m:si", NS)]
    sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    grid: dict[int, dict[int, str]] = {}
    for row in sheet.findall(".//m:sheetData/m:row", NS):
        rn = int(row.get("r", "0"))
        for c in row.findall("m:c", NS):
            t = c.get("t")
            v = c.find("m:v", NS)
            if t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(f"{{{NS['m']}}}t"))
            elif v is None or v.text is None:
                continue
            elif t == "s":
                val = sst[int(v.text)]
            else:
                val = v.text
            grid.setdefault(rn, {})[_col_index(c.get("r", "A1"))] = val.strip()
    return grid


def excel_serial_to_iso(text: str) -> str | None:
    """엑셀 일련번호(1899-12-30 기준) 문자열을 ISO 날짜로 바꾼다. 0·빈칸은 None.

    Args:
        text: 셀 문자열.

    Returns:
        'YYYY-MM-DD' 또는 None.
    """
    if not text:
        return None
    try:
        serial = float(text)
    except ValueError:
        return text if re.match(r"\d{4}-\d{2}-\d{2}", text) else None
    if serial <= 0:
        return None
    return (date(1899, 12, 30) + timedelta(days=int(serial))).isoformat()


def load_excel(data: bytes) -> list[dict[str, Any]]:
    """정비사업 엑셀의 자료 행을 dict 목록으로 만든다. 자료 행 = 구역명이 있는 5행 이후.

    Args:
        data: xlsx 파일 바이트.

    Returns:
        행별 dict. 날짜 열은 ISO 문자열(없으면 None), 나머지는 문자열.
    """
    grid = read_xlsx_grid(data)
    rows: list[dict[str, Any]] = []
    for rn in sorted(grid):
        if rn < 5:
            continue
        cells = grid[rn]
        if not cells.get(3):
            continue
        rec: dict[str, Any] = {"row": rn}
        for idx, name in XLSX_COLS.items():
            raw = cells.get(idx, "")
            if name in DATE_COLS:
                rec[name] = excel_serial_to_iso(raw)
            else:
                rec[name] = raw
        rows.append(rec)
    return rows


def measure_excel(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """측정 1: 엑셀 기본 집계.

    Args:
        rows: load_excel 결과.

    Returns:
        JSON 으로 쓸 집계 dict.
    """
    n = len(rows)

    def fill(key: str) -> float:
        return round(sum(1 for r in rows if r[key]) / n, 4) if n else 0.0

    cross: dict[str, dict[str, int]] = {}
    for r in rows:
        cross.setdefault(r["stage"] or "(빈칸)", {}).setdefault(r["biz"] or "(빈칸)", 0)
        cross[r["stage"] or "(빈칸)"][r["biz"] or "(빈칸)"] += 1
    hh_filled = sum(1 for r in rows if r["hh_total"] not in ("", "0"))
    out: dict[str, Any] = {
        "data_rows": n,
        "columns": [XLSX_COLS[i] for i in sorted(XLSX_COLS)],
        "pub_공공민간": dict(Counter(r["pub"] for r in rows).most_common()),
        "gen_일반재촉": dict(Counter(r["gen"] for r in rows).most_common()),
        "biz_사업유형": dict(Counter(r["biz"] for r in rows).most_common()),
        "stage_사업추진단계": dict(Counter(r["stage"] for r in rows).most_common()),
        "stage_x_biz": cross,
        "date_fill_rate": {c: fill(c) for c in DATE_COLS},
        "hh_total_fill_rate": round(hh_filled / n, 4) if n else 0.0,
        "hh_total_filled_count": hh_filled,
        "gu_counts": dict(Counter(r["gu"] for r in rows).most_common()),
        "loc1_fill_rate": fill("loc1"),
    }
    return out


# ================================================================ 주소 색인 · 지번 → 좌표
LOT_RE = re.compile(r"([가-힣0-9]+(?:동|가|리))\s*(산\s*)?(\d+)(?:-(\d+))?")


def parse_lot(loc1: str) -> tuple[str, bool, int, int] | None:
    """위치1(지번주소)에서 (동, 산여부, 본번, 부번)을 뽑는다.

    Args:
        loc1: 예 '수송동146-12', '종로구 수송동 146-12 일대'.

    Returns:
        파싱 결과, 실패하면 None.
    """
    m = LOT_RE.search(loc1)
    if not m:
        return None
    return m.group(1), bool(m.group(2)), int(m.group(3)), int(m.group(4) or 0)


def geocode_excel(rows: list[dict[str, Any]], index: Any, to_wgs: Any) -> None:
    """각 엑셀 행에 지번 파싱·법정동·건물 좌표 결과를 붙인다 (rows 를 직접 고친다).

    Args:
        rows: load_excel 결과.
        index: AddrIndex 인스턴스.
        to_wgs: UTM-K → (lng, lat) 함수.
    """
    for r in rows:
        r["g_parse"] = False
        r["g_code"] = False
        r["g_bld"] = False
        r["g_fallback"] = False
        r["bld_lnglat"] = None
        parsed = parse_lot(r["loc1"])
        if parsed is None:
            continue
        r["g_parse"] = True
        emd, san, bon, bu = parsed
        codes = index.codes_for(SIDO, r["gu"], emd)
        if not codes:
            continue
        r["g_code"] = True
        for code in codes:
            xy = index.lot_building(code, san, bon, bu)
            if xy is not None:
                r["g_bld"] = True
                r["bld_lnglat"] = to_wgs(xy[0], xy[1])
                break
        if not r["g_bld"] and index.emd_name_center(SIDO, r["gu"], emd) is not None:
            r["g_fallback"] = True


def measure_geocode(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """측정 2: 엑셀 지번 → 좌표 성공률(전체·단계별), 실패 표본.

    Args:
        rows: geocode_excel 을 거친 행들.

    Returns:
        집계 dict.
    """
    keys = ("g_parse", "g_code", "g_bld", "g_fallback")
    total = {k: sum(1 for r in rows if r[k]) for k in keys}
    per_stage: dict[str, dict[str, Any]] = {}
    for stage in sorted({r["stage"] or "(빈칸)" for r in rows}):
        group = [r for r in rows if (r["stage"] or "(빈칸)") == stage]
        per_stage[stage] = {"n": len(group), **{k: sum(1 for r in group if r[k]) for k in keys}}
    failures = [
        {"zone": r["zone"], "loc1": r["loc1"], "gu": r["gu"], "stage": r["stage"]}
        for r in rows if not r["g_bld"]
    ]
    return {
        "n": len(rows),
        "overall": total,
        "per_stage": per_stage,
        "fail_samples_15": failures[:15],
        "fail_count": len(failures),
    }


# ================================================================ SHP / DBF / 코드정의표
def read_dbf(data: bytes) -> list[dict[str, str]]:
    """dBase DBF 를 읽는다. 인코딩은 파일 단위로 정한다: 모든 문자열 칸이 UTF-8 로 풀리면 UTF-8, 아니면 cp949.

    칸마다 UTF-8 을 시도하면 cp949 바이트가 우연히 UTF-8 로 풀려 깨진 이름이 생기므로 파일 단위로 판단한다.

    Args:
        data: DBF 바이트.

    Returns:
        레코드별 필드 dict.
    """
    n = struct.unpack_from("<I", data, 4)[0]
    header_len, rec_len = struct.unpack_from("<HH", data, 8)
    fields: list[tuple[str, int]] = []
    p = 32
    while data[p] != 0x0D:
        name = data[p:p + 11].split(b"\0")[0].decode("ascii")
        fields.append((name, data[p + 16]))
        p += 32
    raw_rows: list[list[bytes]] = []
    for i in range(n):
        base = header_len + i * rec_len
        rec_bytes = data[base:base + rec_len]
        pos = 1
        row: list[bytes] = []
        for _name, length in fields:
            row.append(rec_bytes[pos:pos + length])
            pos += length
        raw_rows.append(row)
    try:
        for row in raw_rows:
            for raw in row:
                raw.decode("utf-8")
        enc = "utf-8"
    except UnicodeDecodeError:
        enc = "cp949"
    names = [name for name, _ in fields]
    return [
        {nm: raw.decode(enc, errors="replace").strip() for nm, raw in zip(names, row)}
        for row in raw_rows
    ]


def read_shp_polygons(data: bytes) -> list[list[list[tuple[float, float]]] | None]:
    """SHP(다각형, type 5)를 읽어 도형별 링 목록(EPSG:5174 좌표)을 준다.

    Args:
        data: SHP 바이트.

    Returns:
        레코드 순서대로 링 목록. 널 도형이면 None.
    """
    shapes: list[list[list[tuple[float, float]]] | None] = []
    off = 100
    while off + 8 <= len(data):
        _rec_no, clen = struct.unpack_from(">ii", data, off)
        start = off + 8
        stype = struct.unpack_from("<i", data, start)[0]
        if stype == 0:
            shapes.append(None)
        elif stype == 5:
            num_parts, num_points = struct.unpack_from("<ii", data, start + 36)
            parts = list(struct.unpack_from(f"<{num_parts}i", data, start + 44))
            pts_off = start + 44 + 4 * num_parts
            flat = struct.unpack_from(f"<{2 * num_points}d", data, pts_off)
            xy = list(zip(flat[0::2], flat[1::2]))
            bounds = parts + [num_points]
            shapes.append([xy[a:b] for a, b in zip(bounds[:-1], bounds[1:])])
        else:
            raise ValueError(f"지원하지 않는 도형 형식: {stype}")
        off = start + clen * 2
    return shapes


def read_codedef(data: bytes) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """코드정의표 두 시트를 읽어 LCLAS·SCLAS·PROPEL 코드 → 이름 표를 만든다(병합칸은 앞 값으로 채움).

    Args:
        data: 코드정의표 xlsx 바이트.

    Returns:
        (LCLAS 코드→대분류명, SCLAS 코드→'대/중/소' 이름, PROPEL 코드→'사업구분/중분류/단계명').
    """
    zf = zipfile.ZipFile(io.BytesIO(data))
    sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    sst = ["".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t"))
           for si in sst_root.findall("m:si", NS)]

    def sheet_rows(name: str) -> list[dict[int, str]]:
        root = ET.fromstring(zf.read(f"xl/worksheets/{name}.xml"))
        out: list[dict[int, str]] = []
        for row in root.iter(f"{{{NS['m']}}}row"):
            cells: dict[int, str] = {}
            for c in row.findall("m:c", NS):
                v = c.find("m:v", NS)
                if c.get("t") == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{{{NS['m']}}}t"))
                elif v is None or v.text is None:
                    continue
                elif c.get("t") == "s":
                    val = sst[int(v.text)]
                else:
                    val = v.text
                cells[_col_index(c.get("r", "A1"))] = " ".join(val.split())
            out.append(cells)
        return out

    lclas: dict[str, str] = {}
    sclas: dict[str, str] = {}
    big = mid = ""
    for cells in sheet_rows("sheet1")[1:]:
        if cells.get(0):
            big = cells[0].strip()
        if cells.get(2):
            mid = cells[2].strip()
        lcode, scode = cells.get(1, ""), cells.get(4, "")
        if re.fullmatch(r"BZ\d+", lcode):
            lclas.setdefault(lcode, big)
        if re.fullmatch(r"BZ\d+", scode):
            sclas[scode] = f"{big}/{mid}/{cells.get(3, '').strip()}"

    propel: dict[str, str] = {}
    biz = mid = ""
    for cells in sheet_rows("sheet2")[1:]:
        if cells.get(0):
            biz = cells[0].strip()
        if cells.get(1):
            mid = cells[1].replace("\n", " ").strip()
        code = cells.get(2, "")
        if re.fullmatch(r"PP\d+", code):
            propel[code] = f"{biz}/{mid}/{cells.get(3, '').strip()}"
    return lclas, sclas, propel


@dataclass
class Zone:
    """SHP 다각형 한 개(구역)."""

    pid: str
    name: str
    sgg_code: str
    gu: str | None
    lclas: str
    sclas: str
    propel: str
    created: str
    rings_5174: list[list[tuple[float, float]]]
    rings: list[list[tuple[float, float]]] = field(default_factory=list)  # WGS84 (lng, lat)
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    centroid: tuple[float, float] = (0.0, 0.0)
    nverts: int = 0


def _local_xy(lng: float, lat: float, lng0: float, lat0: float) -> tuple[float, float]:
    """중심 주변 평면 근사(m). 면적·중심 계산용.

    Args:
        lng: 경도.
        lat: 위도.
        lng0: 기준 경도.
        lat0: 기준 위도.

    Returns:
        (x, y) 미터.
    """
    kx = 111320.0 * math.cos(math.radians(lat0))
    return (lng - lng0) * kx, (lat - lat0) * 110574.0


def _centroid(ring: list[tuple[float, float]]) -> tuple[float, float]:
    """링의 면적 중심(실패 시 꼭짓점 평균)을 WGS84 로 준다.

    Args:
        ring: (lng, lat) 링.

    Returns:
        (lng, lat).
    """
    lng0 = sum(p[0] for p in ring) / len(ring)
    lat0 = sum(p[1] for p in ring) / len(ring)
    pts = [_local_xy(x, y, lng0, lat0) for x, y in ring]
    area2 = 0.0
    cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        cr = x1 * y2 - x2 * y1
        area2 += cr
        cx += (x1 + x2) * cr
        cy += (y1 + y2) * cr
    if abs(area2) < 1e-9:
        return lng0, lat0
    cx /= 3 * area2
    cy /= 3 * area2
    kx = 111320.0 * math.cos(math.radians(lat0))
    return lng0 + cx / kx, lat0 + cy / 110574.0


def load_zones(zip_path: Path) -> tuple[list[Zone], dict[str, str], dict[str, str], dict[str, str], dict[str, Any]]:
    """SHP·DBF·코드정의표를 읽어 구역 목록을 만든다.

    Args:
        zip_path: UQ120 zip 경로.

    Returns:
        (구역 목록, LCLAS 이름, SCLAS 이름, PROPEL 이름, 파일 정보).
    """
    zf = zipfile.ZipFile(zip_path)
    names: dict[str, str] = {}
    for info in zf.infolist():
        try:
            real = info.filename.encode("cp437").decode("cp949")
        except (UnicodeEncodeError, UnicodeDecodeError):
            real = info.filename
        names[real] = info.filename

    def find(suffix: str) -> bytes:
        hits = [k for k in names if k.endswith(suffix)]
        if len(hits) != 1:
            raise FileNotFoundError(f"zip 안에서 {suffix} 를 찾지 못했다: {hits}")
        return zf.read(names[hits[0]])

    shp = find("UPIS_C_UQ120.shp")
    dbf = find("UPIS_C_UQ120.dbf")
    prj = find("UPIS_C_UQ120.prj").decode("utf-8", errors="replace")
    lclas, sclas, propel = read_codedef(find("서울플랜+코드정의표(대민용).xlsx"))

    records = read_dbf(dbf)
    shapes = read_shp_polygons(shp)
    if len(records) != len(shapes):
        raise ValueError(f"DBF {len(records)} 행 과 SHP {len(shapes)} 도형이 다르다")

    zones: list[Zone] = []
    for rec, rings5174 in zip(records, shapes):
        if rings5174 is None:
            continue
        sgg = rec["SIGNGU_SE"]
        zones.append(Zone(
            pid=rec["PRESENT_SN"], name=rec["DGM_NM"], sgg_code=sgg,
            gu=SGG_NAME.get(sgg), lclas=rec["LCLAS_CL"], sclas=rec["SCLAS_CL"],
            propel=rec["PROPEL_CD"], created=rec["CREATE_DAT"], rings_5174=rings5174,
        ))
    info = {"prj_head": prj[:60], "dbf_records": len(records), "shp_shapes": len(shapes)}
    return zones, lclas, sclas, propel, info


def project_zones(zones: list[Zone]) -> None:
    """각 구역의 링을 WGS84 로 바꾸고 bbox·중심·꼭짓점 수를 채운다 (zones 를 직접 고친다).

    Args:
        zones: load_zones 결과.
    """
    for z in zones:
        z.rings = [[epsg5174_to_wgs84(x, y) for x, y in ring] for ring in z.rings_5174]
        xs = [p[0] for ring in z.rings for p in ring]
        ys = [p[1] for ring in z.rings for p in ring]
        z.bbox = (min(xs), min(ys), max(xs), max(ys))
        z.centroid = _centroid(z.rings[0])
        z.nverts = sum(len(r) for r in z.rings)


def in_zone(z: Zone, lng: float, lat: float) -> bool:
    """점이 구역 안에 있는지(짝홀 규칙, 모든 링 합산) 본다. bbox 를 먼저 거른다.

    Args:
        z: 구역.
        lng: 경도.
        lat: 위도.

    Returns:
        안에 있으면 True.
    """
    minx, miny, maxx, maxy = z.bbox
    if not (minx <= lng <= maxx and miny <= lat <= maxy):
        return False
    inside = False
    for ring in z.rings:
        j = len(ring) - 1
        for i in range(len(ring)):
            xi, yi = ring[i]
            xj, yj = ring[j]
            if (yi > lat) != (yj > lat) and lng < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
    return inside


# ================================================================ 이름 맞춤
_DASHES = "‐‑‒–—―−－"
_DOTS = "·・･‧∙•ㆍ．.,/"


def norm_name(text: str) -> str:
    """구역명 정규화: NFKC(전각→반각), 구분점·대시 통일, 괄호 문자 제거, '구역'·'일대'·'번지' 제거, 공백 제거.

    Args:
        text: 원문.

    Returns:
        정규화된 문자열.
    """
    s = unicodedata.normalize("NFKC", text)
    for ch in _DASHES + _DOTS:
        s = s.replace(ch, "-")
    s = re.sub(r"[()\[\]{}<>]", "", s)
    for word in ("구역", "일대", "번지"):
        s = s.replace(word, "")
    return re.sub(r"\s+", "", s)


def name_tier(e_gu: str | None, e_norm: str, z_gu: str | None, z_norm: str) -> int:
    """이름 일치 단계. 1=완전 일치, 2=한쪽이 다른 쪽을 포함(둘 다 2자 이상), 0=불일치.

    Args:
        e_gu: 엑셀 자치구.
        e_norm: 엑셀 정규화 이름.
        z_gu: SHP 자치구(없으면 None).
        z_norm: SHP 정규화 이름.

    Returns:
        0, 1, 2 중 하나.
    """
    if e_gu and z_gu and e_gu != z_gu:
        return 0
    if not e_norm or not z_norm:
        return 0
    if e_norm == z_norm:
        return 1
    if min(len(e_norm), len(z_norm)) >= 2 and (e_norm in z_norm or z_norm in e_norm):
        return 2
    return 0


def measure_names(rows: list[dict[str, Any]], zones: list[Zone], sclas: dict[str, str]) -> dict[str, Any]:
    """측정 4: 엑셀 (자치구, 구역명) ↔ SHP (SIGNGU_SE, DGM_NM) 이름 맞춤.

    Args:
        rows: 엑셀 행.
        zones: 구역 목록.
        sclas: SCLAS 이름 표.

    Returns:
        집계 dict (표본 포함).
    """
    rebuild = [z for z in zones if z.sclas in CAT_REDEV_RECON]
    e_norm = [norm_name(r["zone"]) for r in rows]
    z_norm_all = [norm_name(z.name) for z in zones]
    z_norm_rb = [norm_name(z.name) for z in rebuild]

    def best_tier(i: int, pool: list[Zone], pool_norm: list[str]) -> int:
        best = 0
        for z, zn in zip(pool, pool_norm):
            t = name_tier(rows[i]["gu"], e_norm[i], z.gu, zn)
            if t > best:
                best = t
                if best == 1:
                    break
        return best

    excel_all = [best_tier(i, zones, z_norm_all) for i in range(len(rows))]
    excel_rb = [best_tier(i, rebuild, z_norm_rb) for i in range(len(rows))]

    shp_tiers: list[int] = []
    for j, z in enumerate(rebuild):
        best = 0
        for r_i, r in enumerate(rows):
            t = name_tier(r["gu"], e_norm[r_i], z.gu, z_norm_rb[j])
            if t > best:
                best = t
                if best == 1:
                    break
        shp_tiers.append(best)

    def tally(tiers: list[int]) -> dict[str, int]:
        return {"완전일치": tiers.count(1), "포함일치": tiers.count(2), "불일치": tiers.count(0)}

    unmatched_rows = [
        {"gu": r["gu"], "zone": r["zone"], "loc1": r["loc1"]}
        for r, t in zip(rows, excel_all) if t == 0
    ]
    unmatched_zones = [
        {"gu": z.gu, "name": z.name, "sclas": sclas.get(z.sclas, z.sclas)}
        for z, t in zip(rebuild, shp_tiers) if t == 0
    ]
    return {
        "excel_vs_all_shp": tally(excel_all),
        "excel_vs_rebuild_shp": tally(excel_rb),
        "rebuild_shp_vs_excel": tally(shp_tiers),
        "rebuild_shp_n": len(rebuild),
        "excel_unmatched_samples_20": unmatched_rows[:20],
        "shp_unmatched_samples_20": unmatched_zones[:20],
        "_excel_all_tiers": excel_all,
    }


# ================================================================ 측정 5 교차 검증
def pct(sorted_vals: list[float], q: float) -> float | None:
    """정렬된 값의 분위수(최근접 순위).

    Args:
        sorted_vals: 오름차순 값.
        q: 0~1.

    Returns:
        분위수 값, 비었으면 None.
    """
    if not sorted_vals:
        return None
    return round(sorted_vals[min(len(sorted_vals) - 1, int(q * (len(sorted_vals) - 1) + 0.5))], 1)


def measure_crosscheck(rows: list[dict[str, Any]], zones: list[Zone], tiers: list[int]) -> dict[str, Any]:
    """측정 5: 완전 일치 구역 안에 있는 건물 좌표가 다각형 안에 드는지.

    Args:
        rows: geocode_excel 을 거친 행.
        zones: 구역 목록.
        tiers: 엑셀 행별 전체 SHP 대상 일치 단계.

    Returns:
        집계 dict.
    """
    checked = inside = 0
    dists: list[float] = []
    outside: list[dict[str, Any]] = []
    for r, t in zip(rows, tiers):
        if t != 1 or r["bld_lnglat"] is None:
            continue
        lng, lat = r["bld_lnglat"]
        cands = [z for z in zones if name_tier(r["gu"], norm_name(r["zone"]), z.gu, norm_name(z.name)) == 1]
        if not cands:
            continue
        checked += 1
        hit = any(in_zone(z, lng, lat) for z in cands)
        d = min(haversine_m(lng, lat, z.centroid[0], z.centroid[1]) for z in cands)
        dists.append(d)
        if hit:
            inside += 1
        else:
            outside.append({
                "gu": r["gu"], "zone": r["zone"], "loc1": r["loc1"],
                "bld_lnglat": [round(lng, 6), round(lat, 6)],
                "centroid_dist_m": round(d, 1),
            })
    dists.sort()
    return {
        "checked": checked,
        "inside": inside,
        "inside_ratio": round(inside / checked, 4) if checked else None,
        "centroid_dist_median_m": pct(dists, 0.5),
        "centroid_dist_p90_m": pct(dists, 0.9),
        "outside_samples_10": outside[:10],
    }


# ================================================================ 측정 6 · 7 · 8
def measure_hongje(rows: list[dict[str, Any]], zones: list[Zone], lclas: dict[str, str],
                   sclas: dict[str, str], propel: dict[str, str]) -> dict[str, Any]:
    """측정 6: '홍제' 가 들어간 행을 엑셀·SHP 양쪽에서 전부 낸다.

    Args:
        rows: 엑셀 행.
        zones: 구역 목록.
        lclas: LCLAS 이름.
        sclas: SCLAS 이름.
        propel: PROPEL 이름.

    Returns:
        엑셀·SHP 목록.
    """
    excel_hits = [
        {k: r[k] for k in ("row", "gu", "zone", "stage", "biz", "loc1", "loc2", "pub", "gen")}
        | {c: r[c] for c in DATE_COLS if r[c]}
        for r in rows if any("홍제" in (r[k] or "") for k in ("zone", "loc1", "loc2", "gu"))
    ]
    shp_hits = [
        {"pid": z.pid, "name": z.name, "gu": z.gu, "lclas": lclas.get(z.lclas, z.lclas),
         "sclas": sclas.get(z.sclas, z.sclas), "propel": propel.get(z.propel, z.propel),
         "created": z.created}
        for z in zones if "홍제" in z.name
    ]
    return {"excel": excel_hits, "shp": shp_hits}


def measure_overlap(items: list[dict[str, Any]], zones: list[Zone], stations: list[dict[str, Any]]) -> dict[str, Any]:
    """측정 7: 서울 공매 물건과 구역 겹침, 새 역 거리.

    Args:
        items: 공매 피드 행(서울만 전달).
        zones: 구역 목록.
        stations: 철도 새 역 목록.

    Returns:
        집계 dict.
    """
    geo_counts = dict(Counter(it["geo"] for it in items))
    located = [it for it in items if isinstance(it.get("lat"), (int, float)) and isinstance(it.get("lng"), (int, float))]

    def zones_of(lng: float, lat: float) -> list[int]:
        return [k for k, z in enumerate(zones) if in_zone(z, lng, lat)]

    cat_sets = {
        "all": None,
        "재개발재건축": CAT_REDEV_RECON,
        "모아타운": CAT_MOA_TOWN,
        "신속통합기획": CAT_SHINTONG,
    }
    counts: dict[str, dict[str, int]] = {}
    zone_hit: dict[str, set[int]] = {k: set() for k in cat_sets}
    building_counts: dict[str, int] = {k: 0 for k in cat_sets}
    for it in located:
        hits = zones_of(it["lng"], it["lat"])
        for cat, codes in cat_sets.items():
            picked = [k for k in hits if codes is None or zones[k].sclas in codes]
            if picked:
                counts.setdefault(cat, {"items_in_zone": 0})["items_in_zone"] = counts.get(cat, {}).get("items_in_zone", 0) + 1
                zone_hit[cat].update(picked)
                if it.get("geo") == "building":
                    building_counts[cat] += 1
    overlap = {
        cat: {
            "items_in_zone": counts.get(cat, {}).get("items_in_zone", 0),
            "items_in_zone_building_only": building_counts[cat],
            "zones_with_items": len(zone_hit[cat]),
        }
        for cat in cat_sets
    }

    seoul_station = [s for s in stations if 37.4 <= s["lat"] <= 37.7 and 126.76 <= s["lon"] <= 127.19]
    rebuild_idx = [k for k, z in enumerate(zones) if z.sclas in CAT_REDEV_RECON]
    within = {}
    for radius in (500, 1000):
        zs: set[int] = set()
        stations_with = 0
        for s in stations:
            near = [k for k in rebuild_idx
                    if haversine_m(s["lon"], s["lat"], zones[k].centroid[0], zones[k].centroid[1]) <= radius]
            if near:
                stations_with += 1
            zs.update(near)
        within[f"{radius}m"] = {"zones_with_centroid_within": len(zs), "stations_with_any": stations_with}
    return {
        "seoul_items_total": len(items),
        "seoul_items_geo": geo_counts,
        "seoul_items_with_coord": len(located),
        "overlap": overlap,
        "new_stations_total": len(stations),
        "new_stations_in_seoul_bbox": len(seoul_station),
        "new_stations_in_seoul_bbox_note": "서울 행정경계 대신 위도 37.4~37.7·경도 126.76~127.19 상자로 셈(근사)",
        "rail_vs_rebuild_zones": within,
        "rebuild_zones_n": len(rebuild_idx),
    }


def _dp(points: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    """Douglas-Peucker 단순화(반복 구현). 양 끝점은 유지한다.

    Args:
        points: 평면 좌표(m).
        eps: 허용 오차(m).

    Returns:
        단순화된 점 목록.
    """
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
    return [p for p, k in zip(points, keep) if k]


def _simplify_ring(ring: list[tuple[float, float]], lng0: float, lat0: float, eps: float) -> list[tuple[float, float]]:
    """WGS84 링을 평면 근사로 DP 단순화해 다시 WGS84 로 준다. 4점 미만이면 원래 링.

    Args:
        ring: (lng, lat) 링.
        lng0: 기준 경도.
        lat0: 기준 위도.
        eps: 허용 오차(m).

    Returns:
        단순화된 링.
    """
    kx = 111320.0 * math.cos(math.radians(lat0))
    xy = [((x - lng0) * kx, (y - lat0) * 110574.0) for x, y in ring]
    simp = _dp(xy, eps)
    if len(simp) < 4:
        return ring
    return [(lng0 + x / kx, lat0 + y / 110574.0) for x, y in simp]


def geojson_size(zones: list[Zone], simplify: bool) -> tuple[int, int]:
    """GeoJSON(소수 5자리) 문자열 바이트 수와 꼭짓점 수를 잰다.

    Args:
        zones: 구역 목록.
        simplify: True 면 DP 5m 단순화 적용.

    Returns:
        (UTF-8 바이트 수, 꼭짓점 수).
    """
    feats = []
    verts = 0
    for z in zones:
        polys = []
        for ring in z.rings:
            r = _simplify_ring(ring, z.centroid[0], z.centroid[1], 5.0) if simplify else ring
            r = [(round(x, 5), round(y, 5)) for x, y in r]
            verts += len(r)
            polys.append([[x, y] for x, y in r])
        feats.append({
            "type": "Feature",
            "properties": {"id": z.pid, "name": z.name, "sclas": z.sclas},
            "geometry": {"type": "MultiPolygon", "coordinates": [[p] for p in polys]},
        })
    doc = {"type": "FeatureCollection", "features": feats}
    text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    return len(text.encode("utf-8")), verts


def measure_size(zones: list[Zone]) -> dict[str, Any]:
    """측정 8: 산출물 크기 가늠(전체 / 재개발·재건축·신통·모아타운 계열).

    Args:
        zones: 구역 목록.

    Returns:
        집계 dict.
    """
    broad = [z for z in zones if z.sclas in CAT_BROAD]
    out: dict[str, Any] = {}
    for label, group in (("all", zones), ("broad_4cat", broad)):
        raw_b, raw_v = geojson_size(group, simplify=False)
        simp_b, simp_v = geojson_size(group, simplify=True)
        out[label] = {
            "zones": len(group),
            "bytes_raw": raw_b, "bytes_simplified": simp_b,
            "verts_raw": raw_v, "verts_simplified": simp_v,
        }
    return out


# ================================================================ 메인
def main() -> int:
    """M0 실측을 순서대로 돌리고 JSON 을 쓴다.

    Returns:
        종료 코드(0 정상).
    """
    t0 = time.time()
    CACHE.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {}

    # --- 측정 1
    rows = load_excel(XLSX_PATH.read_bytes())
    m1 = measure_excel(rows)
    report["m1_excel"] = {k: v for k, v in m1.items()}
    print(f"[1] 엑셀 자료 {m1['data_rows']}행 · 사업추진단계 {m1['stage_사업추진단계']}")
    print(f"    사업유형 {m1['biz_사업유형']} · 공공/민간 {m1['pub_공공민간']} · 일반/재촉 {m1['gen_일반재촉']}")
    print(f"    날짜 채움률 " + ", ".join(f"{k}={v}" for k, v in m1["date_fill_rate"].items()))
    print(f"    세대수 합계 채움률 {m1['hh_total_fill_rate']} ({m1['hh_total_filled_count']}행) · 위치1 채움률 {m1['loc1_fill_rate']}")
    print(f"    자치구 {len(m1['gu_counts'])}개 · 상위 {list(m1['gu_counts'].items())[:3]}")

    # --- 측정 2 (주소 색인)
    sys.dont_write_bytecode = True  # 다른 프로젝트 feed/ 에 __pycache__ 를 만들지 않는다
    sys.path.insert(0, str(ONBID_DIR))
    from feed.addr_index import DEFAULT_INDEX_PATH, AddrIndex  # type: ignore[import-not-found]
    from feed.coords import utmk_to_wgs84  # type: ignore[import-not-found]

    index = AddrIndex(Path(DEFAULT_INDEX_PATH))
    try:
        geocode_excel(rows, index, utmk_to_wgs84)
        m2 = measure_geocode(rows)
    finally:
        index.close()
    report["m2_geocode"] = m2
    ov = m2["overall"]
    print(f"[2] 지번→좌표: 파싱 {ov['g_parse']} · 법정동 {ov['g_code']} · 건물 {ov['g_bld']} · 동중심 대체 가능 {ov['g_fallback']} (/{m2['n']})")
    for stage, v in m2["per_stage"].items():
        print(f"    {stage}: n={v['n']} 파싱={v['g_parse']} 법정동={v['g_code']} 건물={v['g_bld']} 대체={v['g_fallback']}")

    # --- 측정 3 (SHP · 코드)
    zones, lclas, sclas, propel, file_info = load_zones(ZIP_PATH)
    report["m3_shp_info"] = file_info
    cnt_l = Counter(z.lclas for z in zones)
    cnt_s = Counter(z.sclas for z in zones)
    cnt_p = Counter(z.propel for z in zones)
    cat_mark = {
        "재개발": sorted(c for c in sclas if sclas[c].split("/")[-1].startswith("재개발")),
        "재건축": sorted(c for c in sclas if sclas[c].split("/")[-1].startswith("재건축")),
        "신속통합기획": sorted(c for c in sclas if "신속통합기획" in sclas[c]),
        "모아타운": sorted(c for c in sclas if "모아타운" in sclas[c]),
        "모아주택": [],  # 코드정의표에 명칭 없음 → 추정 후보는 아래 note
        "가로주택": sorted(c for c in sclas if "가로주택" in sclas[c]),
    }
    gu_cnt = Counter(z.gu or z.sgg_code for z in zones)
    verts = sorted(sum(len(r) for r in z.rings_5174) for z in zones)
    created = sorted(z.created for z in zones if z.created)
    report["m3_shp"] = {
        "polygons": len(zones),
        "lclas": {f"{k} {lclas.get(k, '?')}": v for k, v in cnt_l.most_common()},
        "sclas": {f"{k} {sclas.get(k, '?')}": v for k, v in cnt_s.most_common()},
        "propel": {f"{k} {propel.get(k, '?')}": v for k, v in cnt_p.most_common()},
        "category_codes_in_codedef": cat_mark,
        "moa_jutaek_note": "코드정의표에 '모아주택' 명칭 없음. 추정 후보 BZ204 소규모재건축·BZ205 소규모재개발(미확정)",
        "gu_counts": dict(gu_cnt.most_common()),
        "vertices_total": sum(verts),
        "vertices_median_per_polygon": statistics.median(verts) if verts else None,
        "create_dat_range": [created[0], created[-1]] if created else None,
        "propel_unknown_codes": sorted(c for c in cnt_p if c not in propel),
    }
    print(f"[3] SHP {len(zones)} 도형 · 대분류 {report['m3_shp']['lclas']}")
    print(f"    소분류 상위 {list(report['m3_shp']['sclas'].items())[:6]}")
    print(f"    꼭짓점 합 {sum(verts)} · 중앙값 {report['m3_shp']['vertices_median_per_polygon']} · CREATE_DAT {report['m3_shp']['create_dat_range']}")
    print(f"    코드정의표 신속통합기획 있음={bool(cat_mark['신속통합기획'])} · 모아타운 있음={bool(cat_mark['모아타운'])} · 가로주택 있음={bool(cat_mark['가로주택'])} · 모아주택 명칭 없음")

    # --- 좌표 변환 적용 + 검증 범위
    project_zones(zones)
    cx = [z.centroid[0] for z in zones]
    cy = [z.centroid[1] for z in zones]
    in_range = sum(1 for x, y in zip(cx, cy) if 126.76 <= x <= 127.19 and 37.4 <= y <= 37.7)
    report["transform_check"] = {
        "centroid_in_range": in_range, "centroid_total": len(zones),
        "centroid_median": [round(statistics.median(cx), 5), round(statistics.median(cy), 5)],
    }
    print(f"    좌표 변환 검증: 중심 {in_range}/{len(zones)} 가 범위 안, 중앙값 lng/lat={report['transform_check']['centroid_median']}")

    # --- 측정 4 (이름 맞춤)
    m4 = measure_names(rows, zones, sclas)
    tiers = m4.pop("_excel_all_tiers")
    report["m4_names"] = m4
    print(f"[4] 엑셀→전체 SHP {m4['excel_vs_all_shp']} · 엑셀→재개발재건축 {m4['excel_vs_rebuild_shp']}")
    print(f"    재개발재건축 SHP({m4['rebuild_shp_n']})→엑셀 {m4['rebuild_shp_vs_excel']}")

    # --- 측정 5 (교차 검증)  건물 좌표는 측정 2 결과 사용
    m5 = measure_crosscheck(rows, zones, tiers)
    report["m5_crosscheck"] = m5
    print(f"[5] 건물 좌표 {m5['checked']}건 중 다각형 안 {m5['inside']} ({m5['inside_ratio']}) · 중심거리 중앙값 {m5['centroid_dist_median_m']}m · p90 {m5['centroid_dist_p90_m']}m")

    # --- 측정 6 (홍제)
    m6 = measure_hongje(rows, zones, lclas, sclas, propel)
    report["m6_hongje"] = m6
    print(f"[6] '홍제' 엑셀 {len(m6['excel'])}행 · SHP {len(m6['shp'])}도형")
    for e in m6["excel"]:
        print(f"    엑셀: {e['gu']} {e['zone']} | {e['stage']} | {e['biz']} | 위치1={e['loc1']} | 위치2={e['loc2']}")
    for s in m6["shp"]:
        print(f"    SHP: {s['gu']} {s['name']} | {s['sclas']} | {s['propel']} | 생성 {s['created']}")

    # --- 측정 7 (겹침)
    raw_items = json.loads(ITEMS_PATH.read_text(encoding="utf-8"))
    seoul_items = [it for it in raw_items if it.get("sd") == SIDO]
    rail = json.loads(RAIL_PATH.read_text(encoding="utf-8"))["new"]
    m7 = measure_overlap(seoul_items, zones, rail)
    report["m7_overlap"] = m7
    print(f"[7] 서울 공매 {m7['seoul_items_total']}건 · 등급 {m7['seoul_items_geo']} · 좌표 있음 {m7['seoul_items_with_coord']}")
    for cat, v in m7["overlap"].items():
        print(f"    {cat}: 다각형 안 물건 {v['items_in_zone']} (건물등급 {v['items_in_zone_building_only']}) · 구역 {v['zones_with_items']}")
    print(f"    새 역 {m7['new_stations_total']} 중 서울 상자 안 {m7['new_stations_in_seoul_bbox']} · 재개발재건축 구역 반경 내 {m7['rail_vs_rebuild_zones']}")

    # --- 측정 8 (크기)
    m8 = measure_size(zones)
    report["m8_size"] = m8
    for label, v in m8.items():
        print(f"[8] {label}: {v['zones']}구역 · 원본 {v['bytes_raw']/1e6:.2f}MB/{v['verts_raw']}점 → 단순화 {v['bytes_simplified']/1e6:.2f}MB/{v['verts_simplified']}점")

    elapsed = round(time.time() - t0, 1)
    report["elapsed_sec"] = elapsed
    OUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"완료: {elapsed}초 · 결과 {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
