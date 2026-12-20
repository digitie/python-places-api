"""네이버 — 검색 API(지역)와 네이버 클라우드(NCP) Maps Geocoding.

두 API는 발급처·키·도메인이 다르다.

- **지역 검색** (:class:`NaverLocalSearchClient`): 네이버 개발자센터 앱의 Client ID/Secret,
  ``X-Naver-Client-Id``/``X-Naver-Client-Secret`` 헤더, ``openapi.naver.com``.
  ``display``는 1~5, ``start``는 1만 허용된다(원천 제한) — 질의당 최대 5건이다.
  제목(``title``)에는 검색어 강조용 ``<b>`` 태그와 HTML 엔터티가 섞여 온다. 원문은
  ``title``에 두고, 태그를 지우고 엔터티를 푼 값은 ``name``에 둔다.
  ``mapx``/``mapy``는 :func:`placesapi.coords.naver_mapxy_to_wgs84`로 WGS84로 바꾼다.
  안정적인 장소 ID를 주지 않는다(``link``는 업체 홈페이지일 수 있어 ID가 아니다).
- **Geocoding** (:class:`NaverCloudGeocodeClient`): NCP 콘솔 Application의 Key ID/Key,
  ``X-NCP-APIGW-API-KEY-ID``/``X-NCP-APIGW-API-KEY`` 헤더. ``count`` 1~100.
  응답 ``x``=경도, ``y``=위도(WGS84 문자열). HTTP 200이어도 본문 ``status``가 ``"OK"``가
  아니면 오류다.
"""

from __future__ import annotations

import html
import re
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from . import _fields as f
from ._drift import RowSchema, SchemaDriftMode, check_schema_drift, validate_schema_drift_mode
from ._http import (
    HttpTransport,
    raise_body_error,
    redact,
    require_key,
    validate_int_range,
    validate_wgs84,
)
from .coords import NaverCoordSystem, naver_mapxy_to_wgs84
from .exceptions import (
    PlacesApiBadRequestError,
    PlacesApiError,
    PlacesApiInvalidParameterError,
    PlacesApiParseError,
    PlacesApiServerError,
)
from .models import GeocodeResult, Place, ReverseGeocodeResult

SEARCH_PROVIDER = "naver"
CLOUD_PROVIDER = "naver_cloud"
DEFAULT_SEARCH_BASE_URL = "https://openapi.naver.com"
LOCAL_SEARCH_PATH = "/v1/search/local.json"
#: 기존(Ncloud AI·NAVER API) 도메인. 기본값.
DEFAULT_GEOCODE_BASE_URL = "https://naveropenapi.apigw.ntruss.com"
#: 신규 Maps 상품 도메인. 콘솔에서 Maps로 새로 만든 Application이면 이 값을 ``base_url``로 준다.
MAPS_GEOCODE_BASE_URL = "https://maps.apigw.ntruss.com"
GEOCODE_PATH = "/map-geocode/v2/geocode"
REVERSE_GEOCODE_PATH = "/map-reversegeocode/v2/gc"

NaverLocalSort = Literal["random", "comment"]

_BOLD_TAG_RE = re.compile(r"</?b>", re.IGNORECASE)

