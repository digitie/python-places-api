"""실제 원천 호출(opt-in). 값이 아니라 **키 존재·타입**(형식)을 본다.

실행: ``PLACES_API_LIVE=1 pytest -m live``. 키 환경 변수 이름은 kor-travel-concierge와 같다.
provider마다 키가 없으면 그 provider만 건너뛴다. 키는 출력하지 않는다.
구글 결과는 시험 안에서만 쓰고 어디에도 표시하지 않는다(Places 이용 약관).
"""

from __future__ import annotations

import os

import pytest

from placesapi import (
    GooglePlacesClient,
    KakaoLocalClient,
    NaverCloudGeocodeClient,
    NaverLocalSearchClient,
    PlacesApiAuthError,
)

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("PLACES_API_LIVE") != "1", reason="PLACES_API_LIVE=1 아님"),
]


def _env(*names: str) -> tuple[str, ...]:
    values = tuple(os.environ.get(name, "").strip() for name in names)
    if not all(values):
        pytest.skip(f"키 없음: {', '.join(n for n, v in zip(names, values, strict=True) if not v)}")
    return values


def _in_korea(lon: float | None, lat: float | None) -> None:
    assert lon is not None and lat is not None
    assert 124.0 < lon < 132.0 and 33.0 < lat < 39.0


async def test_live_kakao_keyword() -> None:
    (key,) = _env("KAKAO_REST_API_KEY")
    async with KakaoLocalClient(key, timeout=10) as client:
        page = await client.search_keyword("감천문화마을", size=3)
    assert page.meta.total_count is not None and page.meta.is_end is not None
    assert page.documents
    doc = page.documents[0]
    for raw_key in ("id", "place_name", "category_name", "category_group_code", "phone",
                    "address_name", "road_address_name", "x", "y", "place_url"):
        assert raw_key in doc.raw, raw_key
    _in_korea(doc.x, doc.y)


async def test_live_kakao_address() -> None:
    (key,) = _env("KAKAO_REST_API_KEY")
    async with KakaoLocalClient(key, timeout=10) as client:
        page = await client.search_address("부산 사하구 감내2로 203", size=1)
    assert page.documents
    doc = page.documents[0]
    assert doc.address_type is not None
    assert doc.road_address is not None or doc.address is not None
    _in_korea(doc.x, doc.y)


async def test_live_naver_local_search() -> None:
    client_id, secret = _env("NAVER_SEARCH_CLIENT_ID", "NAVER_SEARCH_CLIENT_SECRET")
    async with NaverLocalSearchClient(client_id, secret, timeout=10) as client:
        page = await client.search("감천문화마을", display=3)
    assert page.total is not None and page.items
    item = page.items[0]
    for raw_key in ("title", "link", "category", "address", "roadAddress", "mapx", "mapy"):
        assert raw_key in item.raw, raw_key
    # 2023-08 개편 뒤 형식이 유지되는지(바뀌면 coord_system이 katec로 드러난다).
    assert item.coord_system == "wgs84_e7"
    _in_korea(item.lon, item.lat)


async def test_live_naver_cloud_geocode() -> None:
    key_id, key = _env("NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET")
    async with NaverCloudGeocodeClient(key_id, key, timeout=10) as client:
        try:
            page = await client.geocode_page("부산 사하구 감내2로 203", count=1)
        except PlacesApiAuthError as exc:
            # 401 errorCode 200: 키가 Maps Geocoding 권한이 없다(2026-12-02 concierge 키가 그랬다).
            # 라이브러리 결함이 아니라 키 문제라 실패가 아니라 건너뛴다. 표는 미검증으로 남는다.
            if exc.http_status == 401 and exc.code == "200":
                pytest.skip(f"NCP 키 Maps Geocoding 인증 실패(401 errorCode 200): {exc.message}")
            raise
    assert page.status == "OK" and page.addresses
    address = page.addresses[0]
    for raw_key in ("roadAddress", "jibunAddress", "addressElements", "x", "y"):
        assert raw_key in address.raw, raw_key
    _in_korea(address.x, address.y)


async def test_live_google_text_search() -> None:
    (key,) = _env("GOOGLE_PLACES_API_KEY")
    async with GooglePlacesClient(key, timeout=10) as client:
        page = await client.text_search("감천문화마을", language_code="ko", page_size=2)
    assert page.places
    place = page.places[0]
    for raw_key in ("id", "displayName", "formattedAddress", "location"):
        assert raw_key in place.raw, raw_key
    _in_korea(place.longitude, place.latitude)


async def test_live_kakao_category_and_reverse_geocode() -> None:
    (key,) = _env("KAKAO_REST_API_KEY")
    async with KakaoLocalClient(key, timeout=10) as client:
        cat = await client.search_category("CE7", x=129.0105, y=35.0975, radius=1000, size=2)
        addr = await client.coord_to_address(129.0105, 35.0975)
        region = await client.coord_to_region(129.0105, 35.0975)
        unified = await client.reverse_geocode(129.0105, 35.0975)
    assert cat.documents
    assert addr.documents
    assert region.documents
    assert unified


async def test_live_google_nearby_and_get_place() -> None:
    (key,) = _env("GOOGLE_PLACES_API_KEY")
    async with GooglePlacesClient(key, timeout=10) as client:
        nearby = await client.search_nearby(35.0975, 129.0105, 500.0, max_result_count=2)
        assert nearby.places
        place_id = nearby.places[0].id
        assert place_id is not None
        detail = await client.get_place(place_id, language_code="ko")
    assert detail.id == place_id
    _in_korea(detail.longitude, detail.latitude)
