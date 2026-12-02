"""KATEC/WGS84×10^7 변환 — pyproj 같은 정의 결과와 대조."""

from __future__ import annotations

import pytest

from placesapi import katec_to_wgs84, naver_mapxy_to_wgs84

# pyproj 3.7(PROJ 9)로 만든 참값:
# +proj=tmerc +lat_0=38 +lon_0=128 +k=0.9999 +x_0=400000 +y_0=600000 +ellps=bessel
# +towgs84=-146.43,507.89,681.46 +units=m → EPSG:4326(always_xy).
# 한국 전역(백령도 x≈111k, 울릉도 x≈657k, 제주 y≈101k, 북단 y=750k)을 덮는다.
PYPROJ_REFERENCE = [
    ((309913, 552080), (126.97799765724326, 37.566497062636536)),  # 서울시청 부근
    ((492336, 278095), (129.01058719970445, 35.09738885749437)),  # 부산 감천
    ((263718, 101370), (126.531195896667, 33.49960084005225)),  # 제주
    ((522783, 380728), (129.3599961882607, 36.01900058769239)),  # 포항
    ((111272, 601474), (124.71199541351498, 37.96999758702355)),  # 백령도
    ((657195, 546445), (130.9056970144301, 37.48439549746891)),  # 울릉도
    ((311277, 552097), (126.99343363910776, 37.566782858668944)),
    ((400000, 600000), (127.99775362889281, 38.002698765160616)),  # 투영 원점
    ((150000, 300000), (125.25038222140478, 35.26780070270186)),
    ((650000, 750000), (130.8966887418257, 39.31799434738533)),
]


@pytest.mark.parametrize(("katec", "expected"), PYPROJ_REFERENCE)
def test_katec_matches_pyproj_within_1e7_degree(
    katec: tuple[int, int], expected: tuple[float, float]
) -> None:
    lon, lat = katec_to_wgs84(*katec)
    # 1e-7도 ≈ 1cm. 실제 차이는 최대 6.3e-9도(백령도)였다.
    assert lon == pytest.approx(expected[0], abs=1e-7)
    assert lat == pytest.approx(expected[1], abs=1e-7)


def test_wgs84_e7_is_a_single_division_keeping_source_precision() -> None:
    point = naver_mapxy_to_wgs84(1290104393.0, 350986415.0)
    assert point is not None and point.system == "wgs84_e7"
    # concierge가 써 온 mapx / 1e7과 비트 단위로 같다(값 의미 변화 없음).
    assert point.lon == 1290104393.0 / 1e7 == 129.0104393
    assert point.lat == 350986415.0 / 1e7 == 35.0986415


def test_katec_detected_by_magnitude() -> None:
    point = naver_mapxy_to_wgs84(309913.0, 552080.0)
    assert point is not None and point.system == "katec"
    assert point.lon == pytest.approx(126.97799765724326, abs=1e-7)


def test_zero_zero_is_missing() -> None:
    assert naver_mapxy_to_wgs84(0.0, 0.0) is None


def test_mixed_formats_raise() -> None:
    with pytest.raises(ValueError, match="disagree"):
        naver_mapxy_to_wgs84(1290104393.0, 552080.0)
    with pytest.raises(ValueError, match="disagree"):
        naver_mapxy_to_wgs84(0.0, 350986415.0)


@pytest.mark.parametrize(
    ("mapx", "mapy"),
    [
        (9_000_000_000.0, 350986415.0),  # 경도 900
        (1390000000.0, 350986415.0),  # 경도 139(일본)
        (1290104393.0, 400000000.0),  # 위도 40(북한 북부)
        (1269780000.0, 329000000.0),  # 위도 32.9(제주 남쪽 바다)
        (2_000_000.0 - 1, 552080.0),  # KATEC 범위 밖 → 한국 밖
    ],
)
def test_outside_korea_bbox_raises(mapx: float, mapy: float) -> None:
    with pytest.raises(ValueError, match="outside Korea"):
        naver_mapxy_to_wgs84(mapx, mapy)


def test_korea_extremes_pass() -> None:
    dokdo = naver_mapxy_to_wgs84(1318695000.0, 372420000.0)
    marado = naver_mapxy_to_wgs84(1262670000.0, 331140000.0)
    assert dokdo is not None and marado is not None