_LOCAL_ENVELOPE = RowSchema(
    {
        "lastBuildDate": ("lastBuildDate",),
        "total": ("total",),
        "start": ("start",),
        "display": ("display",),
    }
)
_LOCAL_ITEM = RowSchema(
    {
        "title": ("title",),
        "link": ("link",),
        "category": ("category",),
        "description": ("description",),
        "telephone": ("telephone",),
        "address": ("address",),
        "roadAddress": ("roadAddress",),
        "mapx": ("mapx",),
        "mapy": ("mapy",),
    }
)
# NCP Geocoding 표는 미검증이다: 2026-12-02 n150 live 시험에서 쓸 수 있는 키가 401
# (errorCode 200 "Authentication information are missing")이라 실응답을 뜨지 못했다. 키 집합은
# 원천 문서 응답 예시 기준이다. 사라져도 경고만 낸다(:mod:`._drift` "검증된 표와 미검증 표").
_GEOCODE_META = RowSchema(
    {
        "totalCount": ("totalCount",),
        "page": ("page",),
        "count": ("count",),
    },
    verified=False,
)
_GEOCODE_ADDRESS = RowSchema(
    {
        "roadAddress": ("roadAddress",),
        "jibunAddress": ("jibunAddress",),
        "englishAddress": ("englishAddress",),
        "addressElements": ("addressElements",),
        "x": ("x",),
        "y": ("y",),
        "distance": ("distance",),
    },
    # distance: 요청에 coordinate(검색 중심)를 줄 때만 의미가 있는 값이라 검사에서 뺀다.
    optional=frozenset({"distance"}),
    verified=False,
)
_REVERSE_GEOCODE_RESULT = RowSchema(
    {
        "name": ("name",),
        "code": ("code",),
        "region": ("region",),
        "land": ("land",),
    },
    # land: legalcode/admcode 결과에는 land가 없다.
    optional=frozenset({"land"}),
    verified=False,
)
_REVERSE_GEOCODE_REGION = RowSchema(
    {
        "area1": ("area1",),
        "area2": ("area2",),
        "area3": ("area3",),
        "area4": ("area4",),
    },
    optional=frozenset({"area4"}),
    verified=False,
)
_REVERSE_GEOCODE_LAND = RowSchema(
    {
        "type": ("type",),
        "name": ("name",),
        "number1": ("number1",),
        "number2": ("number2",),
    },
    optional=frozenset({"type", "name", "number2"}),
    verified=False,
)


def clean_naver_title(title: str | None) -> str | None:
    """네이버 검색 문자열의 ``<b>``/``</b>`` 강조 태그를 지우고 HTML 엔터티(``&amp;`` 등)를 푼다.

    네이버 검색 API는 문자열을 HTML로 보낸다. 제목뿐 아니라 분류·설명·주소에도 엔터티가 올 수
    있어 :class:`NaverLocalItem`은 이 함수를 그 칸들에 똑같이 적용한다(원문은 ``raw``).
    """
    if title is None:
        return None
    cleaned = html.unescape(_BOLD_TAG_RE.sub("", title)).strip()
    return cleaned or None


class NaverLocalItem(BaseModel):
    """지역 검색 결과 한 건. 빈 문자열은 None."""

    model_config = ConfigDict(frozen=True)

    title: str | None = Field(description="원문 제목(<b> 태그·HTML 엔터티 포함)")
    name: str | None = Field(description="태그를 지우고 엔터티를 푼 제목")
    link: str | None
    category: str | None = Field(description="엔터티를 푼 분류")
    description: str | None = Field(description="태그를 지우고 엔터티를 푼 설명")
    telephone: str | None = Field(description="원천이 2023년부터 비워 보낸다(대개 None)")
    address: str | None = Field(description="지번 주소(엔터티를 품)")
    road_address: str | None = Field(description="도로명 주소(원천 키 roadAddress, 엔터티를 품)")
    mapx: float | None = Field(description="원천 mapx(형식은 coord_system)")
    mapy: float | None = Field(description="원천 mapy(형식은 coord_system)")
    lon: float | None = Field(description="WGS84 경도")
    lat: float | None = Field(description="WGS84 위도")
    coord_system: NaverCoordSystem | None = Field(
        description="mapx/mapy 형식 판정: wgs84_e7(현재) / katec(이전)"
    )
    raw: dict[str, Any] = Field(repr=False)

    def to_place(self) -> Place:
        return Place(
            provider="naver",
            id=None,
            name=self.name,
            road_address=self.road_address,
            jibun_address=self.address,
            lon=self.lon,
            lat=self.lat,
            category=self.category,
            phone=self.telephone,
            url=self.link,
            raw=self.raw,
        )


class NaverLocalPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    last_build_date: str | None
    total: int | None
    start: int | None
    display: int | None
    items: tuple[NaverLocalItem, ...]


class NaverGeocodeAddress(BaseModel):
    model_config = ConfigDict(frozen=True)

    road_address: str | None
    jibun_address: str | None
    english_address: str | None
    address_elements: tuple[dict[str, Any], ...]
    x: float | None = Field(description="경도(WGS84)")
    y: float | None = Field(description="위도(WGS84)")
    distance: float | None = Field(description="coordinate를 줬을 때 중심에서의 거리(m)")
    raw: dict[str, Any] = Field(repr=False)

    def to_geocode_result(self) -> GeocodeResult:
        return GeocodeResult(
            provider="naver_cloud",
            address=self.road_address or self.jibun_address,
            road_address=self.road_address,
            jibun_address=self.jibun_address,
            lon=self.x,
            lat=self.y,
            raw=self.raw,
        )


