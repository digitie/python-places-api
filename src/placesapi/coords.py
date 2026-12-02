"""좌표 변환 — 네이버 지역 검색 ``mapx``/``mapy``를 WGS84 경도·위도로.

네이버 검색 API(지역)의 ``mapx``/``mapy``는 시기에 따라 두 형식이었다.

- **현재(2023-08 개편 이후)**: WGS84 경도·위도에 10\\ :sup:`7`\\ 을 곱한 정수 문자열.
  예: ``mapx="1290104393"``, ``mapy="350986415"`` → 경도 129.0104393, 위도 35.0986415.
- **이전**: KATEC(TM128) 평면 좌표(미터) 정수 문자열. 예: 서울시청 부근 ``mapx="309913"``,
  ``mapy="552080"``.

:func:`naver_mapxy_to_wgs84`는 값의 크기로 형식을 고른다. 한국 범위의 KATEC 좌표는
x·y 모두 1,000,000 미만이고, WGS84×10\\ :sup:`7` 경도는 10\\ :sup:`9` 단위라 겹치지 않는다.
판정 결과는 반환값의 ``system``으로 드러낸다(소비자가 원천 형식 변화를 볼 수 있게).

KATEC 정의(PROJ 문자열, 네이버·업계 통용):
``+proj=tmerc +lat_0=38 +lon_0=128 +k=0.9999 +x_0=400000 +y_0=600000 +ellps=bessel
+towgs84=-146.43,507.89,681.46``.
구현은 pyproj 없이 (1) Bessel 1841 타원체 횡축 메르카토르 역변환(Snyder 급수)과
(2) 3-변수 지심 평행이동(Bessel → WGS84)으로 한다. 시험(`tests/test_coords.py`)이 같은 정의의
pyproj 결과와 1e-7도(약 1cm) 안에서 맞는지 본다. 3-변수 평행이동 자체의 정확도는 수 m 수준이라
측량용이 아니다(지도 표시·장소 대조용).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

NaverCoordSystem = Literal["wgs84_e7", "katec"]

# Bessel 1841
_BESSEL_A = 6377397.155
_BESSEL_F = 1 / 299.1528128
# WGS84
_WGS84_A = 6378137.0
_WGS84_F = 1 / 298.257223563
# KATEC(TM128) 투영 변수
_LAT0 = math.radians(38.0)
_LON0 = math.radians(128.0)
_K0 = 0.9999
_FALSE_EASTING = 400000.0
_FALSE_NORTHING = 600000.0
# Bessel → WGS84 지심 평행이동(미터)
_TOWGS84 = (-146.43, 507.89, 681.46)

#: 이 값 이상이면 KATEC 미터 좌표가 아니라 WGS84×10^7로 본다(KATEC 한국 범위는 1e6 미만).
_WGS84_E7_THRESHOLD = 10_000_000
#: 네이버 지역 검색 결과가 들어와야 하는 대략의 한국 범위(경도, 위도). 독도·마라도 포함.
KOREA_LON_RANGE = (124.0, 132.0)
KOREA_LAT_RANGE = (33.0, 39.5)


@dataclass(frozen=True, slots=True)
class WgsPoint:
    """WGS84 경도·위도와, 원천 좌표가 어느 형식이었는지."""

    lon: float
    lat: float
    system: NaverCoordSystem


def _meridian_arc(phi: float, e2: float, a: float) -> float:
    e4 = e2 * e2
    e6 = e4 * e2
    return a * (
        (1 - e2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * phi
        - (3 * e2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024) * math.sin(2 * phi)
        + (15 * e4 / 256 + 45 * e6 / 1024) * math.sin(4 * phi)
        - (35 * e6 / 3072) * math.sin(6 * phi)
    )


def _tm_inverse_bessel(x: float, y: float) -> tuple[float, float]:
    """KATEC 평면(x=easting, y=northing) → Bessel 경도·위도(라디안). Snyder(1987) 8-7~8-9식."""
    a, f = _BESSEL_A, _BESSEL_F
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    m0 = _meridian_arc(_LAT0, e2, a)
    m = m0 + (y - _FALSE_NORTHING) / _K0
    mu = m / (a * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    phi1 = (
        mu
        + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu)
        + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
        + (151 * e1**3 / 96) * math.sin(6 * mu)
        + (1097 * e1**4 / 512) * math.sin(8 * mu)
    )
    sin1, cos1, tan1 = math.sin(phi1), math.cos(phi1), math.tan(phi1)
    c1 = ep2 * cos1**2
    t1 = tan1**2
    n1 = a / math.sqrt(1 - e2 * sin1**2)
    r1 = a * (1 - e2) / (1 - e2 * sin1**2) ** 1.5
    d = (x - _FALSE_EASTING) / (n1 * _K0)
    lat = phi1 - (n1 * tan1 / r1) * (
        d**2 / 2
        - (5 + 3 * t1 + 10 * c1 - 4 * c1**2 - 9 * ep2) * d**4 / 24
        + (61 + 90 * t1 + 298 * c1 + 45 * t1**2 - 252 * ep2 - 3 * c1**2) * d**6 / 720
    )
    lon = _LON0 + (
        d
        - (1 + 2 * t1 + c1) * d**3 / 6
        + (5 - 2 * c1 + 28 * t1 - 3 * c1**2 + 8 * ep2 + 24 * t1**2) * d**5 / 120
    ) / cos1
    return lon, lat


def _geodetic_to_ecef(lon: float, lat: float, a: float, f: float) -> tuple[float, float, float]:
    e2 = f * (2 - f)
    n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    return (
        n * math.cos(lat) * math.cos(lon),
        n * math.cos(lat) * math.sin(lon),
        n * (1 - e2) * math.sin(lat),
    )


def _ecef_to_geodetic(x: float, y: float, z: float, a: float, f: float) -> tuple[float, float]:
    e2 = f * (2 - f)
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1 - e2))
    for _ in range(10):
        n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
        h = p / math.cos(lat) - n
        new_lat = math.atan2(z, p * (1 - e2 * n / (n + h)))
        if abs(new_lat - lat) < 1e-14:
            lat = new_lat
            break
        lat = new_lat
    return lon, lat


def katec_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """KATEC(TM128) 평면 좌표(미터) → WGS84 ``(경도, 위도)``(도)."""
    lon_b, lat_b = _tm_inverse_bessel(x, y)
    bx, by, bz = _geodetic_to_ecef(lon_b, lat_b, _BESSEL_A, _BESSEL_F)
    dx, dy, dz = _TOWGS84
    lon_w, lat_w = _ecef_to_geodetic(bx + dx, by + dy, bz + dz, _WGS84_A, _WGS84_F)
    return math.degrees(lon_w), math.degrees(lat_w)


def naver_mapxy_to_wgs84(mapx: float, mapy: float) -> WgsPoint | None:
    """네이버 지역 검색 ``mapx``/``mapy``를 WGS84로. 형식(WGS84×10^7/KATEC)은 크기로 고른다.

    - ``0``/``0``은 좌표 없음(원천의 빈 좌표)으로 보고 None을 돌려준다.
    - 두 값이 같은 형식을 가리켜야 한다(하나만 10^7 단위면 :class:`ValueError`).
    - WGS84×10^7은 ``mapx / 1e7``(나눗셈 한 번)이라 원천 정밀도(10^-7도)를 그대로 유지한다.
    - 변환 결과가 대략의 한국 범위(경도 124~132, 위도 33~39.5) 밖이면 :class:`ValueError` —
      형식 판정이 틀렸거나 원천 형식이 또 바뀐 것이다(호출부가 파싱 오류로 올린다).
    """
    if mapx == 0 and mapy == 0:
        return None
    x_e7 = abs(mapx) >= _WGS84_E7_THRESHOLD
    y_e7 = abs(mapy) >= _WGS84_E7_THRESHOLD
    if x_e7 != y_e7:
        raise ValueError("mapx/mapy disagree on coordinate format (one is WGS84*1e7, one is not)")
    if x_e7:
        lon, lat = mapx / 1e7, mapy / 1e7
        system: NaverCoordSystem = "wgs84_e7"
    else:
        lon, lat = katec_to_wgs84(mapx, mapy)
        system = "katec"
    if not (
        KOREA_LON_RANGE[0] <= lon <= KOREA_LON_RANGE[1]
        and KOREA_LAT_RANGE[0] <= lat <= KOREA_LAT_RANGE[1]
    ):
        raise ValueError(f"mapx/mapy outside Korea after {system} conversion")
    return WgsPoint(lon=lon, lat=lat, system=system)
