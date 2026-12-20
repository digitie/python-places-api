"""실제 원천 호출(opt-in). 값이 아니라 **키 존재·타입**(형식)을 본다.

실행: ``PLACES_API_LIVE=1 pytest -m live``. 키 환경 변수 이름은 kor-travel-concierge와 같다.
provider마다 키가 없으면 그 provider만 건너뛴다. 키는 출력하지 않는다.
구글 결과는 시험 안에서만 쓰고 어디에도 표시하지 않는다(Places 이용 약관).
"""

from __future__ import annotations

import os
import warnings

import pytest

from placesapi import (
    GooglePlacesClient,
    KakaoLocalClient,
    NaverCloudGeocodeClient,
    NaverLocalSearchClient,
    PlacesApiAuthError,
    PlacesApiSchemaDriftWarning,
)

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("PLACES_API_LIVE") != "1", reason="PLACES_API_LIVE=1 아님"),
]

# 감천문화마을(부산 사하구)
_GAMCHEON_LON = 129.0105
_GAMCHEON_LAT = 35.0975
# 대한해협 공해상(빈 역지오코딩 확인용)
_OCEAN_LON = 129.8
_OCEAN_LAT = 34.0


def _env(*names: str) -> tuple[str, ...]:
    values = tuple(os.environ.get(name, "").strip() for name in names)
    if not all(values):
        pytest.skip(f"키 없음: {', '.join(n for n, v in zip(names, values, strict=True) if not v)}")
    return values


def _in_korea(lon: float | None, lat: float | None) -> None:
    assert lon is not None and lat is not None
    assert 124.0 < lon < 132.0 and 33.0 < lat < 39.0


def _assert_no_drift_warnings(recorded: list[warnings.WarningMessage]) -> None:
    drift = [w for w in recorded if issubclass(w.category, PlacesApiSchemaDriftWarning)]
    assert not drift, [str(w.message) for w in drift]


async def test_live_kakao_keyword() -> None:
    (key,) = _env("KAKAO_REST_API_KEY")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with KakaoLocalClient(key, timeout=10) as client:
            page = await client.search_keyword("감천문화마을", size=3)
    _assert_no_drift_warnings(rec)
    assert page.meta.total_count is not None and page.meta.is_end is not None
    assert page.documents
    doc = page.documents[0]
    for raw_key in (
        "id",
        "place_name",
        "category_name",
        "category_group_code",
        "phone",
        "address_name",
        "road_address_name",
        "x",
        "y",
        "place_url",
    ):
        assert raw_key in doc.raw, raw_key
    _in_korea(doc.x, doc.y)


async def test_live_kakao_address() -> None:
    (key,) = _env("KAKAO_REST_API_KEY")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with KakaoLocalClient(key, timeout=10) as client:
            page = await client.search_address("부산 사하구 감내2로 203", size=1)
    _assert_no_drift_warnings(rec)
    assert page.documents
    doc = page.documents[0]
    assert doc.address_type is not None
    assert doc.road_address is not None or doc.address is not None
    _in_korea(doc.x, doc.y)


async def test_live_kakao_category() -> None:
    (key,) = _env("KAKAO_REST_API_KEY")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with KakaoLocalClient(key, timeout=10) as client:
            page = await client.search_category(
                "CE7", x=_GAMCHEON_LON, y=_GAMCHEON_LAT, radius=1000, size=3
            )
    _assert_no_drift_warnings(rec)
    assert page.meta.total_count is not None and page.documents
    doc = page.documents[0]
    for raw_key in ("id", "place_name", "category_group_code", "address_name", "x", "y"):
        assert raw_key in doc.raw, raw_key
    assert doc.category_group_code == "CE7"
    _in_korea(doc.x, doc.y)