class NaverGeocodePage(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: str
    total_count: int | None
    page: int | None
    count: int | None
    addresses: tuple[NaverGeocodeAddress, ...]
    error_message: str | None


class NaverReverseGeocodeItem(BaseModel):
    """NCP Reverse Geocoding 결과 한 건(roadaddr / addr / legalcode / admcode)."""

    model_config = ConfigDict(frozen=True)

    name: str | None = Field(description="결과 유형: roadaddr, addr, legalcode, admcode")
    area1: str | None = Field(description="시/도")
    area2: str | None = Field(description="시/군/구")
    area3: str | None = Field(description="읍/면/동")
    area4: str | None = Field(description="리")
    road_name: str | None = None
    number1: str | None = None
    number2: str | None = None
    building_name: str | None = None
    land_type: str | None = None
    raw: dict[str, Any] = Field(repr=False)

    def formatted_address(self) -> str | None:
        if self.name == "roadaddr" and self.road_name:
            parts = [p for p in (self.area1, self.area2, self.road_name) if p]
        else:
            parts = [p for p in (self.area1, self.area2, self.area3, self.area4) if p]
        if self.number1:
            prefix = "산" if self.name != "roadaddr" and self.land_type == "2" else ""
            num = (
                f"{prefix}{self.number1}-{self.number2}"
                if self.number2
                else f"{prefix}{self.number1}"
            )
            parts.append(num)
        return " ".join(parts) or None

    def to_reverse_geocode_result(
        self, *, lon: float | None = None, lat: float | None = None
    ) -> ReverseGeocodeResult:
        addr = self.formatted_address()
        return ReverseGeocodeResult(
            provider="naver_cloud",
            address=addr,
            road_address=addr if self.name == "roadaddr" else None,
            jibun_address=addr if self.name == "addr" else None,
            region_1depth=self.area1,
            region_2depth=self.area2,
            region_3depth=self.area3,
            lon=lon,
            lat=lat,
            raw=self.raw,
        )


class NaverReverseGeocodePage(BaseModel):
    model_config = ConfigDict(frozen=True)

    status_code: int
    status_name: str | None
    status_message: str | None
    results: tuple[NaverReverseGeocodeItem, ...]


def _naver_search_error(body: Any) -> tuple[str | None, str | None, bool]:
    if not isinstance(body, dict):
        return None, None, False
    code = body.get("errorCode")
    message = body.get("errorMessage")
    code_text = str(code) if code is not None else None
    # 010: 사용 한도 초과, 012: 속도 제한 초과(네이버 검색 API 오류 코드표).
    return code_text, str(message) if message is not None else None, code_text in {"010", "012"}


def _ncp_error(body: Any) -> tuple[str | None, str | None, bool]:
    if not isinstance(body, dict):
        return None, None, False
    error = body.get("error")
    if isinstance(error, dict):
        code = error.get("errorCode")
        message = error.get("message")
        details = error.get("details")
        text = " - ".join(str(part) for part in (message, details) if part)
        quota = "quota" in text.lower() or "rate limit" in text.lower()
        return (str(code) if code is not None else None), (text or None), quota
    message = body.get("errorMessage")
    status = body.get("status")
    return (
        str(status) if status is not None else None,
        str(message) if message else None,
        False,
    )


def _check_range(provider: str, name: str, value: int | None, low: int, high: int) -> None:
    validate_int_range(provider, name, value, low, high)


class NaverLocalSearchClient:
    """네이버 검색 API(지역) 클라이언트."""

    provider = SEARCH_PROVIDER

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int = 0,
        retry_backoff: float = 0.5,
        schema_drift: SchemaDriftMode = "raise",
        base_url: str = DEFAULT_SEARCH_BASE_URL,
    ) -> None:
        cid = require_key(client_id, name="client_id", provider=SEARCH_PROVIDER)
        secret = require_key(client_secret, name="client_secret", provider=SEARCH_PROVIDER)
        self.schema_drift = validate_schema_drift_mode(schema_drift)
        self._base_url = base_url.rstrip("/")
        self._http = HttpTransport(
            provider=SEARCH_PROVIDER,
            secrets=(cid, secret),
            auth_headers={"X-Naver-Client-Id": cid, "X-Naver-Client-Secret": secret},
            extract_error=_naver_search_error,
            http_client=http_client,
            timeout=timeout,
            max_retries=max_retries,
            retry_backoff=retry_backoff,
        )

    def __repr__(self) -> str:
        return f"NaverLocalSearchClient(base_url={self._base_url!r})"

    async def __aenter__(self) -> NaverLocalSearchClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def search(
        self,
        query: str,
        *,
        display: int | None = None,
        start: int | None = None,
        sort: NaverLocalSort | None = None,
    ) -> NaverLocalPage:
        """지역 검색(``/v1/search/local.json``). ``display`` 1~5, ``start``는 1만(원천 제한)."""
        if not query or not query.strip():
            raise PlacesApiInvalidParameterError("query is required", provider=SEARCH_PROVIDER)
        _check_range(SEARCH_PROVIDER, "display", display, 1, 5)
        _check_range(SEARCH_PROVIDER, "start", start, 1, 1)
        body = await self._http.request_json(
            "GET",
            self._base_url + LOCAL_SEARCH_PATH,
            params={"query": query, "display": display, "start": start, "sort": sort},
        )
        return parse_local_search_response(body, schema_drift=self.schema_drift)

    async def search_places(self, query: str, *, limit: int = 5) -> list[Place]:
        """통합 계층: 지역 검색 결과를 :class:`~placesapi.Place`로(최대 5건)."""
        page = await self.search(query, display=limit)
        return [item.to_place() for item in page.items]


