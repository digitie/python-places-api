"""python-places-api — 카카오·네이버·구글 장소 검색과 지오코딩 비동기 클라이언트.

provider별 타입 클라이언트(:class:`KakaoLocalClient`, :class:`NaverLocalSearchClient`,
:class:`NaverCloudGeocodeClient`, :class:`GooglePlacesClient`)와 얇은 공통 모델
(:class:`Place`, :class:`GeocodeResult`)을 제공한다.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ._drift import SchemaDriftMode
from .coords import WgsPoint, katec_to_wgs84, naver_mapxy_to_wgs84
from .exceptions import (
    TRANSIENT_ERRORS,
    PlacesApiAuthError,
    PlacesApiBadRequestError,
    PlacesApiConfigError,
    PlacesApiConnectionError,
    PlacesApiError,
    PlacesApiInvalidParameterError,
    PlacesApiNetworkError,
    PlacesApiParseError,
    PlacesApiRateLimitError,
    PlacesApiSchemaDriftError,
    PlacesApiSchemaDriftWarning,
    PlacesApiServerError,
    PlacesApiTimeoutError,
)
from .google import DEFAULT_FIELD_MASK, GooglePlace, GooglePlacesClient, GoogleTextSearchPage
from .kakao import (
    KakaoAddressDocument,
    KakaoAddressPage,
    KakaoJibunAddress,
    KakaoKeywordPage,
    KakaoLocalClient,
    KakaoMeta,
    KakaoPlace,
    KakaoRoadAddress,
)
from .models import GeocodeProvider, GeocodeResult, Place, Provider
from .naver import (
    MAPS_GEOCODE_BASE_URL,
    NaverCloudGeocodeClient,
    NaverGeocodeAddress,
    NaverGeocodePage,
    NaverLocalItem,
    NaverLocalPage,
    NaverLocalSearchClient,
    clean_naver_title,
)

__version__ = "0.1.0"


@runtime_checkable
class PlaceSearcher(Protocol):
    """통합 계층: 질의 하나로 :class:`Place` 목록을 돌려주는 클라이언트."""

    provider: str

    async def search_places(self, query: str, *, limit: int = ...) -> list[Place]: ...


@runtime_checkable
class Geocoder(Protocol):
    """통합 계층: 주소 하나로 :class:`GeocodeResult` 목록을 돌려주는 클라이언트."""

    provider: str

    async def geocode(self, query: str, *, limit: int = ...) -> list[GeocodeResult]: ...


__all__ = [
    "DEFAULT_FIELD_MASK",
    "MAPS_GEOCODE_BASE_URL",
    "TRANSIENT_ERRORS",
    "GeocodeProvider",
    "GeocodeResult",
    "Geocoder",
    "GooglePlace",
    "GooglePlacesClient",
    "GoogleTextSearchPage",
    "KakaoAddressDocument",
    "KakaoAddressPage",
    "KakaoJibunAddress",
    "KakaoKeywordPage",
    "KakaoLocalClient",
    "KakaoMeta",
    "KakaoPlace",
    "KakaoRoadAddress",
    "NaverCloudGeocodeClient",
    "NaverGeocodeAddress",
    "NaverGeocodePage",
    "NaverLocalItem",
    "NaverLocalPage",
    "NaverLocalSearchClient",
    "Place",
    "PlaceSearcher",
    "PlacesApiAuthError",
    "PlacesApiBadRequestError",
    "PlacesApiConfigError",
    "PlacesApiConnectionError",
    "PlacesApiError",
    "PlacesApiInvalidParameterError",
    "PlacesApiNetworkError",
    "PlacesApiParseError",
    "PlacesApiRateLimitError",
    "PlacesApiSchemaDriftError",
    "PlacesApiSchemaDriftWarning",
    "PlacesApiServerError",
    "PlacesApiTimeoutError",
    "Provider",
    "SchemaDriftMode",
    "WgsPoint",
    "__version__",
    "clean_naver_title",
    "katec_to_wgs84",
    "naver_mapxy_to_wgs84",
]
