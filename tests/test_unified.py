from __future__ import annotations

from collections.abc import Callable

import httpx

import placesapi
from placesapi import (
    Geocoder,
    GooglePlacesClient,
    KakaoLocalClient,
    NaverCloudGeocodeClient,
    NaverLocalSearchClient,
    PlaceSearcher,
)

from .conftest import load

MockFactory = Callable[[Callable[[httpx.Request], httpx.Response]], httpx.AsyncClient]


def test_protocols() -> None:
    assert isinstance(KakaoLocalClient("k"), PlaceSearcher)
    assert isinstance(KakaoLocalClient("k"), Geocoder)
    assert isinstance(NaverLocalSearchClient("i", "s"), PlaceSearcher)
    assert isinstance(GooglePlacesClient("k"), PlaceSearcher)
    assert isinstance(NaverCloudGeocodeClient("i", "k"), Geocoder)


async def test_search_places_across_providers(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "dapi.kakao.com":
            return httpx.Response(200, json=load("kakao_keyword.json"))
        if host == "openapi.naver.com":
            return httpx.Response(200, json=load("naver_local.json"))
        return httpx.Response(200, json=load("google_text_search.json"))

    async with mock_client(handler) as http:
        searchers: list[PlaceSearcher] = [
            KakaoLocalClient("k", http_client=http),
            NaverLocalSearchClient("i", "s", http_client=http),
            GooglePlacesClient("g", http_client=http),
        ]
        results = {s.provider: await s.search_places("감천", limit=5) for s in searchers}
    assert {p.provider for places in results.values() for p in places} == {
        "kakao", "naver", "google",
    }
    for places in results.values():
        for place in places:
            assert place.lon is not None and 124 < place.lon < 132
            assert place.lat is not None and 33 < place.lat < 39
            assert place.raw


def test_public_exports_resolve() -> None:
    for name in placesapi.__all__:
        assert hasattr(placesapi, name), name