async def test_live_kakao_coord_to_address_and_reverse_geocode() -> None:
    (key,) = _env("KAKAO_REST_API_KEY")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with KakaoLocalClient(key, timeout=10) as client:
            page = await client.coord_to_address(_GAMCHEON_LON, _GAMCHEON_LAT)
            unified = await client.reverse_geocode(_GAMCHEON_LON, _GAMCHEON_LAT)
            empty = await client.reverse_geocode(_OCEAN_LON, _OCEAN_LAT)
    _assert_no_drift_warnings(rec)
    assert page.meta.total_count is not None and page.documents
    doc = page.documents[0]
    assert "address" in doc.raw and "road_address" in doc.raw
    assert doc.address is not None or doc.road_address is not None
    assert unified
    res = unified[0]
    assert res.provider == "kakao"
    assert res.address is not None
    assert res.region_1depth and res.region_2depth and res.region_3depth
    _in_korea(res.lon, res.lat)
    assert empty == []


async def test_live_kakao_coord_to_region() -> None:
    (key,) = _env("KAKAO_REST_API_KEY")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with KakaoLocalClient(key, timeout=10) as client:
            page = await client.coord_to_region(_GAMCHEON_LON, _GAMCHEON_LAT)
    _assert_no_drift_warnings(rec)
    assert page.meta.total_count is not None and page.documents
    region_types = {doc.region_type for doc in page.documents}
    assert {"B", "H"}.issubset(region_types)
    first = page.documents[0]
    for raw_key in ("region_type", "code", "address_name", "region_1depth_name", "x", "y"):
        assert raw_key in first.raw, raw_key
    _in_korea(first.x, first.y)


async def test_live_naver_local_search() -> None:
    client_id, secret = _env("NAVER_SEARCH_CLIENT_ID", "NAVER_SEARCH_CLIENT_SECRET")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with NaverLocalSearchClient(client_id, secret, timeout=10) as client:
            page = await client.search("감천문화마을", display=3)
    _assert_no_drift_warnings(rec)
    assert page.total is not None and page.items
    item = page.items[0]
    for raw_key in ("title", "link", "category", "address", "roadAddress", "mapx", "mapy"):
        assert raw_key in item.raw, raw_key
    # 2023-08 개편 뒤 형식이 유지되는지(바뀌면 coord_system이 katec로 드러난다).
    assert item.coord_system == "wgs84_e7"
    _in_korea(item.lon, item.lat)


