"""P2 수정 사항 및 확장 엔드포인트(카테고리 검색·역지오코딩·주변 검색·장소 상세) 단위 시험."""

from __future__ import annotations

import datetime
import email.utils

import httpx
import pytest

from placesapi import (
    GOOGLE_GEOCODE_BASE_URL,
    GooglePlacesClient,
    KakaoLocalClient,
    NaverCloudGeocodeClient,
    NaverLocalSearchClient,
    PlacesApiAuthError,
    PlacesApiBadRequestError,
    PlacesApiConnectionError,
    PlacesApiInvalidParameterError,
    PlacesApiParseError,
    PlacesApiRateLimitError,
    PlacesApiSchemaDriftWarning,
    PlacesApiServerError,
    PlacesApiTimeoutError,
    ReverseGeocoder,
    ReverseGeocodeResult,
)
from placesapi._http import parse_retry_after, redact
from placesapi.google import parse_reverse_geocode_response as parse_google_reverse_geocode
from placesapi.google import parse_text_search_response
from placesapi.naver import parse_reverse_geocode_response as parse_naver_reverse_geocode


def _mock_client(handler: httpx.AsyncBaseTransport | object) -> httpx.AsyncClient:
    if isinstance(handler, httpx.AsyncBaseTransport):
        return httpx.AsyncClient(transport=handler)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# P2 수정 검증
# ---------------------------------------------------------------------------


def test_parse_retry_after_rejects_non_finite_and_handles_naive_http_date() -> None:
    assert parse_retry_after("nan") is None
    assert parse_retry_after("inf") is None
    assert parse_retry_after("-inf") is None
    assert parse_retry_after("NaN") is None
    assert parse_retry_after("Infinity") is None

    # 타임존 없는 naive HTTP-date는 로컬 타임존이 아니라 UTC로 해석한다.
    fixed_now = datetime.datetime(2026, 12, 20, 12, 0, 0, tzinfo=datetime.UTC).timestamp()
    # RFC 2822 형식에서 tz를 뺀 문자열(parsedate_to_datetime이 naive datetime 반환)
    naive_date = "Sun, 20 Dec 2026 12:00:30"
    parsed = email.utils.parsedate_to_datetime(naive_date)
    assert parsed.tzinfo is None
    assert parse_retry_after(naive_date, now=fixed_now) == pytest.approx(30.0)


async def test_timeout_and_connection_errors_include_url() -> None:
    def raise_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    def raise_connect(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async with KakaoLocalClient("k-secret", http_client=_mock_client(raise_timeout)) as client:
        with pytest.raises(PlacesApiTimeoutError) as exc_info:
            await client.search_keyword("부산")
        assert exc_info.value.url == "https://dapi.kakao.com/v2/local/search/keyword.json"

    async with KakaoLocalClient("k-secret", http_client=_mock_client(raise_connect)) as client:
        with pytest.raises(PlacesApiConnectionError) as exc_info2:
            await client.search_keyword("부산")
        assert exc_info2.value.url == "https://dapi.kakao.com/v2/local/search/keyword.json"


async def test_naver_cloud_geocode_retries_http_200_system_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json={"status": "SYSTEM_ERROR", "errorMessage": "temporary failure"},
            )
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "meta": {"totalCount": 1, "page": 1, "count": 1},
                "addresses": [
                    {
                        "roadAddress": "부산광역시 사하구 감내2로 203",
                        "jibunAddress": "부산광역시 사하구 감천동 10-13",
                        "englishAddress": "203, Gamnae 2-ro",
                        "addressElements": [],
                        "x": "129.0105",
                        "y": "35.0975",
                        "distance": 0.0,
                    }
                ],
                "errorMessage": "",
            },
        )

    async with NaverCloudGeocodeClient(
        "ncp-id",
        "ncp-key",
        http_client=_mock_client(handler),
        max_retries=1,
        retry_backoff=0.0,
    ) as client:
        page = await client.geocode_page("부산 사하구 감내2로 203")
    assert calls == 2
    assert len(page.addresses) == 1


