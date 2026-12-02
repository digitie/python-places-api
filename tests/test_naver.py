from __future__ import annotations

import logging
from collections.abc import Callable

import httpx
import pytest

from placesapi import (
    MAPS_GEOCODE_BASE_URL,
    NaverCloudGeocodeClient,
    NaverLocalSearchClient,
    PlacesApiAuthError,
    PlacesApiBadRequestError,
    PlacesApiInvalidParameterError,
    PlacesApiParseError,
    PlacesApiRateLimitError,
    PlacesApiSchemaDriftError,
    PlacesApiSchemaDriftWarning,
    PlacesApiServerError,
    clean_naver_title,
)
from placesapi.naver import parse_geocode_response, parse_local_search_response

from .conftest import load

CID, CSECRET = "naver-id-ABC", "naver-secret-XYZ"
KID, KSECRET = "ncp-key-id-111", "ncp-key-222"
MockFactory = Callable[[Callable[[httpx.Request], httpx.Response]], httpx.AsyncClient]


async def test_local_search_request_and_parse(mock_client: MockFactory) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=load("naver_local.json"))

    async with mock_client(handler) as http:
        page = await NaverLocalSearchClient(CID, CSECRET, http_client=http).search(
            "감천", display=5
        )
    request = seen[0]
    assert request.url.host == "openapi.naver.com"
    assert request.url.path == "/v1/search/local.json"
    assert request.headers["X-Naver-Client-Id"] == CID
    assert request.headers["X-Naver-Client-Secret"] == CSECRET
    assert dict(request.url.params) == {"query": "감천", "display": "5"}
    assert (page.total, page.start, page.display) == (2, 1, 2)
    first, second = page.items
    assert first.title == "<b>감천문화마을</b>"  # 원문 보존
    assert first.name == "감천문화마을"
    assert first.coord_system == "wgs84_e7"
    assert (first.lon, first.lat) == (129.0104393, 35.0986415)
    assert first.link is None and first.telephone is None
    assert second.name == "감천 커피&베이커리"  # <b> 제거 + &amp; 해제
    assert second.road_address is None
    place = first.to_place()
    assert place.id is None and place.provider == "naver"
    assert place.jibun_address == "부산광역시 사하구 감천동 1-14"
    assert place.raw["mapx"] == "1290104393"


def test_legacy_katec_coordinates_are_converted() -> None:
    page = parse_local_search_response(load("naver_local_katec.json"))
    (item,) = page.items
    assert item.coord_system == "katec"
    assert item.mapx == 309913.0
    assert item.lon == pytest.approx(126.97799765724326, abs=1e-7)
    assert item.lat == pytest.approx(37.566497062636536, abs=1e-7)


def test_zero_coordinates_are_missing_and_mixed_format_is_parse_error() -> None:
    body = load("naver_local.json")
    body["items"][0]["mapx"] = body["items"][0]["mapy"] = "0"
    item = parse_local_search_response(body).items[0]
    assert (item.lon, item.lat, item.coord_system) == (None, None, None)
    assert item.to_place().lon is None
    body["items"][0]["mapx"], body["items"][0]["mapy"] = "1290104393", "552080"
    with pytest.raises(PlacesApiParseError, match="disagree") as info:
        parse_local_search_response(body)
    assert info.value.__context__ is None


def test_outside_korea_is_parse_error() -> None:
    body = load("naver_local.json")
    body["items"][0]["mapx"] = "1390000000"
    with pytest.raises(PlacesApiParseError, match="outside Korea"):
        parse_local_search_response(body)


def test_text_fields_are_unescaped_consistently() -> None:
    body = load("naver_local.json")
    item = body["items"][0]
    item.update(
        category="카페,디저트&gt;베이커리",
        description="<b>감천</b> 빵&amp;커피",
        address="부산 사하구 감천동 1-14 A&amp;B빌딩",
        roadAddress="부산 사하구 감내2로 203 A&amp;B빌딩",
    )
    parsed = parse_local_search_response(body).items[0]
    assert parsed.category == "카페,디저트>베이커리"
    assert parsed.description == "감천 빵&커피"
    assert parsed.address == "부산 사하구 감천동 1-14 A&B빌딩"
    assert parsed.road_address == "부산 사하구 감내2로 203 A&B빌딩"
    assert parsed.raw["address"].endswith("A&amp;B빌딩")  # 원문 보존


def test_clean_title() -> None:
    assert clean_naver_title("<b>A</b> &lt;B&gt; &quot;C&quot;") == "A <B> \"C\""
    assert clean_naver_title("<B></B>") is None
    assert clean_naver_title(None) is None


def test_local_search_drift() -> None:
    body = load("naver_local.json")
    for item in body["items"]:
        item["lon"] = item.pop("mapx")
    with pytest.raises(PlacesApiSchemaDriftError) as info:
        parse_local_search_response(body)
    assert info.value.missing_fields == {"mapx": ("mapx",)}
    assert info.value.unknown_keys == ("lon",)


