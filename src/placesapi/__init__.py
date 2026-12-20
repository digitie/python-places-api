"""python-places-api — 카카오·네이버·구글 장소 검색과 지오코딩 비동기 클라이언트.

provider별 타입 클라이언트(:class:`KakaoLocalClient`, :class:`NaverLocalSearchClient`,
:class:`NaverCloudGeocodeClient`, :class:`GooglePlacesClient`)와 얇은 공통 모델
(:class:`Place`, :class:`GeocodeResult`, :class:`ReverseGeocodeResult`)을 제공한다.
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
from .google import (
    DEFAULT_FIELD_MASK,
    DEFAULT_GEOCODE_BASE_URL,
    DEFAULT_PLACE_DETAIL_FIELD_MASK,
    GoogleGeocodePage,
    GoogleGeocodeResult,
    GoogleNearbySearchPage,
    GooglePlace,
    GooglePlacesClient,
    GoogleTextSearchPage,
)
from .google import (
    DEFAULT_GEOCODE_BASE_URL as GOOGLE_GEOCODE_BASE_URL,
)
from .kakao import (
    KakaoAddressDocument,
    KakaoAddressPage,
    KakaoCoord2AddressDocument,
    KakaoCoord2AddressPage,
    KakaoCoord2RegionPage,
    KakaoCoordJibunAddress,
    KakaoCoordMeta,
    KakaoCoordRoadAddress,
    KakaoJibunAddress,
    KakaoKeywordPage,
    KakaoLocalClient,
    KakaoMeta,
    KakaoPlace,
    KakaoRegionDocument,
    KakaoRoadAddress,
)
from .models import (
    GeocodeProvider,
    GeocodeResult,
    Place,
    Provider,
    ReverseGeocodeProvider,
    ReverseGeocodeResult,
)
from .naver import (
    MAPS_GEOCODE_BASE_URL,
    NaverCloudGeocodeClient,
    NaverGeocodeAddress,
    NaverGeocodePage,
    NaverLocalItem,
    NaverLocalPage,
    NaverLocalSearchClient,
    NaverReverseGeocodeItem,
    NaverReverseGeocodePage,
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


@runtime_checkable
class ReverseGeocoder(Protocol):
    """통합 계층: 좌표(경도, 위도)로 :class:`ReverseGeocodeResult` 목록을 돌려주는 클라이언트."""

    provider: str

    async def reverse_geocode(self, lon: float, lat: float) -> list[ReverseGeocodeResult]: ...


__all__ = [
    "DEFAULT_FIELD_MASK",
    "DEFAULT_GEOCODE_BASE_URL",
    "DEFAULT_PLACE_DETAIL_FIELD_MASK",
    "GOOGLE_GEOCODE_BASE_URL",
    "MAPS_GEOCODE_BASE_URL",
    "TRANSIENT_ERRORS",
    "GeocodeProvider",
    "GeocodeResult",
    "Geocoder",
    "GoogleGeocodePage",
    "GoogleGeocodeResult",
    "GoogleNearbySearchPage",
    "GooglePlace",
    "GooglePlacesClient",
    "GoogleTextSearchPage",
    "KakaoAddressDocument",
    "KakaoAddressPage",
    "KakaoCoord2AddressDocument",
    "KakaoCoord2AddressPage",
    "KakaoCoord2RegionPage",
    "KakaoCoordJibunAddress",
    "KakaoCoordMeta",
    "KakaoCoordRoadAddress",
    "KakaoJibunAddress",
    "KakaoKeywordPage",
    "KakaoLocalClient",
    "KakaoMeta",
    "KakaoPlace",
    "KakaoRegionDocument",
    "KakaoRoadAddress",
    "NaverCloudGeocodeClient",
    "NaverGeocodeAddress",
    "NaverGeocodePage",
    "NaverLocalItem",
    "NaverLocalPage",
    "NaverLocalSearchClient",
    "NaverReverseGeocodeItem",
    "NaverReverseGeocodePage",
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
    "ReverseGeocodeProvider",
    "ReverseGeocodeResult",
    "ReverseGeocoder",
    "SchemaDriftMode",
    "WgsPoint",
    "__version__",
    "clean_naver_title",
    "katec_to_wgs84",
    "naver_mapxy_to_wgs84",
]
