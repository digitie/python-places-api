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
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from . import _fields as f
from ._drift import RowSchema, SchemaDriftMode, check_schema_drift, validate_schema_drift_mode
from ._http import HttpTransport, require_key
from .exceptions import PlacesApiInvalidParameterError, PlacesApiParseError
from .models import Place

PROVIDER = "google"
DEFAULT_BASE_URL = "https://places.googleapis.com"
TEXT_SEARCH_PATH = "/v1/places:searchText"

#: 기본 field mask — Text Search Pro SKU 범위(전화·웹사이트 같은 Enterprise 필드는 넣지 않음).
DEFAULT_FIELD_MASK: tuple[str, ...] = (
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.location",
    "places.primaryTypeDisplayName",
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


def requested_place_fields(paths: Sequence[str]) -> frozenset[str] | None:
    """mask에서 요청한 장소 최상위 필드. ``*``/``places``/``places.*``면 None(전부)."""
    fields: set[str] = set()
    for path in paths:
        if path in ("*", "places", "places.*"):
            return None
        if path.startswith("places."):
            fields.add(path.split(".")[1])
    return frozenset(fields)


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
    ) -> None:
        self._key = require_key(api_key, name="api_key", provider=PROVIDER)
        self.schema_drift = validate_schema_drift_mode(schema_drift)
        self._base_url = base_url.rstrip("/")
        self._http = HttpTransport(
            provider=PROVIDER,
            secrets=(self._key,),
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

    async def search_places(
        self, query: str, *, limit: int = 20, language_code: str | None = "ko"
    ) -> list[Place]:
        """통합 계층: 기본 mask로 Text Search 첫 페이지를 :class:`~placesapi.Place`로."""
        page = await self.text_search(query, page_size=limit, language_code=language_code)
        return [place.to_place() for place in page.places]


def _localized_text(value: dict[str, Any] | None, where: str) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    kw = {"provider": PROVIDER, "where": where}
    return f.text(value, ("text",), **kw), f.text(value, ("languageCode",), **kw)


def parse_text_search_response(
    body: dict[str, Any],
    *,
    field_mask: Sequence[str] = DEFAULT_FIELD_MASK,
    schema_drift: SchemaDriftMode = "raise",
) -> GoogleTextSearchPage:
    where = "google:v1/places:searchText"
    rows = f.require_rows(body, "places", provider=PROVIDER, where=where, allow_absent=True)
    requested = requested_place_fields(normalize_field_mask(field_mask))
    skip = frozenset() if requested is None else frozenset(set(_PLACE.fields) - requested)
    check_schema_drift(
        rows, _PLACE, endpoint=f"{where} places", provider=PROVIDER, mode=schema_drift, skip=skip
    )
    kw = {"provider": PROVIDER, "where": f"{where} places"}
    s = _PLACE
    places: list[GooglePlace] = []
    for row in rows:
        name, language = _localized_text(f.mapping(row, s["displayName"], **kw), where)
        type_name, _ = _localized_text(f.mapping(row, s["primaryTypeDisplayName"], **kw), where)
        location = f.mapping(row, s["location"], **kw)
        lat = lon = None
        if location is not None:
            lat = f.number(location, ("latitude",), **kw)
            lon = f.number(location, ("longitude",), **kw)
            if lat is None or lon is None:
                raise PlacesApiParseError(
                    f"{where} places: location without latitude/longitude", provider=PROVIDER
                )
        places.append(
            GooglePlace(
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
        )
    token = f.text(body, ("nextPageToken",), provider=PROVIDER, where=where)
    return GoogleTextSearchPage(places=tuple(places), next_page_token=token)