def test_local_search_bad_mapx_is_parse_error() -> None:
    body = load("naver_local.json")
    body["items"][0]["mapx"] = "1e30"
    with pytest.raises(PlacesApiParseError):
        parse_local_search_response(body)


async def test_local_search_limits_and_errors(mock_client: MockFactory) -> None:
    responses = iter(
        [
            httpx.Response(429, json={"errorMessage": "Rate limit exceeded", "errorCode": "012"}),
            httpx.Response(
                401, json={"errorMessage": f"Not Exist Client ID {CID}", "errorCode": "024"}
            ),
        ]
    )

    async with mock_client(lambda r: next(responses)) as http:
        client = NaverLocalSearchClient(CID, CSECRET, http_client=http)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search("x", display=6)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search("x", start=2)
        with pytest.raises(PlacesApiRateLimitError) as rate:
            await client.search("x")
        assert rate.value.code == "012"
        with pytest.raises(PlacesApiAuthError) as auth:
            await client.search("x")
    assert CID not in str(auth.value)


async def test_geocode_request_and_parse(mock_client: MockFactory) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=load("naver_geocode.json"))

    async with mock_client(handler) as http:
        client = NaverCloudGeocodeClient(KID, KSECRET, http_client=http)
        page = await client.geocode_page("불정로 6", coordinate=(127.1, 37.3), count=3)
        results = await client.geocode("불정로 6")
    request = seen[0]
    assert request.url.host == "naveropenapi.apigw.ntruss.com"
    assert request.url.path == "/map-geocode/v2/geocode"
    assert request.headers["X-NCP-APIGW-API-KEY-ID"] == KID
    assert request.headers["X-NCP-APIGW-API-KEY"] == KSECRET
    assert dict(request.url.params) == {
        "query": "불정로 6", "coordinate": "127.1,37.3", "count": "3",
    }
    assert page.total_count == 1 and page.error_message is None
    (address,) = page.addresses
    assert (address.x, address.y) == (127.1054328, 37.3595963)
    assert address.address_elements[0]["longName"] == "경기도"
    (result,) = results
    assert result.provider == "naver_cloud"
    assert result.road_address == "경기도 성남시 분당구 불정로 6 NAVER그린팩토리"
    assert result.address == result.road_address


async def test_geocode_new_maps_domain(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "maps.apigw.ntruss.com"
        return httpx.Response(200, json=load("naver_geocode.json"))

    async with mock_client(handler) as http:
        client = NaverCloudGeocodeClient(
            KID, KSECRET, http_client=http, base_url=MAPS_GEOCODE_BASE_URL
        )
        assert len(await client.geocode("x")) == 1


def test_geocode_zero_results() -> None:
    page = parse_geocode_response(
        {"status": "OK", "meta": {"totalCount": 0, "page": 1, "count": 0}, "addresses": [],
         "errorMessage": ""}
    )
    assert page.addresses == ()


@pytest.mark.parametrize(
    ("status", "error_type"),
    [("INVALID_REQUEST", PlacesApiBadRequestError), ("SYSTEM_ERROR", PlacesApiServerError)],
)
def test_geocode_body_error_is_not_swallowed(status: str, error_type: type[Exception]) -> None:
    with pytest.raises(error_type, match=status):
        parse_geocode_response(
            {"status": status, "meta": {}, "addresses": [], "errorMessage": "query is INVALID"}
        )


def test_geocode_drift_is_warn_only_while_unverified(caplog: pytest.LogCaptureFixture) -> None:
    """NCP 표는 실응답으로 확인하지 못해(키 401) 미검증 — raise 모드여도 경고·로그만 낸다."""
    body = load("naver_geocode.json")
    body["addresses"][0]["lng"] = body["addresses"][0].pop("x")
    with caplog.at_level(logging.WARNING, logger="placesapi"):
        with pytest.warns(PlacesApiSchemaDriftWarning, match=r"x<-x\[미검증\]"):
            page = parse_geocode_response(body)
    assert page.addresses[0].x is None
    assert "schema drift" in caplog.text and "127.1054328" not in caplog.text
    with pytest.raises(PlacesApiParseError):
        parse_geocode_response({"addresses": []})


async def test_geocode_http_auth_error(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"errorCode": "200", "message": "Authentication Failed",
                            "details": "Invalid authentication information."}},
        )

    async with mock_client(handler) as http:
        with pytest.raises(PlacesApiAuthError) as info:
            await NaverCloudGeocodeClient(KID, KSECRET, http_client=http).geocode("x")
    assert info.value.code == "200"
    assert "Authentication Failed" in str(info.value)


async def test_geocode_quota_error(mock_client: MockFactory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": {"errorCode": "400", "message": "Quota Exceeded"}}
        )

    async with mock_client(handler) as http:
        with pytest.raises(PlacesApiRateLimitError):
            await NaverCloudGeocodeClient(KID, KSECRET, http_client=http).geocode("x")
