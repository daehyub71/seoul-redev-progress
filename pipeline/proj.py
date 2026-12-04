"""EPSG:5174(Korea 1985 Modified Central Belt) → WGS84 좌표 변환.

경로: TM 역변환(Bessel 1841) → 지심 직교좌표 → 7매개변수(position vector) → WGS84 위경도.
표준 라이브러리 math 만 쓴다. 측정 스크립트(scripts/m0_measure.py)에서 검증된 식을 옮겨 왔다.
"""

from __future__ import annotations

import math
from typing import Final

# Bessel 1841 타원체 + TM 투영(EPSG:5174)
_A_B: Final = 6377397.155
_F_B: Final = 1 / 299.1528128
_E2_B: Final = _F_B * (2 - _F_B)
_EP2_B: Final = _E2_B / (1 - _E2_B)
_K0: Final = 1.0
_LON0: Final = math.radians(127.0028902777778)
_LAT0: Final = math.radians(38.0)
_FE: Final = 200000.0
_FN: Final = 500000.0
# WGS84 타원체
_A_W: Final = 6378137.0
_F_W: Final = 1 / 298.257223563
_E2_W: Final = _F_W * (2 - _F_W)
# towgs84 = -115.80, 474.99, 674.11, 1.16, -2.31, -1.63, 6.43 (이동 m, 회전 초, 축척 ppm)
_DX: Final = -115.80
_DY: Final = 474.99
_DZ: Final = 674.11
_AS_TO_RAD: Final = math.pi / (180 * 3600)
_RX: Final = 1.16 * _AS_TO_RAD
_RY: Final = -2.31 * _AS_TO_RAD
_RZ: Final = -1.63 * _AS_TO_RAD
_SCALE: Final = 6.43e-6


def _meridian_arc(phi: float) -> float:
    """Bessel 타원체의 자오선 호장(m)을 구한다.

    Args:
        phi: 위도(라디안).

    Returns:
        자오선 호장(m).
    """
    e2 = _E2_B
    return _A_B * (
        (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256) * phi
        - (3 * e2 / 8 + 3 * e2**2 / 32 + 45 * e2**3 / 1024) * math.sin(2 * phi)
        + (15 * e2**2 / 256 + 45 * e2**3 / 1024) * math.sin(4 * phi)
        - (35 * e2**3 / 3072) * math.sin(6 * phi)
    )


def _tm_inverse(x: float, y: float) -> tuple[float, float]:
    """TM 평면 좌표를 Bessel 위경도(라디안)로 바꾼다.

    Args:
        x: 동쪽 좌표(m).
        y: 북쪽 좌표(m).

    Returns:
        (위도, 경도) 라디안.
    """
    e2 = _E2_B
    m = _meridian_arc(_LAT0) + (y - _FN) / _K0
    mu = m / (_A_B * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    phi1 = (
        mu
        + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu)
        + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
        + (151 * e1**3 / 96) * math.sin(6 * mu)
        + (1097 * e1**4 / 512) * math.sin(8 * mu)
    )
    sin1, cos1, tan1 = math.sin(phi1), math.cos(phi1), math.tan(phi1)
    n1 = _A_B / math.sqrt(1 - e2 * sin1**2)
    r1 = _A_B * (1 - e2) / (1 - e2 * sin1**2) ** 1.5
    t1 = tan1**2
    c1 = _EP2_B * cos1**2
    d = (x - _FE) / (n1 * _K0)
    lat = phi1 - (n1 * tan1 / r1) * (
        d**2 / 2
        - (5 + 3 * t1 + 10 * c1 - 4 * c1**2 - 9 * _EP2_B) * d**4 / 24
        + (61 + 90 * t1 + 298 * c1 + 45 * t1**2 - 252 * _EP2_B - 3 * c1**2) * d**6 / 720
    )
    lon = (
        _LON0
        + (
            d
            - (1 + 2 * t1 + c1) * d**3 / 6
            + (5 - 2 * c1 + 28 * t1 - 3 * c1**2 + 8 * _EP2_B + 24 * t1**2) * d**5 / 120
        )
        / cos1
    )
    return lat, lon


def epsg5174_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """EPSG:5174 평면 좌표를 WGS84 (경도, 위도) 도 단위로 바꾼다.

    Args:
        x: 5174 동쪽 좌표(m).
        y: 5174 북쪽 좌표(m).

    Returns:
        (경도 lng, 위도 lat), 도 단위.

    Raises:
        ValueError: 입력이 NaN 또는 무한대일 때.
    """
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"유한하지 않은 좌표: x={x}, y={y}")
    lat_b, lon_b = _tm_inverse(x, y)
    sin_b = math.sin(lat_b)
    n_b = _A_B / math.sqrt(1 - _E2_B * sin_b**2)
    gx = n_b * math.cos(lat_b) * math.cos(lon_b)
    gy = n_b * math.cos(lat_b) * math.sin(lon_b)
    gz = n_b * (1 - _E2_B) * sin_b
    # 7매개변수 (position vector)
    sc = 1 + _SCALE
    wx = _DX + sc * (gx - _RZ * gy + _RY * gz)
    wy = _DY + sc * (_RZ * gx + gy - _RX * gz)
    wz = _DZ + sc * (-_RY * gx + _RX * gy + gz)
    # 지심 직교좌표 → WGS84 위경도(반복)
    p = math.hypot(wx, wy)
    lat = math.atan2(wz, p * (1 - _E2_W))
    for _ in range(10):
        n_w = _A_W / math.sqrt(1 - _E2_W * math.sin(lat) ** 2)
        lat = math.atan2(wz + _E2_W * n_w * math.sin(lat), p)
    lon = math.atan2(wy, wx)
    return math.degrees(lon), math.degrees(lat)