class NaverCloudGeocodeClient:
    """네이버 클라우드 Maps Geocoding / Reverse Geocoding 클라이언트."""

    provider = CLOUD_PROVIDER

    def __init__(
        self,
        key_id: str,
        key: str,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int = 0,
        retry_backoff: float = 0.5,
        schema_drift: SchemaDriftMode = "raise",
        base_url: str = DEFAULT_GEOCODE_BASE_URL,
    ) -> None:
        kid = require_key(key_id, name="key_id", provider=CLOUD_PROVIDER)
        kval = require_key(key, name="key", provider=CLOUD_PROVIDER)
        self.schema_drift = validate_schema_drift_mode(schema_drift)
        self._base_url = base_url.rstrip("/")
        self._http = HttpTransport(
            provider=CLOUD_PROVIDER,
            secrets=(kid, kval),
            auth_headers={"X-NCP-APIGW-API-KEY-ID": kid, "X-NCP-APIGW-API-KEY": kval},
            extract_error=_ncp_error,
            http_client=http_client,
            timeout=timeout,
            max_retries=max_retries,
            retry_backoff=retry_backoff,
        )

    def __repr__(self) -> str:
        return f"NaverCloudGeocodeClient(base_url={self._base_url!r})"

    async def __aenter__(self) -> NaverCloudGeocodeClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def geocode_page(
        self,
        query: str,
        *,
        coordinate: tuple[float, float] | None = None,
        filter: str | None = None,
        language: str | None = None,
        page: int | None = None,
        count: int | None = None,
    ) -> NaverGeocodePage:
        """주소 → 좌표(``/map-geocode/v2/geocode``). ``coordinate``는 ``(경도, 위도)`` 검색 중심."""
        if not query or not query.strip():
            raise PlacesApiInvalidParameterError("query is required", provider=CLOUD_PROVIDER)
        if coordinate is not None:
            validate_wgs84(CLOUD_PROVIDER, coordinate[0], coordinate[1])
        _check_range(CLOUD_PROVIDER, "count", count, 1, 100)
        _check_range(CLOUD_PROVIDER, "page", page, 1, 10_000)
        params: dict[str, Any] = {
            "query": query,
            "coordinate": f"{coordinate[0]},{coordinate[1]}" if coordinate else None,
            "filter": filter,
            "language": language,
            "page": page,
            "count": count,
        }
        body = await self._http.request_json(
            "GET",
            self._base_url + GEOCODE_PATH,
            params=params,
            check_body=_check_geocode_status,
        )
        return parse_geocode_response(body, schema_drift=self.schema_drift)

    async def reverse_geocode_page(
        self,
        lon: float,
        lat: float,
        *,
        orders: str | None = None,
    ) -> NaverReverseGeocodePage:
        """좌표 → 주소(``/map-reversegeocode/v2/gc``). ``orders`` 예: ``"roadaddr,addr"``."""
        validate_wgs84(CLOUD_PROVIDER, lon, lat)
        params: dict[str, Any] = {
            "coords": f"{lon},{lat}",
            "output": "json",
            "orders": orders,
        }
        body = await self._http.request_json(
            "GET",
            self._base_url + REVERSE_GEOCODE_PATH,
            params=params,
            check_body=_check_reverse_geocode_status,
        )
        return parse_reverse_geocode_response(body, schema_drift=self.schema_drift)

    async def geocode(self, query: str, *, limit: int | None = None) -> list[GeocodeResult]:
        """통합 계층: Geocoding 결과를 :class:`~placesapi.GeocodeResult`로."""
        page = await self.geocode_page(query, count=limit)
        return [address.to_geocode_result() for address in page.addresses]

    async def reverse_geocode(
        self, lon: float, lat: float, *, orders: str | None = "roadaddr,addr"
    ) -> list[ReverseGeocodeResult]:
        """통합 계층: Reverse Geocoding 결과를 :class:`~placesapi.ReverseGeocodeResult`로."""
        page = await self.reverse_geocode_page(lon, lat, orders=orders)
        return [item.to_reverse_geocode_result(lon=lon, lat=lat) for item in page.results]


