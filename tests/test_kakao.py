from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from placesapi import (
    KakaoLocalClient,
    PlacesApiAuthError,
    PlacesApiBadRequestError,
    PlacesApiConfigError,
    PlacesApiConnectionError,
    PlacesApiInvalidParameterError,
    PlacesApiParseError,
    PlacesApiRateLimitError,
    PlacesApiSchemaDriftError,
    PlacesApiSchemaDriftWarning,
    PlacesApiServerError,
    PlacesApiTimeoutError,
)
from placesapi.kakao import parse_address_response, parse_keyword_response

from .conftest import load

KEY = "kakao-secret-KEY-123"
MockFactory = Callable[[Callable[[httpx.Request], httpx.Response]], httpx.AsyncClient]


async def test_keyword_request_and_parse(mock_client: MockFactory) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=load("kakao_keyword.json"))

    async with mock_client(handler) as http:
        client = KakaoLocalClient(KEY, http_client=http)
        page = await client.search_keyword("감천", size=5, sort="accuracy")
    request = seen[0]
    assert request.url.path == "/v2/local/search/keyword.json"
    assert request.headers["Authorization"] == f"KakaoAK {KEY}"
    assert dict(request.url.params) == {"query": "감천", "size": "5", "sort": "accuracy"}
    assert KEY not in str(request.url)
    assert page.meta.total_count == 2 and page.meta.is_end is True
    first, second = page.documents
    assert first.id == "26338954"
    assert first.x == 127.05902969025047 and first.y == 37.51207412593136
    assert first.category_group_code is None  # "" → None
    assert first.distance is None
    assert second.phone is None
    place = second.to_place()
    assert (place.provider, place.name, place.lon, place.lat) == (
        "kakao", "감천문화마을", 129.010592, 35.09739,
    )
    assert place.road_address == "부산 사하구 감내2로 203"
    assert place.jibun_address == "부산 사하구 감천동 산10-2"
    assert place.url == "http://place.map.kakao.com/11111111"
    assert place.raw["category_group_code"] == "AT4"


async def test_address_parse_and_geocode(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/local/search/address.json"
        return httpx.Response(200, json=load("kakao_address.json"))

    async with mock_client(handler) as http:
        results = await KakaoLocalClient(KEY, http_client=http).geocode("해운대해변로 264")
    (result,) = results
    assert result.provider == "kakao"
    assert (result.lon, result.lat) == (129.1604, 35.1587)
    assert result.road_address == "부산 해운대구 해운대해변로 264"
    assert result.jibun_address == "부산 해운대구 우동 1411"


def test_address_null_sub_objects() -> None:
    body = load("kakao_address.json")
    body["documents"][0]["road_address"] = None
    page = parse_address_response(body)
    assert page.documents[0].road_address is None
    assert page.documents[0].address is not None
    assert page.documents[0].address.b_code == "2635010500"
    assert page.documents[0].address.sub_address_no is None


def test_empty_documents_skip_drift_check() -> None:
    page = parse_keyword_response(
        {"meta": {"total_count": 0, "pageable_count": 0, "is_end": True}, "documents": []}
    )
    assert page.documents == ()


def test_key_renamed_in_every_row_is_schema_drift() -> None:
    body = load("kakao_keyword.json")
    for doc in body["documents"]:
        doc["placeName"] = doc.pop("place_name")
    with pytest.raises(PlacesApiSchemaDriftError) as info:
        parse_keyword_response(body)
    err = info.value
    assert err.missing_fields == {"place_name": ("place_name",)}
    assert err.unknown_keys == ("placeName",)
    assert err.endpoint == "kakao:search/keyword.json documents"
    assert isinstance(err, PlacesApiParseError)
    assert "감천" not in str(err)  # 값은 싣지 않는다


def test_key_missing_in_some_rows_is_sparse_not_drift() -> None:
    body = load("kakao_keyword.json")
    del body["documents"][0]["phone"]
    page = parse_keyword_response(body)
    assert page.documents[0].phone is None


def test_optional_distance_absent_everywhere_is_ok() -> None:
    body = load("kakao_keyword.json")
    for doc in body["documents"]:
        del doc["distance"]
    assert len(parse_keyword_response(body).documents) == 2


def test_nested_road_address_drift() -> None:
    body = load("kakao_address.json")
    road = body["documents"][0]["road_address"]
    road["roadName"] = road.pop("road_name")
    with pytest.raises(PlacesApiSchemaDriftError) as info:
        parse_address_response(body)
    assert info.value.endpoint.endswith("documents.road_address")


def test_meta_drift_and_warn_mode() -> None:
    body = load("kakao_keyword.json")
    del body["meta"]["is_end"]
    with pytest.raises(PlacesApiSchemaDriftError):
        parse_keyword_response(body)
    with pytest.warns(PlacesApiSchemaDriftWarning):
        page = parse_keyword_response(copy.deepcopy(body), schema_drift="warn")
    assert page.meta.is_end is None


@pytest.mark.parametrize(
    "body",
    [
        {"meta": {"total_count": 0, "pageable_count": 0, "is_end": True}},
        {"meta": {"total_count": 0, "pageable_count": 0, "is_end": True}, "documents": ""},
        {"documents": []},
    ],
)
def test_broken_envelope_is_parse_error_not_empty(body: dict[str, Any]) -> None:
    with pytest.raises(PlacesApiParseError):
        parse_keyword_response(body)


def test_unparseable_coordinate_is_parse_error() -> None:
    body = load("kakao_keyword.json")
    body["documents"][0]["x"] = "east"
    with pytest.raises(PlacesApiParseError, match="'x' is not a number"):
        parse_keyword_response(body)


async def test_auth_error_redacts_key(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401, json={"errorType": "AccessDeniedError", "message": f"wrong appKey({KEY})"}
        )

    async with mock_client(handler) as http:
        with pytest.raises(PlacesApiAuthError) as info:
            await KakaoLocalClient(KEY, http_client=http).search_keyword("x")
    err = info.value
    assert err.http_status == 401 and err.code == "AccessDeniedError"
    assert KEY not in str(err) and "<REDACTED>" in str(err)


async def test_rate_limit_with_retry_after(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "7"},
            json={"errorType": "RequestThrottled", "message": "API limit has been exceeded."},
        )

    async with mock_client(handler) as http:
        with pytest.raises(PlacesApiRateLimitError) as info:
            await KakaoLocalClient(KEY, http_client=http).search_keyword("x")
    assert info.value.retry_after == 7.0
    assert info.value.http_status == 429


