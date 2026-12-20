"""Google Places API (New) 및 Maps Geocoding API 클라이언트.

- Places (New) 엔드포인트:
  - ``POST https://places.googleapis.com/v1/places:searchText`` (Text Search)
  - ``POST https://places.googleapis.com/v1/places:searchNearby`` (Nearby Search)
  - ``GET https://places.googleapis.com/v1/places/{place_id}`` (Place Details)
- Places 인증: ``X-Goog-Api-Key`` 헤더. **field mask**(``X-Goog-FieldMask``)가 필수이며, 요청한
  필드가 과금 SKU를 정한다(예: ``places.id``만 = Essentials IDs Only, ``displayName``/
  ``formattedAddress``/``location`` = Pro, 전화·웹사이트 = Enterprise). 그래서 기본 mask는 작게
  두고 소비자가 고른다.
- 역지오코딩 엔드포인트: ``GET https://maps.googleapis.com/maps/api/geocode/json``.
  레거시 Maps Geocoding v3는 헤더 단독 인증을 받지 않으므로 ``httpx.Auth``
  (:class:`_SecretQueryAuth`)가 요청 직전에 ``key`` 쿼리를 붙이고, 오류 메시지·``url``에서
  원문 및 percent-encoded 키를 마스킹한다.
- 페이지: ``pageSize`` 1~20, 다음 쪽은 ``nextPageToken``(mask에 ``nextPageToken``을 넣어야 온다).
- 결과가 0건이면 원천이 ``places`` 키 자체를 빼고 ``{}``를 준다 — 빈 목록으로 읽는다.
- 원천은 **값이 없는 필드를 응답에서 뺀다**(전화번호 없는 장소는 ``nationalPhoneNumber`` 키가 없음).
  그래서 형식 변경 검사는 요청 mask에 든 필드 중 장소마다 늘 있는 ``id``·``displayName``·
  ``formattedAddress``·``location``만 본다.
- 이용 약관: Places 결과를 구글 지도가 아닌 지도 위에 표시하는 데는 제한이 있다. 소비자 책임이다.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from . import _fields as f
from ._drift import RowSchema, SchemaDriftMode, check_schema_drift, validate_schema_drift_mode
from ._http import (
    HttpTransport,
    _SecretQueryAuth,
    raise_body_error,
    redact,
    require_key,
    validate_finite_float,
    validate_int_range,
    validate_wgs84,
)
from .exceptions import (
    PlacesApiAuthError,
    PlacesApiBadRequestError,
    PlacesApiError,
    PlacesApiInvalidParameterError,
    PlacesApiParseError,
    PlacesApiRateLimitError,
    PlacesApiServerError,
)
from .models import Place, ReverseGeocodeResult

PROVIDER = "google"
DEFAULT_BASE_URL = "https://places.googleapis.com"
DEFAULT_GEOCODE_BASE_URL = "https://maps.googleapis.com"
TEXT_SEARCH_PATH = "/v1/places:searchText"
NEARBY_SEARCH_PATH = "/v1/places:searchNearby"
PLACE_DETAIL_PATH_PREFIX = "/v1/places/"
REVERSE_GEOCODE_PATH = "/maps/api/geocode/json"

GoogleRankPreference = Literal["POPULARITY", "DISTANCE"]

_PLACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")

#: 기본 field mask — Text/Nearby Search Pro SKU 범위(전화·웹사이트 등 Enterprise 필드 제외).
DEFAULT_FIELD_MASK: tuple[str, ...] = (
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.location",
    "places.primaryTypeDisplayName",
)

#: Place Details(``GET /v1/places/{place_id}``)용 기본 field mask(``places.`` 접두사 없음).
DEFAULT_PLACE_DETAIL_FIELD_MASK: tuple[str, ...] = (
    "id",
    "displayName",
    "formattedAddress",
    "location",
    "primaryTypeDisplayName",
)

_PLACE = RowSchema(
    {
        "id": ("id",),
        "displayName": ("displayName",),
        "formattedAddress": ("formattedAddress",),
        "shortFormattedAddress": ("shortFormattedAddress",),
        "location": ("location",),
        "primaryType": ("primaryType",),
        "primaryTypeDisplayName": ("primaryTypeDisplayName",),
        "types": ("types",),
        "nationalPhoneNumber": ("nationalPhoneNumber",),
        "internationalPhoneNumber": ("internationalPhoneNumber",),
        "websiteUri": ("websiteUri",),
        "googleMapsUri": ("googleMapsUri",),
    },
    # 원천이 값 없는 필드를 통째로 빼므로(문서화된 동작) 장소마다 늘 있는 4개 외에는
    # 검사하지 않는다.
    optional=frozenset(
        {
            "shortFormattedAddress",
            "primaryType",
            "primaryTypeDisplayName",
            "types",
            "nationalPhoneNumber",
            "internationalPhoneNumber",
            "websiteUri",
            "googleMapsUri",
        }
    ),
)


def normalize_field_mask(field_mask: str | Sequence[str]) -> tuple[str, ...]:
    """``"a,b"`` 또는 ``["a", "b"]``를 정리한 경로 튜플로. 비었거나 공백이 섞이면 오류."""
    parts = field_mask.split(",") if isinstance(field_mask, str) else list(field_mask)
    paths = tuple(part.strip() for part in parts if part.strip())
    if not paths:
        raise PlacesApiInvalidParameterError("field_mask must not be empty", provider=PROVIDER)
    for path in paths:
        if any(ch.isspace() for ch in path):
            raise PlacesApiInvalidParameterError(
                f"field_mask path has whitespace: {path!r}", provider=PROVIDER
            )
    return paths


def requested_place_fields(
    paths: Sequence[str], *, prefix: str = "places."
) -> frozenset[str] | None:
    """mask에서 요청한 장소 최상위 필드. ``*``/``places``/``places.*``면 None(전부)."""
    fields: set[str] = set()
    bare_prefix = prefix.rstrip(".")
    for path in paths:
        if path == "*" or (bare_prefix and path in (bare_prefix, f"{bare_prefix}.*")):
            return None
        if prefix:
            if path.startswith(prefix):
                fields.add(path[len(prefix) :].split(".")[0])
        else:
            fields.add(path.split(".")[0])
    return frozenset(fields)


def _requested_location_subfields(
    paths: Sequence[str], *, prefix: str = "places."
) -> tuple[bool, bool]:
    """mask가 ``location``의 ``latitude``/``longitude`` 중 무엇을 요구하는지 돌려준다."""
    bare_prefix = prefix.rstrip(".")
    loc_exact = f"{prefix}location"
    loc_wild = f"{prefix}location.*"
    need_lat = False
    need_lon = False
    for path in paths:
        if (
            path in ("*", loc_exact, loc_wild)
            or (bare_prefix and path in (bare_prefix, f"{bare_prefix}.*"))
        ):
            return True, True
        if path == f"{loc_exact}.latitude":
            need_lat = True
        elif path == f"{loc_exact}.longitude":
            need_lon = True
    return need_lat, need_lon


_GEOCODE_RESULT = RowSchema(
    {
        "formatted_address": ("formatted_address",),
        "place_id": ("place_id",),
        "geometry": ("geometry",),
        "address_components": ("address_components",),
        "types": ("types",),
    },
    optional=frozenset({"place_id", "address_components", "types"}),
)
_GEOCODE_GEOMETRY = RowSchema(
    {
        "location": ("location",),
    }
)
_GEOCODE_LOCATION = RowSchema(
    {
        "lat": ("lat",),
        "lng": ("lng",),
    }
)


class GooglePlace(BaseModel):
    """Text Search 장소 한 건. 요청 mask에 없거나 원천이 뺀 필드는 None."""

    model_config = ConfigDict(frozen=True)

    id: str | None
    display_name: str | None
    display_name_language: str | None
    formatted_address: str | None
    short_formatted_address: str | None
    latitude: float | None
    longitude: float | None
    primary_type: str | None
    primary_type_display_name: str | None
    types: tuple[str, ...] | None
    national_phone_number: str | None
    international_phone_number: str | None
    website_uri: str | None
    google_maps_uri: str | None
    raw: dict[str, Any] = Field(repr=False)

    def to_place(self) -> Place:
        return Place(
            provider="google",
            id=self.id,
            name=self.display_name,
            formatted_address=self.formatted_address,
            lon=self.longitude,
            lat=self.latitude,
            category=self.primary_type_display_name,
            phone=self.national_phone_number,
            url=self.website_uri,
            raw=self.raw,
        )


class GoogleTextSearchPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    places: tuple[GooglePlace, ...]
    next_page_token: str | None


class GoogleNearbySearchPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    places: tuple[GooglePlace, ...]


def _extract_google_regions(
    components: Sequence[Mapping[str, Any]],
) -> tuple[str | None, str | None, str | None]:
    by_type: dict[str, str] = {}
    for comp in components:
        long_name = comp.get("long_name")
        types = comp.get("types")
        if not isinstance(long_name, str) or not long_name.strip() or not isinstance(types, list):
            continue
        for t in types:
            if isinstance(t, str) and t not in by_type:
                by_type[t] = long_name.strip()
    r1 = by_type.get("administrative_area_level_1")
    r2: str | None = None
    r3: str | None = None
    if "locality" in by_type:
        r2 = by_type["locality"]
        r3 = by_type.get("sublocality_level_1") or by_type.get("sublocality_level_2")
    elif "sublocality_level_1" in by_type:
        r2 = by_type["sublocality_level_1"]
        r3 = by_type.get("sublocality_level_2") or by_type.get("sublocality_level_3")
    elif "administrative_area_level_2" in by_type:
        r2 = by_type["administrative_area_level_2"]
        r3 = by_type.get("sublocality_level_1") or by_type.get("sublocality_level_2")
    return r1, r2, r3


class GoogleGeocodeResult(BaseModel):
    """Google Geocoding API(역지오코딩) 결과 한 건."""

    model_config = ConfigDict(frozen=True)

    place_id: str | None
    formatted_address: str | None
    latitude: float | None
    longitude: float | None
    types: tuple[str, ...] | None
    address_components: tuple[dict[str, Any], ...]
    raw: dict[str, Any] = Field(repr=False)

    def to_reverse_geocode_result(self) -> ReverseGeocodeResult:
        r1, r2, r3 = _extract_google_regions(self.address_components)
        return ReverseGeocodeResult(
            provider="google",
            address=self.formatted_address,
            formatted_address=self.formatted_address,
            region_1depth=r1,
            region_2depth=r2,
            region_3depth=r3,
            lon=self.longitude,
            lat=self.latitude,
            raw=self.raw,
        )


class GoogleGeocodePage(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: str
    results: tuple[GoogleGeocodeResult, ...]
    error_message: str | None = None


def _google_error(body: Any) -> tuple[str | None, str | None, bool]:
    if not isinstance(body, dict):
        return None, None, False
    if isinstance(body.get("error"), dict):
        error = body["error"]
        status = error.get("status")
        message = error.get("message")
        reasons = [
            str(detail.get("reason"))
            for detail in error.get("details") or []
            if isinstance(detail, dict) and detail.get("reason")
        ]
        text = str(message) if message is not None else ""
        if reasons:
            text = f"{text} (reason: {', '.join(reasons)})".strip()
        status_text = str(status) if status is not None else None
        return status_text, text or None, status_text == "RESOURCE_EXHAUSTED"
    if "status" in body:
        status = body.get("status")
        message = body.get("error_message")
        status_text = str(status) if status is not None else None
        quota = status_text in {"OVER_QUERY_LIMIT", "OVER_DAILY_LIMIT"}
        return status_text, (str(message) if message is not None else None), quota
    return None, None, False


def _normalize_type_list(name: str, values: Sequence[str] | None) -> list[str] | None:
    if values is None:
        return None
    if isinstance(values, (str, bytes)):
        raise PlacesApiInvalidParameterError(
            f"{name} must be a sequence of strings, not {type(values).__name__}",
            provider=PROVIDER,
        )
    return list(values)


class GooglePlacesClient:
    """Google Places API (New) 및 Maps Geocoding 클라이언트."""

    provider = PROVIDER

    def __init__(
        self,
        api_key: str,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int = 0,
        retry_backoff: float = 0.5,
        schema_drift: SchemaDriftMode = "raise",
        base_url: str = DEFAULT_BASE_URL,
        geocode_base_url: str = DEFAULT_GEOCODE_BASE_URL,
    ) -> None:
        key = require_key(api_key, name="api_key", provider=PROVIDER)
        self.schema_drift = validate_schema_drift_mode(schema_drift)
        self._base_url = base_url.rstrip("/")
        self._geocode_base_url = geocode_base_url.rstrip("/")
        self._geocode_auth = _SecretQueryAuth("key", key)
        self._http = HttpTransport(
            provider=PROVIDER,
            secrets=(key,),
            auth_headers={"X-Goog-Api-Key": key},
            extract_error=_google_error,
            http_client=http_client,
            timeout=timeout,
            max_retries=max_retries,
            retry_backoff=retry_backoff,
        )

    def __repr__(self) -> str:
        return f"GooglePlacesClient(base_url={self._base_url!r})"

    async def __aenter__(self) -> GooglePlacesClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def text_search(
        self,
        text_query: str,
        *,
        field_mask: str | Sequence[str] = DEFAULT_FIELD_MASK,
        language_code: str | None = None,
        region_code: str | None = None,
        page_size: int | None = None,
        page_token: str | None = None,
        included_type: str | None = None,
        location_bias: Mapping[str, Any] | None = None,
        location_restriction: Mapping[str, Any] | None = None,
        extra_body: Mapping[str, Any] | None = None,
    ) -> GoogleTextSearchPage:
        """``places:searchText``. ``page_size`` 1~20. ``extra_body``는 그 밖의 요청 필드
        (``rankPreference``, ``openNow``, ``minRating`` 등)를 원천 이름 그대로 싣는다."""
        if not text_query or not text_query.strip():
            raise PlacesApiInvalidParameterError("text_query is required", provider=PROVIDER)
        validate_int_range(PROVIDER, "page_size", page_size, 1, 20)
        paths = normalize_field_mask(field_mask)
        body: dict[str, Any] = dict(extra_body or {})
        body["textQuery"] = text_query
        for key, value in (
            ("languageCode", language_code),
            ("regionCode", region_code),
            ("pageSize", page_size),
            ("pageToken", page_token),
            ("includedType", included_type),
            ("locationBias", dict(location_bias) if location_bias else None),
            ("locationRestriction", dict(location_restriction) if location_restriction else None),
        ):
            if value is not None:
                body[key] = value
        payload = await self._http.request_json(
            "POST",
            self._base_url + TEXT_SEARCH_PATH,
            headers={
                "X-Goog-FieldMask": ",".join(paths),
                "Content-Type": "application/json",
            },
            json_body=body,
        )
        return parse_text_search_response(
            payload, field_mask=paths, schema_drift=self.schema_drift
        )

    async def search_nearby(
        self,
        latitude: float,
        longitude: float,
        radius: float,
        *,
        field_mask: str | Sequence[str] = DEFAULT_FIELD_MASK,
        included_types: Sequence[str] | None = None,
        excluded_types: Sequence[str] | None = None,
        included_primary_types: Sequence[str] | None = None,
        excluded_primary_types: Sequence[str] | None = None,
        max_result_count: int | None = None,
        language_code: str | None = None,
        region_code: str | None = None,
        rank_preference: GoogleRankPreference | None = None,
        extra_body: Mapping[str, Any] | None = None,
    ) -> GoogleNearbySearchPage:
        """``places:searchNearby``. 위치 인자 순서는 ``(latitude, longitude, radius)``이며,
        ``radius``는 (0, 50000]m, ``max_result_count``는 1~20이다."""
        validate_wgs84(
            PROVIDER, longitude, latitude, lon_name="longitude", lat_name="latitude"
        )
        validate_finite_float(
            PROVIDER, "radius", radius, low=0.0, high=50000.0, exclusive_low=True
        )
        validate_int_range(PROVIDER, "max_result_count", max_result_count, 1, 20)
        paths = normalize_field_mask(field_mask)
        body: dict[str, Any] = dict(extra_body or {})
        body["locationRestriction"] = {
            "circle": {
                "center": {"latitude": latitude, "longitude": longitude},
                "radius": radius,
            }
        }
        for key, value in (
            ("includedTypes", _normalize_type_list("included_types", included_types)),
            ("excludedTypes", _normalize_type_list("excluded_types", excluded_types)),
            (
                "includedPrimaryTypes",
                _normalize_type_list("included_primary_types", included_primary_types),
            ),
            (
                "excludedPrimaryTypes",
                _normalize_type_list("excluded_primary_types", excluded_primary_types),
            ),
            ("maxResultCount", max_result_count),
            ("languageCode", language_code),
            ("regionCode", region_code),
            ("rankPreference", rank_preference),
        ):
            if value is not None:
                body[key] = value
        payload = await self._http.request_json(
            "POST",
            self._base_url + NEARBY_SEARCH_PATH,
            headers={
                "X-Goog-FieldMask": ",".join(paths),
                "Content-Type": "application/json",
            },
            json_body=body,
        )
        return parse_nearby_search_response(
            payload, field_mask=paths, schema_drift=self.schema_drift
        )

    async def get_place(
        self,
        place_id: str,
        *,
        field_mask: str | Sequence[str] = DEFAULT_PLACE_DETAIL_FIELD_MASK,
        language_code: str | None = None,
        region_code: str | None = None,
    ) -> GooglePlace:
        """``GET /v1/places/{place_id}`` (Place Details).

        ``place_id``에 ``places/`` 접두사가 있으면 자동으로 떼고 검증한다.
        """
        cleaned = place_id.strip() if isinstance(place_id, str) else ""
        if cleaned.startswith("places/"):
            cleaned = cleaned[len("places/") :]
        if not _PLACE_ID_RE.fullmatch(cleaned):
            raise PlacesApiInvalidParameterError(
                f"invalid place_id: {place_id!r}", provider=PROVIDER
            )
        paths = normalize_field_mask(field_mask)
        payload = await self._http.request_json(
            "GET",
            self._base_url + PLACE_DETAIL_PATH_PREFIX + cleaned,
            headers={"X-Goog-FieldMask": ",".join(paths)},
            params={"languageCode": language_code, "regionCode": region_code},
        )
        return parse_place_detail_response(
            payload, field_mask=paths, schema_drift=self.schema_drift
        )

    async def reverse_geocode_page(
        self,
        lon: float,
        lat: float,
        *,
        language: str | None = None,
        result_type: str | None = None,
        location_type: str | None = None,
    ) -> GoogleGeocodePage:
        """Google Maps Geocoding API 역지오코딩(``/maps/api/geocode/json``).

        레거시 엔드포인트 요구사항에 따라 :class:`_SecretQueryAuth`가 요청 직전에 ``key``
        쿼리를 붙이고, 오류 메시지·``url``에서는 키를 마스킹한다.
        """
        validate_wgs84(PROVIDER, lon, lat)
        params: dict[str, Any] = {
            "latlng": f"{lat},{lon}",
            "language": language,
            "result_type": result_type,
            "location_type": location_type,
        }
        payload = await self._http.request_json(
            "GET",
            self._geocode_base_url + REVERSE_GEOCODE_PATH,
            params=params,
            check_body=_check_geocode_status,
            auth=self._geocode_auth,
        )
        return parse_reverse_geocode_response(payload, schema_drift=self.schema_drift)

    async def search_places(
        self, query: str, *, limit: int = 20, language_code: str | None = "ko"
    ) -> list[Place]:
        """통합 계층: 기본 mask로 Text Search 첫 페이지를 :class:`~placesapi.Place`로."""
        page = await self.text_search(query, page_size=limit, language_code=language_code)
        return [place.to_place() for place in page.places]

    async def reverse_geocode(
        self, lon: float, lat: float, *, language: str | None = "ko"
    ) -> list[ReverseGeocodeResult]:
        """통합 계층: 역지오코딩 결과를 :class:`~placesapi.ReverseGeocodeResult`로."""
        page = await self.reverse_geocode_page(lon, lat, language=language)
        return [item.to_reverse_geocode_result() for item in page.results]


def _localized_text(value: dict[str, Any] | None, where: str) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    kw = {"provider": PROVIDER, "where": where}
    return f.text(value, ("text",), **kw), f.text(value, ("languageCode",), **kw)


def _parse_place_row(
    row: dict[str, Any],
    *,
    where: str,
    need_lat: bool,
    need_lon: bool,
) -> GooglePlace:
    kw = {"provider": PROVIDER, "where": where}
    s = _PLACE
    name, language = _localized_text(f.mapping(row, s["displayName"], **kw), where)
    type_name, _ = _localized_text(f.mapping(row, s["primaryTypeDisplayName"], **kw), where)
    location = f.mapping(row, s["location"], **kw)
    lat = lon = None
    if location is not None:
        lat = f.number(location, ("latitude",), **kw)
        lon = f.number(location, ("longitude",), **kw)
        if (need_lat and lat is None) or (need_lon and lon is None):
            raise PlacesApiParseError(
                f"{where}: location without latitude/longitude", provider=PROVIDER
            )
    return GooglePlace(
        id=f.text(row, s["id"], **kw),
        display_name=name,
        display_name_language=language,
        formatted_address=f.text(row, s["formattedAddress"], **kw),
        short_formatted_address=f.text(row, s["shortFormattedAddress"], **kw),
        latitude=lat,
        longitude=lon,
        primary_type=f.text(row, s["primaryType"], **kw),
        primary_type_display_name=type_name,
        types=f.string_list(row, s["types"], **kw),
        national_phone_number=f.text(row, s["nationalPhoneNumber"], **kw),
        international_phone_number=f.text(row, s["internationalPhoneNumber"], **kw),
        website_uri=f.text(row, s["websiteUri"], **kw),
        google_maps_uri=f.text(row, s["googleMapsUri"], **kw),
        raw=row,
    )


def _parse_places_collection(
    body: dict[str, Any],
    *,
    where: str,
    field_mask: Sequence[str],
    schema_drift: SchemaDriftMode,
) -> tuple[GooglePlace, ...]:
    rows = f.require_rows(body, "places", provider=PROVIDER, where=where, allow_absent=True)
    paths = normalize_field_mask(field_mask)
    requested = requested_place_fields(paths, prefix="places.")
    skip = frozenset() if requested is None else frozenset(set(_PLACE.fields) - requested)
    check_schema_drift(
        rows, _PLACE, endpoint=f"{where} places", provider=PROVIDER, mode=schema_drift, skip=skip
    )
    need_lat, need_lon = _requested_location_subfields(paths, prefix="places.")
    return tuple(
        _parse_place_row(row, where=f"{where} places", need_lat=need_lat, need_lon=need_lon)
        for row in rows
    )


def parse_text_search_response(
    body: dict[str, Any],
    *,
    field_mask: Sequence[str] = DEFAULT_FIELD_MASK,
    schema_drift: SchemaDriftMode = "raise",
) -> GoogleTextSearchPage:
    where = "google:v1/places:searchText"
    places = _parse_places_collection(
        body, where=where, field_mask=field_mask, schema_drift=schema_drift
    )
    token = f.text(body, ("nextPageToken",), provider=PROVIDER, where=where)
    return GoogleTextSearchPage(places=places, next_page_token=token)


def parse_nearby_search_response(
    body: dict[str, Any],
    *,
    field_mask: Sequence[str] = DEFAULT_FIELD_MASK,
    schema_drift: SchemaDriftMode = "raise",
) -> GoogleNearbySearchPage:
    where = "google:v1/places:searchNearby"
    places = _parse_places_collection(
        body, where=where, field_mask=field_mask, schema_drift=schema_drift
    )
    return GoogleNearbySearchPage(places=places)


def parse_place_detail_response(
    body: dict[str, Any],
    *,
    field_mask: Sequence[str] = DEFAULT_PLACE_DETAIL_FIELD_MASK,
    schema_drift: SchemaDriftMode = "raise",
) -> GooglePlace:
    where = "google:v1/places/{place_id}"
    paths = normalize_field_mask(field_mask)
    requested = requested_place_fields(paths, prefix="")
    skip = frozenset() if requested is None else frozenset(set(_PLACE.fields) - requested)
    check_schema_drift(
        [body], _PLACE, endpoint=where, provider=PROVIDER, mode=schema_drift, skip=skip
    )
    need_lat, need_lon = _requested_location_subfields(paths, prefix="")
    return _parse_place_row(body, where=where, need_lat=need_lat, need_lon=need_lon)


def _check_geocode_status(body: dict[str, Any]) -> PlacesApiError | None:
    where = "google:maps/api/geocode/json"
    env_kw = {"provider": PROVIDER, "where": where}
    status = f.text(body, ("status",), **env_kw)
    if status is None:
        return PlacesApiParseError(f"{where}: response has no status", provider=PROVIDER)
    if status in ("OK", "ZERO_RESULTS"):
        return None
    error_message = f.text(body, ("error_message",), **env_kw)
    error_type: type[PlacesApiError]
    if status == "REQUEST_DENIED":
        error_type = PlacesApiAuthError
    elif status in ("OVER_QUERY_LIMIT", "OVER_DAILY_LIMIT"):
        error_type = PlacesApiRateLimitError
    elif status == "UNKNOWN_ERROR":
        error_type = PlacesApiServerError
    else:
        error_type = PlacesApiBadRequestError
    return raise_body_error(
        error_type,
        f"{PROVIDER} geocode status {status}: {error_message or '-'}",
        provider=PROVIDER,
        code=status,
        http_status=200,
    )


def parse_reverse_geocode_response(
    body: dict[str, Any],
    *,
    schema_drift: SchemaDriftMode = "raise",
    secrets: tuple[str, ...] = (),
) -> GoogleGeocodePage:
    where = "google:maps/api/geocode/json"
    body_error = _check_geocode_status(body)
    if body_error is not None:
        if secrets:
            body_error.message = redact(body_error.message, secrets)
            body_error.args = (body_error.message,)
            if body_error.code is not None:
                body_error.code = redact(body_error.code, secrets)
        del body, secrets
        raise body_error
    env_kw = {"provider": PROVIDER, "where": where}
    status = f.text(body, ("status",), **env_kw) or "OK"
    error_message = f.text(body, ("error_message",), **env_kw)
    rows = f.require_rows(
        body, "results", provider=PROVIDER, where=where, allow_absent=(status == "ZERO_RESULTS")
    )
    check_schema_drift(
        rows,
        _GEOCODE_RESULT,
        endpoint=f"{where} results",
        provider=PROVIDER,
        mode=schema_drift,
    )
    kw = {"provider": PROVIDER, "where": f"{where} results"}
    s = _GEOCODE_RESULT
    geom_rows: list[dict[str, Any]] = []
    loc_rows: list[dict[str, Any]] = []
    parsed_geo: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    for row in rows:
        geom = f.mapping(row, s["geometry"], **kw)
        loc: dict[str, Any] | None = None
        if geom is not None:
            geom_rows.append(geom)
            loc = f.mapping(geom, ("location",), **kw)
            if loc is not None:
                loc_rows.append(loc)
        parsed_geo.append((row, loc))
    check_schema_drift(
        geom_rows,
        _GEOCODE_GEOMETRY,
        endpoint=f"{where} results.geometry",
        provider=PROVIDER,
        mode=schema_drift,
    )
    check_schema_drift(
        loc_rows,
        _GEOCODE_LOCATION,
        endpoint=f"{where} results.geometry.location",
        provider=PROVIDER,
        mode=schema_drift,
    )
    results: list[GoogleGeocodeResult] = []
    for row, loc in parsed_geo:
        lat = lon = None
        if loc is not None:
            lat = f.number(loc, ("lat",), **kw)
            lon = f.number(loc, ("lng",), **kw)
            if lat is None or lon is None:
                raise PlacesApiParseError(
                    f"{where} results: location without lat/lng", provider=PROVIDER
                )
        results.append(
            GoogleGeocodeResult(
                place_id=f.text(row, s["place_id"], **kw),
                formatted_address=f.text(row, s["formatted_address"], **kw),
                latitude=lat,
                longitude=lon,
                types=f.string_list(row, s["types"], **kw),
                address_components=tuple(f.object_list(row, s["address_components"], **kw) or ()),
                raw=row,
            )
        )
    return GoogleGeocodePage(status=status, results=tuple(results), error_message=error_message)