# ---------------------------------------------------------------------------
# 파서
# ---------------------------------------------------------------------------


def parse_local_search_response(
    body: dict[str, Any], *, schema_drift: SchemaDriftMode = "raise"
) -> NaverLocalPage:
    where = "naver:v1/search/local.json"
    rows = f.require_rows(body, "items", provider=SEARCH_PROVIDER, where=where)
    check_schema_drift(
        [body], _LOCAL_ENVELOPE, endpoint=where, provider=SEARCH_PROVIDER, mode=schema_drift
    )
    check_schema_drift(
        rows, _LOCAL_ITEM, endpoint=f"{where} items", provider=SEARCH_PROVIDER, mode=schema_drift
    )
    env_kw = {"provider": SEARCH_PROVIDER, "where": where}
    kw = {"provider": SEARCH_PROVIDER, "where": f"{where} items"}
    s = _LOCAL_ITEM
    items: list[NaverLocalItem] = []
    for row in rows:
        title = f.text(row, s["title"], **kw)
        mapx = f.number(row, s["mapx"], **kw)
        mapy = f.number(row, s["mapy"], **kw)
        lon = lat = None
        system: NaverCoordSystem | None = None
        if mapx is not None and mapy is not None:
            point = None
            reason: str | None = None
            try:
                point = naver_mapxy_to_wgs84(mapx, mapy)
            except ValueError as exc:
                reason = str(exc)
            if reason is not None:
                raise PlacesApiParseError(f"{where} items: {reason}", provider=SEARCH_PROVIDER)
            if point is not None:
                lon, lat, system = point.lon, point.lat, point.system
        items.append(
            NaverLocalItem(
                title=title,
                name=clean_naver_title(title),
                link=f.text(row, s["link"], **kw),
                category=clean_naver_title(f.text(row, s["category"], **kw)),
                description=clean_naver_title(f.text(row, s["description"], **kw)),
                telephone=f.text(row, s["telephone"], **kw),
                address=clean_naver_title(f.text(row, s["address"], **kw)),
                road_address=clean_naver_title(f.text(row, s["roadAddress"], **kw)),
                mapx=mapx,
                mapy=mapy,
                lon=lon,
                lat=lat,
                coord_system=system,
                raw=row,
            )
        )
    return NaverLocalPage(
        last_build_date=f.text(body, _LOCAL_ENVELOPE["lastBuildDate"], **env_kw),
        total=f.integer(body, _LOCAL_ENVELOPE["total"], **env_kw),
        start=f.integer(body, _LOCAL_ENVELOPE["start"], **env_kw),
        display=f.integer(body, _LOCAL_ENVELOPE["display"], **env_kw),
        items=tuple(items),
    )