def test_google_partial_location_field_mask() -> None:
    body_lat_only = {"places": [{"location": {"latitude": 35.0975}}]}
    page = parse_text_search_response(
        body_lat_only, field_mask=["places.location.latitude"]
    )
    assert page.places[0].latitude == pytest.approx(35.0975)
    assert page.places[0].longitude is None

    body_lon_only = {"places": [{"location": {"longitude": 129.0105}}]}
    page2 = parse_text_search_response(
        body_lon_only, field_mask=["places.location.longitude"]
    )
    assert page2.places[0].latitude is None
    assert page2.places[0].longitude == pytest.approx(129.0105)

    # 전체 location을 요청했는데 한쪽이 빠지면 여전히 파싱 오류다.
    with pytest.raises(PlacesApiParseError):
        parse_text_search_response(body_lat_only, field_mask=["places.location"])


# ---------------------------------------------------------------------------
# 카카오 확장: search_category, coord_to_address, coord_to_region, reverse_geocode
# ---------------------------------------------------------------------------


async def test_kakao_search_category() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "meta": {"total_count": 1, "pageable_count": 1, "is_end": True},
                "documents": [
                    {
                        "id": "12345",
                        "place_name": "감천카페",
                        "category_name": "음식점 > 카페",
                        "category_group_code": "CE7",
                        "category_group_name": "카페",
                        "phone": "051-000-0000",
                        "address_name": "부산 사하구 감천동 10-13",
                        "road_address_name": "부산 사하구 감내2로 203",
                        "x": "129.0105",
                        "y": "35.0975",
                        "place_url": "http://place.map.kakao.com/12345",
                        "distance": "120",
                    }
                ],
            },
        )

    async with KakaoLocalClient("k-key", http_client=_mock_client(handler)) as client:
        page = await client.search_category("CE7", x=129.01, y=35.09, radius=500, size=5)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_category("   ")
    assert captured[0].url.path == "/v2/local/search/category.json"
    assert captured[0].url.params["category_group_code"] == "CE7"
    assert page.documents[0].place_name == "감천카페"
    assert page.documents[0].distance == 120


async def test_kakao_coord_to_address_and_reverse_geocode() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/local/geo/coord2address.json"
        return httpx.Response(
            200,
            json={
                "meta": {"total_count": 1},
                "documents": [
                    {
                        "road_address": {
                            "address_name": "부산 사하구 감내2로 203",
                            "region_1depth_name": "부산",
                            "region_2depth_name": "사하구",
                            "region_3depth_name": "감천동",
                            "road_name": "감내2로",
                            "underground_yn": "N",
                            "main_building_no": "203",
                            "sub_building_no": "",
                            "building_name": "감천문화마을 안내센터",
                            "zone_no": "49368",
                        },
                        "address": {
                            "address_name": "부산 사하구 감천동 10-13",
                            "region_1depth_name": "부산",
                            "region_2depth_name": "사하구",
                            "region_3depth_name": "감천동",
                            "mountain_yn": "N",
                            "main_address_no": "10",
                            "sub_address_no": "13",
                            "zip_code": "",
                        },
                    }
                ],
            },
        )

    async with KakaoLocalClient("k-key", http_client=_mock_client(handler)) as client:
        assert isinstance(client, ReverseGeocoder)
        results = await client.reverse_geocode(129.0105, 35.0975)
    assert len(results) == 1
    r = results[0]
    assert isinstance(r, ReverseGeocodeResult)
    assert r.provider == "kakao"
    assert r.road_address == "부산 사하구 감내2로 203"
    assert r.jibun_address == "부산 사하구 감천동 10-13"
    assert r.region_1depth == "부산"
    assert r.lon == pytest.approx(129.0105)
    assert r.lat == pytest.approx(35.0975)