async def test_quota_code_on_400_is_rate_limit(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": -10, "msg": "API limit exceeded"})

    async with mock_client(handler) as http:
        with pytest.raises(PlacesApiRateLimitError) as info:
            await KakaoLocalClient(KEY, http_client=http).search_keyword("x")
    assert info.value.retry_after is None


async def test_bad_request_and_server_error(mock_client: MockFactory) -> None:
    statuses = iter([400, 503])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(next(statuses), text="nope")

    async with mock_client(handler) as http:
        client = KakaoLocalClient(KEY, http_client=http)
        with pytest.raises(PlacesApiBadRequestError):
            await client.search_keyword("x")
        with pytest.raises(PlacesApiServerError):
            await client.search_keyword("x")


async def test_retry_on_server_error_when_enabled(mock_client: MockFactory) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503)
        return httpx.Response(200, json=load("kakao_keyword.json"))

    async with mock_client(handler) as http:
        client = KakaoLocalClient(KEY, http_client=http, max_retries=1, retry_backoff=0)
        page = await client.search_keyword("x")
    assert calls["n"] == 2 and len(page.documents) == 2


async def test_no_retry_by_default(mock_client: MockFactory) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    async with mock_client(handler) as http:
        with pytest.raises(PlacesApiServerError):
            await KakaoLocalClient(KEY, http_client=http).search_keyword("x")
    assert calls["n"] == 1


async def test_timeout_and_connection_errors(mock_client: MockFactory) -> None:
    errors = iter([httpx.ReadTimeout("slow"), httpx.ConnectError("down")])

    def handler(request: httpx.Request) -> httpx.Response:
        raise next(errors)

    async with mock_client(handler) as http:
        client = KakaoLocalClient(KEY, http_client=http, timeout=1.5)
        with pytest.raises(PlacesApiTimeoutError):
            await client.search_keyword("x")
        with pytest.raises(PlacesApiConnectionError):
            await client.search_keyword("x")


async def test_non_json_200_is_parse_error(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>maintenance</html>")

    async with mock_client(handler) as http:
        with pytest.raises(PlacesApiParseError):
            await KakaoLocalClient(KEY, http_client=http).search_keyword("x")


async def test_local_parameter_validation(mock_client: MockFactory) -> None:
    async with mock_client(lambda r: httpx.Response(500)) as http:
        client = KakaoLocalClient(KEY, http_client=http)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_keyword("x", size=16)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_keyword("x", page=46)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_address("x", size=31)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_keyword("  ")
    with pytest.raises(PlacesApiConfigError):
        KakaoLocalClient("  ")
    with pytest.raises(PlacesApiInvalidParameterError):
        KakaoLocalClient(KEY, schema_drift="ignore")  # type: ignore[arg-type]
    assert KEY not in repr(KakaoLocalClient(KEY))


async def test_owned_client_lifecycle() -> None:
    async with KakaoLocalClient(KEY, timeout=2.0) as client:
        pass
    with pytest.raises(RuntimeError):
        await client.search_keyword("x")