def _check_geocode_status(body: dict[str, Any]) -> PlacesApiError | None:
    where = "naver_cloud:map-geocode/v2/geocode"
    env_kw = {"provider": CLOUD_PROVIDER, "where": where}
    status = f.text(body, ("status",), **env_kw)
    error_message = f.text(body, ("errorMessage",), **env_kw)
    if status is None:
        return PlacesApiParseError(f"{where}: response has no status", provider=CLOUD_PROVIDER)
    if status != "OK":
        # 200 본문의 오류를 빈 결과로 삼키지 않는다.
        error_type = PlacesApiServerError if status == "SYSTEM_ERROR" else PlacesApiBadRequestError
        return raise_body_error(
            error_type,
            f"{CLOUD_PROVIDER} status {status}: {error_message or '-'}",
            provider=CLOUD_PROVIDER,
            code=status,
            http_status=200,
        )
    return None


def parse_geocode_response(
    body: dict[str, Any],
    *,
    schema_drift: SchemaDriftMode = "raise",
    secrets: tuple[str, ...] = (),
) -> NaverGeocodePage:
    where = "naver_cloud:map-geocode/v2/geocode"
    body_error = _check_geocode_status(body)
    if body_error is not None:
        if secrets:
            body_error.message = redact(body_error.message, secrets)
            body_error.args = (body_error.message,)
            if body_error.code is not None:
                body_error.code = redact(body_error.code, secrets)
        del body, secrets
        raise body_error
    env_kw = {"provider": CLOUD_PROVIDER, "where": where}
    status = f.text(body, ("status",), **env_kw) or "OK"
    error_message = f.text(body, ("errorMessage",), **env_kw)
    rows = f.require_rows(body, "addresses", provider=CLOUD_PROVIDER, where=where)
    meta = f.require_object(body, "meta", provider=CLOUD_PROVIDER, where=where)
    check_schema_drift(
        [meta], _GEOCODE_META, endpoint=f"{where} meta", provider=CLOUD_PROVIDER, mode=schema_drift
    )
    check_schema_drift(
        rows,
        _GEOCODE_ADDRESS,
        endpoint=f"{where} addresses",
        provider=CLOUD_PROVIDER,
        mode=schema_drift,
    )
    kw = {"provider": CLOUD_PROVIDER, "where": f"{where} addresses"}
    s = _GEOCODE_ADDRESS
    addresses = tuple(
        NaverGeocodeAddress(
            road_address=f.text(row, s["roadAddress"], **kw),
            jibun_address=f.text(row, s["jibunAddress"], **kw),
            english_address=f.text(row, s["englishAddress"], **kw),
            address_elements=tuple(f.object_list(row, s["addressElements"], **kw) or ()),
            x=f.number(row, s["x"], **kw),
            y=f.number(row, s["y"], **kw),
            distance=f.number(row, s["distance"], **kw),
            raw=row,
        )
        for row in rows
    )
    meta_kw = {"provider": CLOUD_PROVIDER, "where": f"{where} meta"}
    return NaverGeocodePage(
        status=status,
        total_count=f.integer(meta, _GEOCODE_META["totalCount"], **meta_kw),
        page=f.integer(meta, _GEOCODE_META["page"], **meta_kw),
        count=f.integer(meta, _GEOCODE_META["count"], **meta_kw),
        addresses=addresses,
        error_message=error_message,
    )


def _check_reverse_geocode_status(body: dict[str, Any]) -> PlacesApiError | None:
    where = "naver_cloud:map-reversegeocode/v2/gc"
    try:
        status_obj = f.require_object(body, "status", provider=CLOUD_PROVIDER, where=where)
    except PlacesApiParseError as exc:
        return exc
    kw = {"provider": CLOUD_PROVIDER, "where": f"{where} status"}
    code = f.integer(status_obj, ("code",), **kw)
    if code is None:
        return PlacesApiParseError(f"{where}: status has no code", provider=CLOUD_PROVIDER)
    # 0 = ok, 3 = no results (빈 결과).
    if code in (0, 3):
        return None
    name = f.text(status_obj, ("name",), **kw)
    message = f.text(status_obj, ("message",), **kw)
    error_type = (
        PlacesApiServerError
        if code >= 500 or name == "system error"
        else PlacesApiBadRequestError
    )
    return raise_body_error(
        error_type,
        f"{CLOUD_PROVIDER} reverse geocode status {code} ({name or '-'}): {message or '-'}",
        provider=CLOUD_PROVIDER,
        code=str(code),
        http_status=200,
    )


