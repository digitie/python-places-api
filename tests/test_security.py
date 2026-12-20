"""키가 예외 사슬·traceback 지역 변수·pickle로 새지 않는다(적대 리뷰 2026-12-02)."""

from __future__ import annotations

import pickle
import traceback
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

import placesapi
from placesapi import (
    GooglePlacesClient,
    KakaoLocalClient,
    NaverCloudGeocodeClient,
    NaverLocalSearchClient,
    PlacesApiConnectionError,
    PlacesApiError,
    PlacesApiSchemaDriftError,
    PlacesApiTimeoutError,
)

KEY = "SUPER-secret-key-0123456789"
SECRET2 = "SECOND-secret-9876543210"


_PACKAGE_DIR = str(Path(placesapi.__file__).parent)


def _frame_reprs(exc: BaseException) -> list[str]:
    """라이브러리 frame의 지역 변수 repr(오류 수집기가 traceback에서 보는 것)."""
    out: list[str] = []
    library_frames = 0
    for frame, _lineno in traceback.walk_tb(exc.__traceback__):
        if not frame.f_code.co_filename.startswith(_PACKAGE_DIR):
            continue  # 시험 자신의 frame은 뺀다.
        library_frames += 1
        for name, value in frame.f_locals.items():
            out.append(f"{name}={value!r}")
    assert library_frames >= 2  # request_json·_once까지 실제로 봤다
    return out


def _clients(
    http: httpx.AsyncClient,
    *,
    key: str = KEY,
    secret2: str = SECRET2,
) -> list[tuple[tuple[str, ...], Callable[[], Awaitable[Any]]]]:
    """(그 클라이언트의 비밀들, 호출) 목록."""
    kakao = KakaoLocalClient(key, http_client=http)
    naver = NaverLocalSearchClient(key, secret2, http_client=http)
    ncp = NaverCloudGeocodeClient(key, secret2, http_client=http)
    google = GooglePlacesClient(key, http_client=http)
    return [
        ((key,), lambda: kakao.search_keyword("x")),
        ((key,), lambda: kakao.search_category("CE7", x=129.01, y=35.09)),
        ((key,), lambda: kakao.coord_to_address(129.01, 35.09)),
        ((key,), lambda: kakao.coord_to_region(129.01, 35.09)),
        ((key, secret2), lambda: naver.search("x")),
        ((key, secret2), lambda: ncp.geocode_page("x")),
        ((key, secret2), lambda: ncp.reverse_geocode_page(129.01, 35.09)),
        ((key,), lambda: google.text_search("x")),
        ((key,), lambda: google.search_nearby(35.09, 129.01, 500.0)),
        ((key,), lambda: google.get_place("ChIJtest1")),
        ((key,), lambda: google.reverse_geocode_page(129.01, 35.09)),
    ]


def _assert_no_key(exc: BaseException, secrets: tuple[str, ...]) -> None:
    import urllib.parse

    assert exc.__context__ is None
    assert exc.__cause__ is None
    for text in (repr(exc), str(exc), repr(exc.__context__), *_frame_reprs(exc)):
        for secret in secrets:
            assert secret not in text, text
            encoded = urllib.parse.quote(secret, safe="")
            if encoded != secret:
                assert encoded not in text, text


@pytest.mark.parametrize(
    ("transport_error", "expected"),
    [(httpx.ConnectError("refused"), PlacesApiConnectionError),
     (httpx.ReadTimeout("slow"), PlacesApiTimeoutError)],
)
async def test_network_errors_do_not_chain_the_httpx_request(
    transport_error: Exception, expected: type[PlacesApiError]
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        raise transport_error

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        for secrets, call in _clients(http):
            with pytest.raises(expected) as info:
                await call()
            _assert_no_key(info.value, secrets)
    # 키는 실제로 헤더로 나갔다(인증 객체가 붙였다).
    assert any(KEY in value for r in seen for value in r.headers.values())


async def test_status_errors_hide_keys_in_chain_and_frames() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": f"bad key {KEY}", "errorMessage": SECRET2})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        for secrets, call in _clients(http):
            with pytest.raises(PlacesApiError) as info:
                await call()
            _assert_no_key(info.value, secrets)


async def test_http_200_body_errors_hide_keys_in_chain_and_frames() -> None:
    special_key = "SUPER+secret/key=0123456789"
    special_sec2 = "SECOND+secret/9876543210="

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/maps/api/geocode/json":
            return httpx.Response(
                200,
                json={
                    "status": "REQUEST_DENIED",
                    "error_message": f"denied for {special_key} url={request.url}",
                },
            )
        if path == "/map-geocode/v2/geocode":
            return httpx.Response(
                200,
                json={
                    "status": "INVALID_REQUEST",
                    "errorMessage": f"echo {special_key} {special_sec2}",
                },
            )
        return httpx.Response(
            200,
            json={
                "status": {
                    "code": 100,
                    "name": "invalid",
                    "message": f"echo {special_key} {special_sec2}",
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        ncp = NaverCloudGeocodeClient(special_key, special_sec2, http_client=http)
        google = GooglePlacesClient(special_key, http_client=http)
        calls: list[tuple[tuple[str, ...], Callable[[], Awaitable[Any]]]] = [
            ((special_key, special_sec2), lambda: ncp.geocode_page("x")),
            ((special_key, special_sec2), lambda: ncp.reverse_geocode_page(129.01, 35.09)),
            ((special_key,), lambda: google.reverse_geocode_page(129.01, 35.09)),
        ]
        for secrets, call in calls:
            with pytest.raises(PlacesApiError) as info:
                await call()
            _assert_no_key(info.value, secrets)
            assert info.value.url is not None


@pytest.mark.parametrize("cls", [getattr(placesapi, n) for n in placesapi.__all__
                                 if isinstance(getattr(placesapi, n), type)
                                 and issubclass(getattr(placesapi, n), PlacesApiError)])
def test_every_error_pickles(cls: type[PlacesApiError]) -> None:
    error = cls("boom", provider="kakao", code="X", http_status=429, retry_after=3.0)
    clone = pickle.loads(pickle.dumps(error))
    assert type(clone) is cls and str(clone) == "boom"
    assert (clone.provider, clone.code, clone.http_status, clone.retry_after) == (
        "kakao", "X", 429, 3.0,
    )


def test_schema_drift_error_pickles_with_details() -> None:
    error = PlacesApiSchemaDriftError(
        "drift", endpoint="kakao:x documents", missing_fields={"x": ("x",)},
        unknown_keys=("lon",), unverified_fields=("x",), provider="kakao",
    )
    clone = pickle.loads(pickle.dumps(error))
    assert (clone.endpoint, clone.missing_fields, clone.unknown_keys, clone.unverified_fields) == (
        "kakao:x documents", {"x": ("x",)}, ("lon",), ("x",),
    )
    assert clone.code == "SCHEMA_DRIFT"