async def test_kakao_coord_to_region() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/local/geo/coord2regioncode.json"
        return httpx.Response(
            200,
            json={
                "meta": {"total_count": 2},
                "documents": [
                    {
                        "region_type": "B",
                        "code": "2638010400",
                        "address_name": "부산광역시 사하구 감천동",
                        "region_1depth_name": "부산광역시",
                        "region_2depth_name": "사하구",
                        "region_3depth_name": "감천동",
                        "region_4depth_name": "",
                        "x": 129.0105,
                        "y": 35.0975,
                    },
                    {
                        "region_type": "H",
                        "code": "2638056000",
                        "address_name": "부산광역시 사하구 감천2동",
                        "region_1depth_name": "부산광역시",
                        "region_2depth_name": "사하구",
                        "region_3depth_name": "감천2동",
                        "region_4depth_name": "",
                        "x": 129.0105,
                        "y": 35.0975,
                    },
                ],
            },
        )

    async with KakaoLocalClient("k-key", http_client=_mock_client(handler)) as client:
        page = await client.coord_to_region(129.0105, 35.0975)
    assert page.meta.total_count == 2
    assert [d.region_type for d in page.documents] == ["B", "H"]
    assert page.documents[0].code == "2638010400"


# ---------------------------------------------------------------------------
# 구글 확장: search_nearby, get_place, reverse_geocode
# ---------------------------------------------------------------------------


async def test_google_search_nearby_and_get_place() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path == "/v1/places:searchNearby":
            return httpx.Response(
                200,
                json={
                    "places": [
                        {
                            "id": "ChIJtest1",
                            "displayName": {"text": "감천문화마을", "languageCode": "ko"},
                            "formattedAddress": "대한민국 부산광역시 사하구 감내2로 203",
                            "location": {"latitude": 35.0975, "longitude": 129.0105},
                            "primaryTypeDisplayName": {"text": "관광 명소", "languageCode": "ko"},
                        }
                    ]
                },
            )
        if request.url.path == "/v1/places/ChIJtest1":
            return httpx.Response(
                200,
                json={
                    "id": "ChIJtest1",
                    "displayName": {"text": "감천문화마을", "languageCode": "ko"},
                    "formattedAddress": "대한민국 부산광역시 사하구 감내2로 203",
                    "location": {"latitude": 35.0975, "longitude": 129.0105},
                    "primaryTypeDisplayName": {"text": "관광 명소", "languageCode": "ko"},
                },
            )
        return httpx.Response(404)

    async with GooglePlacesClient("g-secret", http_client=_mock_client(handler)) as client:
        nearby = await client.search_nearby(
            35.0975,
            129.0105,
            500.0,
            included_types=["tourist_attraction"],
            max_result_count=5,
            rank_preference="DISTANCE",
        )
        assert len(nearby.places) == 1
        assert nearby.places[0].id == "ChIJtest1"

        detail = await client.get_place("places/ChIJtest1", language_code="ko")
        assert detail.display_name == "감천문화마을"

        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_nearby(35.0, 129.0, 0)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_nearby(35.0, 129.0, 100, max_result_count=25)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.get_place("../etc/passwd")

    assert captured[1].headers["X-Goog-FieldMask"].startswith("id,")