def _area_name(region: dict[str, Any] | None, key: str, where: str) -> str | None:
    if region is None:
        return None
    kw = {"provider": CLOUD_PROVIDER, "where": where}
    area = f.mapping(region, (key,), **kw)
    if area is None:
        return None
    return f.text(area, ("name",), **kw)


def parse_reverse_geocode_response(
    body: dict[str, Any],
    *,
    schema_drift: SchemaDriftMode = "raise",
    secrets: tuple[str, ...] = (),
) -> NaverReverseGeocodePage:
    where = "naver_cloud:map-reversegeocode/v2/gc"
    body_error = _check_reverse_geocode_status(body)
    if body_error is not None:
        if secrets:
            body_error.message = redact(body_error.message, secrets)
            body_error.args = (body_error.message,)
            if body_error.code is not None:
                body_error.code = redact(body_error.code, secrets)
        del body, secrets
        raise body_error
    status_obj = f.require_object(body, "status", provider=CLOUD_PROVIDER, where=where)
    st_kw = {"provider": CLOUD_PROVIDER, "where": f"{where} status"}
    code = f.integer(status_obj, ("code",), **st_kw)
    assert code is not None
    status_name = f.text(status_obj, ("name",), **st_kw)
    status_message = f.text(status_obj, ("message",), **st_kw)
    rows = f.require_rows(
        body, "results", provider=CLOUD_PROVIDER, where=where, allow_absent=(code == 3)
    )
    check_schema_drift(
        rows,
        _REVERSE_GEOCODE_RESULT,
        endpoint=f"{where} results",
        provider=CLOUD_PROVIDER,
        mode=schema_drift,
    )
    kw = {"provider": CLOUD_PROVIDER, "where": f"{where} results"}
    s = _REVERSE_GEOCODE_RESULT
    region_rows: list[dict[str, Any]] = []
    land_rows: list[dict[str, Any]] = []
    parsed_rows: list[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]] = []
    for row in rows:
        region = f.mapping(row, s["region"], **kw)
        land = f.mapping(row, s["land"], **kw)
        if region is not None:
            region_rows.append(region)
        if land is not None:
            land_rows.append(land)
        parsed_rows.append((row, region, land))
    check_schema_drift(
        region_rows,
        _REVERSE_GEOCODE_REGION,
        endpoint=f"{where} results.region",
        provider=CLOUD_PROVIDER,
        mode=schema_drift,
    )
    check_schema_drift(
        land_rows,
        _REVERSE_GEOCODE_LAND,
        endpoint=f"{where} results.land",
        provider=CLOUD_PROVIDER,
        mode=schema_drift,
    )
    items: list[NaverReverseGeocodeItem] = []
    for row, region, land in parsed_rows:
        road_name = number1 = number2 = building_name = land_type = None
        if land is not None:
            land_type = f.text(land, ("type",), **kw)
            road_name = f.text(land, ("name",), **kw)
            number1 = f.text(land, ("number1",), **kw)
            number2 = f.text(land, ("number2",), **kw)
            addition0 = f.mapping(land, ("addition0",), **kw)
            if addition0 is not None and f.text(addition0, ("type",), **kw) == "building":
                building_name = f.text(addition0, ("value",), **kw)
        items.append(
            NaverReverseGeocodeItem(
                name=f.text(row, s["name"], **kw),
                area1=_area_name(region, "area1", f"{where} results.region"),
                area2=_area_name(region, "area2", f"{where} results.region"),
                area3=_area_name(region, "area3", f"{where} results.region"),
                area4=_area_name(region, "area4", f"{where} results.region"),
                road_name=road_name,
                number1=number1,
                number2=number2,
                building_name=building_name,
                land_type=land_type,
                raw=row,
            )
        )
    return NaverReverseGeocodePage(
        status_code=code,
        status_name=status_name,
        status_message=status_message,
        results=tuple(items),
    )
