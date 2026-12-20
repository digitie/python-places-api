"""Google Places API (New) — Text Search.

- 엔드포인트: ``POST https://places.googleapis.com/v1/places:searchText``.
- 인증: ``X-Goog-Api-Key`` 헤더. **field mask**(``X-Goog-FieldMask``)가 필수이며, 요청한 필드가
  과금 SKU를 정한다(예: ``places.id``만 = Essentials IDs Only, ``displayName``/``formattedAddress``/
  ``location`` = Pro, 전화·웹사이트 = Enterprise). 그래서 기본 mask는 작게 두고 소비자가 고른다.
- 페이지: ``pageSize`` 1~20, 다음 쪽은 ``nextPageToken``(mask에 ``nextPageToken``을 넣어야 온다).
- 결과가 0건이면 원천이 ``places`` 키 자체를 빼고 ``{}``를 준다 — 빈 목록으로 읽는다.
- 원천은 **값이 없는 필드를 응답에서 뺀다**(전화번호 없는 장소는 ``nationalPhoneNumber`` 키가 없음).
  그래서 형식 변경 검사는 요청 mask에 든 필드 중 장소마다 늘 있는 ``id``·``displayName``·
  ``formattedAddress``·``location``만 본다.
- 이용 약관: Places 결과를 구글 지도가 아닌 지도 위에 표시하는 데는 제한이 있다. 소비자 책임이다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from . import _fields as f
from ._drift import RowSchema, SchemaDriftMode, check_schema_drift, validate_schema_drift_mode
from ._http import HttpTransport, raise_body_error, require_key
from .exceptions import (
    PlacesApiBadRequestError,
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
    verified=False,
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
        return ReverseGeocodeResult(
            provider="google",
            address=self.formatted_address,
            formatted_address=self.formatted_address,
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
    if not isinstance(body, dict) or not isinstance(body.get("error"), dict):
        return None, None, False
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


class GooglePlacesClient:
    """Google Places API (New) 클라이언트(Text Search)."""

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
        self._key = require_key(api_key, name="api_key", provider=PROVIDER)
        self.schema_drift = validate_schema_drift_mode(schema_drift)
        self._base_url = base_url.rstrip("/")
        self._geocode_base_url = geocode_base_url.rstrip("/")
        self._secrets = (self._key,)
        self._http = HttpTransport(
            provider=PROVIDER,
            secrets=self._secrets,
            auth_headers={"X-Goog-Api-Key": self._key},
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
        if page_size is not None and not (1 <= page_size <= 20):
            raise PlacesApiInvalidParameterError(
                f"page_size must be between 1 and 20, got {page_size}", provider=PROVIDER
            )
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
        """``places:searchNearby``. ``radius``는 (0, 50000]m, ``max_result_count``는 1~20."""
        if not (0 < radius <= 50000):
            raise PlacesApiInvalidParameterError(
                f"radius must be in (0, 50000], got {radius}", provider=PROVIDER
            )
        if max_result_count is not None and not (1 <= max_result_count <= 20):
            raise PlacesApiInvalidParameterError(
                f"max_result_count must be between 1 and 20, got {max_result_count}",
                provider=PROVIDER,
            )
        paths = normalize_field_mask(field_mask)
        body: dict[str, Any] = dict(extra_body or {})
        body["locationRestriction"] = {
            "circle": {
                "center": {"latitude": latitude, "longitude": longitude},
                "radius": radius,
            }
        }
        for key, value in (
            ("includedTypes", list(included_types) if included_types is not None else None),
            ("excludedTypes", list(excluded_types) if excluded_types is not None else None),
            (
                "includedPrimaryTypes",
                list(included_primary_types) if included_primary_types is not None else None,
            ),
            (
                "excludedPrimaryTypes",
                list(excluded_primary_types) if excluded_primary_types is not None else None,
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
        cleaned = place_id.strip()
        if cleaned.startswith("places/"):
            cleaned = cleaned[len("places/") :]
        if not cleaned or "/" in cleaned or ".." in cleaned or any(c.isspace() for c in cleaned):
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

        키는 쿼리가 아니라 ``X-Goog-Api-Key`` 헤더로만 보낸다.
        """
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
            check_body=lambda body: _check_geocode_status(body, secrets=self._secrets),
        )
        return parse_reverse_geocode_response(
            payload, schema_drift=self.schema_drift, secrets=self._secrets
        )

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


def _check_geocode_status(body: dict[str, Any], *, secrets: tuple[str, ...] = ()) -> None:
    where = "google:maps/api/geocode/json"
    env_kw = {"provider": PROVIDER, "where": where}
    status = f.text(body, ("status",), **env_kw)
    if status is None:
        raise PlacesApiParseError(f"{where}: response has no status", provider=PROVIDER)
    if status in ("OK", "ZERO_RESULTS"):
        return
    error_message = f.text(body, ("error_message",), **env_kw)
    error_type: type[PlacesApiBadRequestError | PlacesApiRateLimitError | PlacesApiServerError]
    if status == "OVER_QUERY_LIMIT":
        error_type = PlacesApiRateLimitError
    elif status == "UNKNOWN_ERROR":
        error_type = PlacesApiServerError
    else:
        error_type = PlacesApiBadRequestError
    raise raise_body_error(
        error_type,
        f"{PROVIDER} geocode status {status}: {error_message or '-'}",
        provider=PROVIDER,
        secrets=secrets,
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
    _check_geocode_status(body, secrets=secrets)
    env_kw = {"provider": PROVIDER, "where": where}
    status = f.text(body, ("status",), **env_kw) or "OK"
    error_message = f.text(body, ("error_message",), **env_kw)
    rows = f.require_rows(body, "results", provider=PROVIDER, where=where, allow_absent=True)
    check_schema_drift(
        rows,
        _GEOCODE_RESULT,
        endpoint=f"{where} results",
        provider=PROVIDER,
        mode=schema_drift,
    )
    kw = {"provider": PROVIDER, "where": f"{where} results"}
    s = _GEOCODE_RESULT
    results: list[GoogleGeocodeResult] = []
    for row in rows:
        geom = f.mapping(row, s["geometry"], **kw)
        lat = lon = None
        if geom is not None:
            loc = f.mapping(geom, ("location",), **kw)
            if loc is not None:
                lat = f.number(loc, ("lat",), **kw)
                lon = f.number(loc, ("lng",), **kw)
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