async def test_google_reverse_geocode_query_auth_and_status_errors() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        latlng = request.url.params.get("latlng")
        if latlng == "0.0,0.0":
            return httpx.Response(200, json={"status": "ZERO_RESULTS", "results": []})
        if latlng == "1.0,1.0":
            return httpx.Response(
                200, json={"status": "OVER_QUERY_LIMIT", "error_message": "quota exceeded"}
            )
        if latlng == "2.0,2.0":
            return httpx.Response(
                200, json={"status": "UNKNOWN_ERROR", "error_message": "try again"}
            )
        if latlng == "3.0,3.0":
            return httpx.Response(
                200, json={"status": "INVALID_REQUEST", "error_message": "bad param"}
            )
        if latlng == "4.0,4.0":
            return httpx.Response(
                200, json={"status": "REQUEST_DENIED", "error_message": "api key invalid"}
            )
        if latlng == "5.0,5.0":
            return httpx.Response(
                200, json={"status": "OVER_DAILY_LIMIT", "error_message": "billing cap"}
            )
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "results": [
                    {
                        "place_id": "ChIJtest1",
                        "formatted_address": "대한민국 부산광역시 사하구 감내2로 203",
                        "geometry": {"location": {"lat": 35.0975, "lng": 129.0105}},
                        "address_components": [
                            {"long_name": "부산광역시", "types": ["administrative_area_level_1"]},
                            {"long_name": "사하구", "types": ["sublocality_level_1"]},
                            {"long_name": "감천동", "types": ["sublocality_level_2"]},
                        ],
                        "types": ["street_address"],
                    }
                ],
            },
        )

    async with GooglePlacesClient("g-secret-key", http_client=_mock_client(handler)) as client:
        assert isinstance(client, ReverseGeocoder)
        results = await client.reverse_geocode(129.0105, 35.0975)
        assert len(results) == 1
        assert results[0].provider == "google"
        assert results[0].formatted_address == "대한민국 부산광역시 사하구 감내2로 203"
        assert results[0].region_1depth == "부산광역시"
        assert results[0].region_2depth == "사하구"
        assert results[0].region_3depth == "감천동"
        assert captured[0].url.params["key"] == "g-secret-key"
        assert "X-Goog-Api-Key" not in captured[0].headers

        assert await client.reverse_geocode(0.0, 0.0) == []
        with pytest.raises(PlacesApiRateLimitError) as rl_exc:
            await client.reverse_geocode(1.0, 1.0)
        assert rl_exc.value.url == f"{GOOGLE_GEOCODE_BASE_URL}/maps/api/geocode/json"
        with pytest.raises(PlacesApiServerError):
            await client.reverse_geocode(2.0, 2.0)
        with pytest.raises(PlacesApiBadRequestError):
            await client.reverse_geocode(3.0, 3.0)
        with pytest.raises(PlacesApiAuthError) as auth_exc:
            await client.reverse_geocode(4.0, 4.0)
        assert auth_exc.value.code == "REQUEST_DENIED"
        assert auth_exc.value.url == f"{GOOGLE_GEOCODE_BASE_URL}/maps/api/geocode/json"
        with pytest.raises(PlacesApiRateLimitError) as daily_exc:
            await client.reverse_geocode(5.0, 5.0)
        assert daily_exc.value.code == "OVER_DAILY_LIMIT"


# ---------------------------------------------------------------------------
# 네이버 클라우드 확장: reverse_geocode_page, reverse_geocode
# ---------------------------------------------------------------------------


async def test_naver_cloud_reverse_geocode_and_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/map-reversegeocode/v2/gc"
        coords = request.url.params.get("coords")
        if coords == "0.0,0.0":
            return httpx.Response(
                200,
                json={
                    "status": {"code": 3, "name": "no results", "message": "query has no results"}
                },
            )
        if coords == "1.0,1.0":
            return httpx.Response(
                200,
                json={"status": {"code": 500, "name": "system error", "message": "oops"}},
            )
        if coords == "2.0,2.0":
            return httpx.Response(
                200,
                json={"status": {"code": 100, "name": "invalid", "message": "bad coords"}},
            )
        return httpx.Response(
            200,
            json={
                "status": {"code": 0, "name": "ok", "message": "done"},
                "results": [
                    {
                        "name": "roadaddr",
                        "code": {"id": "2638010400", "type": "L", "mappingId": "08380104"},
                        "region": {
                            "area0": {"name": "kr"},
                            "area1": {"name": "부산광역시"},
                            "area2": {"name": "사하구"},
                            "area3": {"name": "감천동"},
                            "area4": {"name": ""},
                        },
                        "land": {
                            "name": "감내2로",
                            "number1": "203",
                            "number2": "",
                            "addition0": {"type": "building", "value": "감천문화마을"},
                        },
                    }
                ],
            },
        )

    async with NaverCloudGeocodeClient("ncp-id", "ncp-key", http_client=_mock_client(handler)) as c:
        assert isinstance(c, ReverseGeocoder)
        results = await c.reverse_geocode(129.0105, 35.0975)
        assert len(results) == 1
        assert results[0].provider == "naver_cloud"
        assert results[0].road_address == "부산광역시 사하구 감내2로 203"
        assert results[0].region_1depth == "부산광역시"
        assert results[0].region_2depth == "사하구"
        assert results[0].region_3depth == "감천동"

        assert await c.reverse_geocode(0.0, 0.0) == []
        with pytest.raises(PlacesApiServerError) as srv_exc:
            await c.reverse_geocode(1.0, 1.0)
        assert srv_exc.value.url == "https://naveropenapi.apigw.ntruss.com/map-reversegeocode/v2/gc"
        with pytest.raises(PlacesApiBadRequestError) as bad_exc:
            await c.reverse_geocode(2.0, 2.0)
        assert bad_exc.value.url == "https://naveropenapi.apigw.ntruss.com/map-reversegeocode/v2/gc"


