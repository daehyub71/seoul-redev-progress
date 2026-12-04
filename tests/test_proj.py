"""pipeline.proj 테스트: EPSG:5174 → WGS84 변환(TM 역변환 + 7매개변수)."""

from __future__ import annotations

import math

import pytest

from pipeline.proj import epsg5174_to_wgs84

# m0_measure.py 의 epsg5174_to_wgs84 를 같은 입력으로 한 번 계산한 값을 상수로 박았다
# (scratchpad 에서 scripts/m0_measure.py 를 importlib 로 읽어 호출, 2026-12-04). 테스트는 m0 를 부르지 않는다.
M0_REFERENCE: dict[tuple[float, float], tuple[float, float]] = {
    (190000.0, 450000.0): (126.88762070921224, 37.5522126900137),
    (210000.0, 560000.0): (127.11548146730959, 38.54321802240943),
    (196000.0, 440000.0): (126.95557643840529, 37.46215891796696),
}
# 원점(200000, 500000) m0 결과: (127.00078375217515, 38.002745681430255)


def test_proj_origin_is_near_central_meridian() -> None:
    """원점은 TM 중앙경선(127.0028902…, 위도 38) 근처에 와야 한다.

    7매개변수 이동(약 200m)과 Bessel→WGS84 차이 때문에 정확히 같지 않다.
    그 차이는 경도 약 0.002°, 위도 약 0.003° 이므로 허용 오차를 0.005° 로 둔다.
    """
    lng, lat = epsg5174_to_wgs84(200000.0, 500000.0)
    assert lng == pytest.approx(127.0029, abs=0.005)
    assert lat == pytest.approx(38.0, abs=0.005)


@pytest.mark.parametrize(("x", "y"), [(190000.0, 450000.0), (196000.0, 440000.0)])
def test_proj_seoul_points_fall_in_seoul_box(x: float, y: float) -> None:
    lng, lat = epsg5174_to_wgs84(x, y)
    assert 37.4 <= lat <= 37.7
    assert 126.76 <= lng <= 127.19


@pytest.mark.parametrize(("xy", "expected"), list(M0_REFERENCE.items()))
def test_proj_matches_m0_reference_values(xy: tuple[float, float], expected: tuple[float, float]) -> None:
    """m0 측정 로직과 같은 결과여야 한다(같은 식을 옮겨 왔으므로 오차는 부동소수점 수준)."""
    lng, lat = epsg5174_to_wgs84(*xy)
    assert lng == pytest.approx(expected[0], rel=1e-12, abs=1e-12)
    assert lat == pytest.approx(expected[1], rel=1e-12, abs=1e-12)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_proj_non_finite_input_raises_value_error(bad: float) -> None:
    with pytest.raises(ValueError):
        epsg5174_to_wgs84(bad, 450000.0)
    with pytest.raises(ValueError):
        epsg5174_to_wgs84(200000.0, bad)


def test_proj_returns_degrees_not_radians() -> None:
    lng, lat = epsg5174_to_wgs84(200000.0, 500000.0)
    assert math.fabs(lng) > 1.0 and math.fabs(lat) > 1.0
