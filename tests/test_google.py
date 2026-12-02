from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from placesapi import (
    DEFAULT_FIELD_MASK,
    GooglePlacesClient,
    PlacesApiAuthError,
    PlacesApiInvalidParameterError,
    PlacesApiParseError,
    PlacesApiRateLimitError,
    PlacesApiSchemaDriftError,
)
from placesapi.google import parse_text_search_response, requested_place_fields

from .conftest import load

KEY = "AIza-google-secret"
MockFactory = Callable[[Callable[[httpx.Request], httpx.Response]], httpx.AsyncClient]


async def test_text_search_request_and_parse(mock_client: MockFactory) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=load("google_text_search.json"))

    async with mock_client(handler) as http:
        page = await GooglePlacesClient(KEY, http_client=http).text_search(
            "감천문화마을", language_code="ko", page_size=5
        )
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://places.googleapis.com/v1/places:searchText"
    assert request.headers["X-Goog-Api-Key"] == KEY
    assert request.headers["X-Goog-FieldMask"] == ",".join(DEFAULT_FIELD_MASK)
    assert json.loads(request.content) == {
        "textQuery": "감천문화마을", "languageCode": "ko", "pageSize": 5,
    }
    first, second = page.places
    assert first.id == "ChIJ-google-gamcheon"
    assert (first.latitude, first.longitude) == (35.0973904, 129.0105924)
    assert first.primary_type_display_name == "관광 명소"
    assert second.primary_type_display_name is None  # 원천이 뺀 필드
    assert page.next_page_token is None
    place = first.to_place()
    assert place.provider == "google" and place.name == "감천문화마을"
    assert place.formatted_address == "부산 사하구 감내2로 203"
    assert place.road_address is None and place.jibun_address is None


def test_zero_results_body_is_empty_object() -> None:
    assert parse_text_search_response({}).places == ()


def test_drift_only_for_requested_core_fields() -> None:
    body = load("google_text_search.json")
    for place in body["places"]:
        place["title"] = place.pop("displayName")
    with pytest.raises(PlacesApiSchemaDriftError) as info:
        parse_text_search_response(body)
    assert info.value.missing_fields == {"displayName": ("displayName",)}
    # mask에 displayName을 넣지 않았으면 없어도 정상이다.
    page = parse_text_search_response(body, field_mask="places.id,places.location")
    assert page.places[0].display_name is None


def test_optional_fields_absent_everywhere_is_ok() -> None:
    body = load("google_text_search.json")
    for place in body["places"]:
        place.pop("primaryTypeDisplayName", None)
    page = parse_text_search_response(body, field_mask="*")
    assert len(page.places) == 2


def test_requested_place_fields() -> None:
    assert requested_place_fields(
        ["places.id", "places.displayName.text", "nextPageToken"]
    ) == frozenset({"id", "displayName"})
    assert requested_place_fields(["places.*"]) is None


def test_location_without_latitude_is_parse_error() -> None:
    body = load("google_text_search.json")
    body["places"][0]["location"] = {"longitude": 129.0}
    with pytest.raises(PlacesApiParseError):
        parse_text_search_response(body)


async def test_error_message_carries_google_status_and_reason(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"error": {
                "code": 403,
                "message": "Requests from this Android client application are blocked.",
                "status": "PERMISSION_DENIED",
                "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo",
                             "reason": "API_KEY_ANDROID_APP_BLOCKED"}],
            }},
        )

    async with mock_client(handler) as http:
        with pytest.raises(PlacesApiAuthError) as info:
            await GooglePlacesClient(KEY, http_client=http).text_search("x")
    message = str(info.value)
    assert info.value.code == "PERMISSION_DENIED"
    assert "google HTTP 403 PERMISSION_DENIED" in message
    assert "Android client" in message and "API_KEY_ANDROID_APP_BLOCKED" in message


async def test_resource_exhausted(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429, json={"error": {"code": 429, "message": "Quota exceeded",
                                 "status": "RESOURCE_EXHAUSTED"}},
        )

    async with mock_client(handler) as http:
        with pytest.raises(PlacesApiRateLimitError):
            await GooglePlacesClient(KEY, http_client=http).text_search("x")


async def test_field_mask_and_page_size_validation(mock_client: MockFactory) -> None:
    async with mock_client(lambda r: httpx.Response(500)) as http:
        client = GooglePlacesClient(KEY, http_client=http)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.text_search("x", field_mask="")
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.text_search("x", field_mask="places.id, places.name x")
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.text_search("x", page_size=21)


async def test_extra_body_and_bias(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["rankPreference"] == "DISTANCE"
        assert body["locationBias"]["circle"]["radius"] == 500.0
        assert request.headers["X-Goog-FieldMask"] == "places.id,nextPageToken"
        return httpx.Response(200, json={"places": [{"id": "a"}], "nextPageToken": "tok"})

    async with mock_client(handler) as http:
        page = await GooglePlacesClient(KEY, http_client=http).text_search(
            "x",
            field_mask=["places.id", "nextPageToken"],
            location_bias={"circle": {"center": {"latitude": 35.0, "longitude": 129.0},
                                      "radius": 500.0}},
            extra_body={"rankPreference": "DISTANCE"},
        )
    assert page.next_page_token == "tok"
