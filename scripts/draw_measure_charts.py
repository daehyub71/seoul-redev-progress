"""M0 실측 결과(JSON)에서 문서용 차트를 SVG로 그린다.

실측 숫자가 들어가는 그림은 생성 이미지가 아니라 자료에서 코드로 그린다(워크스페이스 문서 그림 원칙).
그림 속 라벨은 문서의 다른 그림과 맞춰 짧은 영어로 쓴다.

사용: python3 scripts/draw_measure_charts.py
"""

from __future__ import annotations

import json
from pathlib import Path

SRC = Path("~/.cache/seoul-redev-progress/m0_measure.json").expanduser()
OUT = Path(__file__).resolve().parent.parent / "docs" / "images"

INK = "#1F2937"
MUTED = "#6B7280"
TEAL = "#0F766E"
ACCENT = "#C2410C"
GRID = "#E5E7EB"
FONT = "font-family='Helvetica, Arial, sans-serif'"

# 단계 순서와 영어 라벨 (SPEC §1.2)
STAGES: list[tuple[str, str]] = [
    ("구역지정", "1 Zone designated"),
    ("추진위", "2 Committee"),
    ("조합설립", "3 Association"),
    ("건축심의", "4 Design review"),
    ("사업시행", "5 Project approval"),
    ("관리처분", "6 Disposal plan"),
    ("착공", "7 Construction"),
]


def _bars(title: str, rows: list[tuple[str, int]], total: int, color: str) -> str:
    """가로 막대 차트 SVG 문자열을 만든다.

    Args:
        title: 차트 제목.
        rows: (라벨, 값) 목록 — 위에서 아래 순서.
        total: 비율 계산의 분모.
        color: 막대 색.

    Returns:
        SVG 문서 문자열.
    """
    width, left, right, top, row_h = 760, 200, 110, 56, 34
    height = top + row_h * len(rows) + 24
    span = width - left - right
    peak = max(v for _, v in rows)
    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {width} {height}' "
        f"width='{width}' height='{height}' role='img'>",
        f"<rect width='{width}' height='{height}' fill='#FFFFFF'/>",
        f"<text x='20' y='30' {FONT} font-size='16' font-weight='700' fill='{INK}'>{title}</text>",
    ]
    for i, (label, value) in enumerate(rows):
        y = top + i * row_h
        w = round(span * value / peak, 1)
        pct = f"{100 * value / total:.0f}%"
        parts += [
            f"<text x='{left - 12}' y='{y + 17}' {FONT} font-size='13' text-anchor='end' fill='{INK}'>{label}</text>",
            f"<rect x='{left}' y='{y + 2}' width='{span}' height='22' fill='{GRID}'/>",
            f"<rect x='{left}' y='{y + 2}' width='{w}' height='22' fill='{color}'/>",
            f"<text x='{left + w + 8}' y='{y + 18}' {FONT} font-size='13' fill='{INK}'>{value}"
            f"<tspan fill='{MUTED}'>  {pct}</tspan></text>",
        ]
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def main() -> None:
    """실측 JSON을 읽어 차트 세 장을 쓴다."""
    data = json.loads(SRC.read_text(encoding="utf-8"))
    excel = data["m1_excel"]
    total = int(excel["data_rows"])
    stage = excel["stage_사업추진단계"]
    geo = data["m2_geocode"]["overall"]
    names = data["m4_names"]["excel_vs_rebuild_shp"]

    OUT.mkdir(parents=True, exist_ok=True)
    charts = {
        "measure-stages.svg": _bars(
            f"Zones by stage (official xlsx, n={total})",
            [(en, int(stage[ko])) for ko, en in STAGES],
            total,
            TEAL,
        ),
        "measure-geocode.svg": _bars(
            f"Lot address to coordinates (n={total})",
            [
                ("Lot parsed", int(geo["g_parse"])),
                ("Legal-dong code found", int(geo["g_code"])),
                ("Building coordinate", int(geo["g_bld"])),
            ],
            total,
            ACCENT,
        ),
        "measure-match.svg": _bars(
            f"xlsx zone to boundary polygon (n={total})",
            [
                ("Exact name match", int(names["완전일치"])),
                ("Partial name match", int(names["포함일치"])),
                ("No match", int(names["불일치"])),
            ],
            total,
            TEAL,
        ),
    }
    for name, svg in charts.items():
        (OUT / name).write_text(svg, encoding="utf-8")
        print(name, len(svg))


if __name__ == "__main__":
    main()