# ---------------------------------------------------------------------------
# 적대 리뷰 2차(보안·계약·검증) 회귀 시험
# ---------------------------------------------------------------------------


async def test_google_get_place_rejects_url_injection_characters() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("network must not be called")

    async with GooglePlacesClient("g-secret", http_client=_mock_client(handler)) as client:
        for bad_id in (
            "",
            "   ",
            "places/",
            "../other",
            "abc?key=evil",
            "abc#frag",
            r"abc\def",
            "abc%2fdef",
            "abc:searchText",
            ".",
            "abc\x00def",
        ):
            with pytest.raises(PlacesApiInvalidParameterError, match="invalid place_id"):
                await client.get_place(bad_id)


async def test_google_search_nearby_rejects_str_types_and_invalid_coords_or_bool() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("network must not be called")

    async with GooglePlacesClient("g-secret", http_client=_mock_client(handler)) as client:
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_nearby(35.0, 129.0, 500.0, included_types="cafe")
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_nearby(35.0, 129.0, 500.0, excluded_types="bar")
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_nearby(35.0, 129.0, 500.0, included_primary_types="cafe")
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_nearby(35.0, 129.0, 500.0, excluded_primary_types="bar")
        # 한국 경도/위도를 거꾸로 넣으면 즉시 차단
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_nearby(129.0105, 35.0975, 500.0)
        # NaN / Inf / bool 차단
        for bad_lat, bad_lon, bad_radius in (
            (float("nan"), 129.0, 500.0),
            (35.0, float("inf"), 500.0),
            (True, 129.0, 500.0),
            (35.0, False, 500.0),
            (35.0, 129.0, True),
            (35.0, 129.0, float("nan")),
            (35.0, 129.0, float("inf")),
        ):
            with pytest.raises(PlacesApiInvalidParameterError):
                await client.search_nearby(bad_lat, bad_lon, bad_radius)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.search_nearby(35.0, 129.0, 500.0, max_result_count=True)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.text_search("부산", page_size=True)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.reverse_geocode_page(float("nan"), 35.0)
        with pytest.raises(PlacesApiInvalidParameterError):
            await client.reverse_geocode_page(181.0, 35.0)


async def test_kakao_and_naver_coord_and_bool_validation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"meta": {"total_count": 0}, "documents": []})

    async with KakaoLocalClient("k-key", http_client=_mock_client(handler)) as kakao:
        for bad in (float("nan"), float("inf"), -181.0, True):
            with pytest.raises(PlacesApiInvalidParameterError):
                await kakao.coord_to_address(bad, 35.0)
        with pytest.raises(PlacesApiInvalidParameterError):
            await kakao.coord_to_region(129.0, 91.0)
        with pytest.raises(PlacesApiInvalidParameterError):
            await kakao.search_keyword("부산", page=True)
        with pytest.raises(PlacesApiInvalidParameterError):
            await kakao.search_category("CE7", size=True)
        # 비-WGS84 좌표계(WTM 등)는 범위 >180 허용하되 NaN/Inf/bool은 차단
        page = await kakao.coord_to_address(200000.0, 450000.0, input_coord="WTM")
        assert page.documents == ()
        with pytest.raises(PlacesApiInvalidParameterError):
            await kakao.coord_to_address(float("inf"), 450000.0, input_coord="WTM")

    async with NaverLocalSearchClient("id", "sec", http_client=_mock_client(handler)) as nsearch:
        with pytest.raises(PlacesApiInvalidParameterError):
            await nsearch.search("부산", display=True)

    async with NaverCloudGeocodeClient("id", "key", http_client=_mock_client(handler)) as ncp:
        with pytest.raises(PlacesApiInvalidParameterError):
            await ncp.geocode_page("부산", count=True)
        with pytest.raises(PlacesApiInvalidParameterError):
            await ncp.geocode_page("부산", coordinate=(float("nan"), 35.0))
        with pytest.raises(PlacesApiInvalidParameterError):
            await ncp.reverse_geocode_page(129.0, -95.0)