async def test_live_naver_cloud_geocode() -> None:
    key_id, key = _env("NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with NaverCloudGeocodeClient(key_id, key, timeout=10) as client:
            try:
                page = await client.geocode_page("부산 사하구 감내2로 203", count=1)
            except PlacesApiAuthError as exc:
                if exc.http_status in (401, 403):
                    pytest.skip(
                        f"NCP 키 Maps Geocoding 권한 없음(HTTP {exc.http_status}): {exc.code}"
                    )
                raise
    _assert_no_drift_warnings(rec)
    assert page.status == "OK" and page.addresses
    address = page.addresses[0]
    for raw_key in ("roadAddress", "jibunAddress", "addressElements", "x", "y"):
        assert raw_key in address.raw, raw_key
    _in_korea(address.x, address.y)


async def test_live_naver_cloud_reverse_geocode() -> None:
    key_id, key = _env("NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with NaverCloudGeocodeClient(key_id, key, timeout=10) as client:
            try:
                page = await client.reverse_geocode_page(
                    _GAMCHEON_LON, _GAMCHEON_LAT, orders="roadaddr,addr"
                )
                unified = await client.reverse_geocode(_GAMCHEON_LON, _GAMCHEON_LAT)
                empty = await client.reverse_geocode(_OCEAN_LON, _OCEAN_LAT)
            except PlacesApiAuthError as exc:
                if exc.http_status in (401, 403):
                    pytest.skip(
                        f"NCP 키 Reverse Geocoding 권한 없음(HTTP {exc.http_status}): {exc.code}"
                    )
                raise
    _assert_no_drift_warnings(rec)
    assert page.status_code == 0 and page.results
    item = page.results[0]
    for raw_key in ("name", "code", "region"):
        assert raw_key in item.raw, raw_key
    assert unified and unified[0].provider == "naver_cloud"
    assert unified[0].address is not None
    assert empty == []


async def test_live_google_text_search() -> None:
    (key,) = _env("GOOGLE_PLACES_API_KEY")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with GooglePlacesClient(key, timeout=10) as client:
            page = await client.text_search("감천문화마을", language_code="ko", page_size=2)
            empty = await client.text_search("zxqvbnm998877665544332211nonexistent", page_size=1)
    _assert_no_drift_warnings(rec)
    assert page.places
    place = page.places[0]
    for raw_key in ("id", "displayName", "formattedAddress", "location"):
        assert raw_key in place.raw, raw_key
    _in_korea(place.longitude, place.latitude)
    assert empty.places == ()


async def test_live_google_search_nearby() -> None:
    (key,) = _env("GOOGLE_PLACES_API_KEY")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with GooglePlacesClient(key, timeout=10) as client:
            page = await client.search_nearby(
                _GAMCHEON_LAT,
                _GAMCHEON_LON,
                500.0,
                included_types=["tourist_attraction", "cafe"],
                max_result_count=2,
                language_code="ko",
            )
    _assert_no_drift_warnings(rec)
    assert page.places
    place = page.places[0]
    for raw_key in ("id", "displayName", "formattedAddress", "location"):
        assert raw_key in place.raw, raw_key
    _in_korea(place.longitude, place.latitude)


async def test_live_google_get_place() -> None:
    (key,) = _env("GOOGLE_PLACES_API_KEY")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with GooglePlacesClient(key, timeout=10) as client:
            nearby = await client.search_nearby(
                _GAMCHEON_LAT, _GAMCHEON_LON, 500.0, max_result_count=1
            )
            assert nearby.places and nearby.places[0].id is not None
            place_id = nearby.places[0].id
            detail = await client.get_place(place_id, language_code="ko")
    _assert_no_drift_warnings(rec)
    assert detail.id == place_id
    for raw_key in ("id", "displayName", "formattedAddress", "location"):
        assert raw_key in detail.raw, raw_key
    _in_korea(detail.longitude, detail.latitude)


async def test_live_google_reverse_geocode() -> None:
    (key,) = _env("GOOGLE_PLACES_API_KEY")
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always", PlacesApiSchemaDriftWarning)
        async with GooglePlacesClient(key, timeout=10) as client:
            try:
                page = await client.reverse_geocode_page(
                    _GAMCHEON_LON, _GAMCHEON_LAT, language="ko"
                )
                unified = await client.reverse_geocode(
                    _GAMCHEON_LON, _GAMCHEON_LAT, language="ko"
                )
                empty_page = await client.reverse_geocode_page(
                    _OCEAN_LON, _OCEAN_LAT, result_type="street_address"
                )
            except PlacesApiAuthError as exc:
                assert key not in exc.message
                if exc.code == "REQUEST_DENIED":
                    pytest.skip(f"Google Geocoding API 미활성/권한 없음: {exc.message}")
                raise
    _assert_no_drift_warnings(rec)
    assert page.status == "OK" and page.results
    first = page.results[0]
    for raw_key in ("formatted_address", "geometry", "address_components"):
        assert raw_key in first.raw, raw_key
    _in_korea(first.longitude, first.latitude)
    assert unified and unified[0].provider == "google"
    assert unified[0].formatted_address is not None
    assert unified[0].region_1depth is not None
    assert empty_page.status == "ZERO_RESULTS" and empty_page.results == ()


async def test_live_invalid_key_auth_error_redacts_secret() -> None:
    bogus_key = "INVALID-LIVE-KEY-9876543210-DO-NOT-LEAK"
    async with KakaoLocalClient(bogus_key, timeout=10) as kakao:
        with pytest.raises(PlacesApiAuthError) as k_exc:
            await kakao.search_keyword("감천문화마을", size=1)
    assert bogus_key not in str(k_exc.value)
    assert bogus_key not in (k_exc.value.url or "")

    async with GooglePlacesClient(bogus_key, timeout=10) as google:
        with pytest.raises(PlacesApiAuthError) as g_exc:
            await google.reverse_geocode_page(_GAMCHEON_LON, _GAMCHEON_LAT)
    assert bogus_key not in str(g_exc.value)
    assert bogus_key not in repr(g_exc.value)
    assert bogus_key not in (g_exc.value.url or "")