async def test_google_non_2xx_geocode_error_extraction() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"status": "OVER_DAILY_LIMIT", "error_message": "daily quota hit"},
        )

    async with GooglePlacesClient("g-secret", http_client=_mock_client(handler)) as client:
        with pytest.raises(PlacesApiRateLimitError) as exc_info:
            await client.reverse_geocode_page(129.0105, 35.0975)
    assert exc_info.value.code == "OVER_DAILY_LIMIT"
    assert "daily quota hit" in exc_info.value.message


def test_reverse_geocode_missing_results_on_ok_raises_and_nested_drift() -> None:
    with pytest.raises(PlacesApiParseError):
        parse_google_reverse_geocode({"status": "OK"})
    with pytest.raises(PlacesApiParseError):
        parse_naver_reverse_geocode({"status": {"code": 0, "name": "ok", "message": "done"}})

    # Google location missing lat/lng raises PlacesApiParseError
    with pytest.raises(PlacesApiParseError, match="location without lat/lng"):
        parse_google_reverse_geocode(
            {
                "status": "OK",
                "results": [
                    {
                        "formatted_address": "x",
                        "geometry": {"location": {"lat": 35.0}},
                    }
                ],
            },
            schema_drift="warn",
        )

    # NCP nested region/land schema drift emits warning (unverified schemas)
    with pytest.warns(PlacesApiSchemaDriftWarning):
        parse_naver_reverse_geocode(
            {
                "status": {"code": 0, "name": "ok", "message": "done"},
                "results": [
                    {
                        "name": "addr",
                        "code": {"id": "1"},
                        "region": {"wrong": {}},
                        "land": {"type": "2", "number1": "10", "number2": "13"},
                    }
                ],
            }
        )


def test_kakao_coord2address_per_field_region_fallback() -> None:
    from placesapi.kakao import parse_coord2address_response

    page = parse_coord2address_response(
        {
            "meta": {"total_count": 1},
            "documents": [
                {
                    "road_address": {
                        "address_name": "부산 사하구 감내2로 203",
                        "region_1depth_name": "부산",
                        "region_2depth_name": "사하구",
                        "region_3depth_name": "",
                        "road_name": "감내2로",
                        "underground_yn": "N",
                        "main_building_no": "203",
                        "sub_building_no": "",
                        "building_name": "",
                        "zone_no": "49368",
                    },
                    "address": {
                        "address_name": "부산 사하구 감천동 10-13",
                        "region_1depth_name": "부산",
                        "region_2depth_name": "사하구",
                        "region_3depth_name": "감천동",
                        "mountain_yn": "N",
                        "main_address_no": "10",
                        "sub_address_no": "13",
                        "zip_code": "",
                    },
                }
            ],
        }
    )
    res = page.documents[0].to_reverse_geocode_result(lon=129.0105, lat=35.0975)
    assert res.region_1depth == "부산"
    assert res.region_2depth == "사하구"
    assert res.region_3depth == "감천동"


def test_naver_reverse_geocode_mountain_parcel_prefix() -> None:
    page = parse_naver_reverse_geocode(
        {
            "status": {"code": 0, "name": "ok", "message": "done"},
            "results": [
                {
                    "name": "addr",
                    "code": {"id": "1"},
                    "region": {
                        "area1": {"name": "부산광역시"},
                        "area2": {"name": "사하구"},
                        "area3": {"name": "감천동"},
                        "area4": {"name": ""},
                    },
                    "land": {"type": "2", "name": "", "number1": "10", "number2": "13"},
                }
            ],
        }
    )
    assert page.results[0].formatted_address() == "부산광역시 사하구 감천동 산10-13"


def test_redact_handles_percent_encoded_secrets() -> None:
    secret = "KEY+with/special=chars"
    text = (
        f"raw={secret} "
        "quote=KEY%2Bwith%2Fspecial%3Dchars "
        "plus=KEY%2Bwith%2Fspecial%3Dchars"
    )
    cleaned = redact(text, (secret,))
    assert secret not in cleaned
    assert "%2B" not in cleaned
    assert "%2F" not in cleaned
    assert cleaned.count("<REDACTED>") == 3
