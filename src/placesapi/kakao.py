"""카카오 로컬 API — 키워드·카테고리 장소 검색, 주소 검색, 좌표 → 주소·행정구역 변환.

- 인증: ``Authorization: KakaoAK {REST API 키}`` 헤더.
- 좌표: 응답 ``x``=경도, ``y``=위도(WGS84, 문자열). 이 라이브러리는 실수로 바꾼다.
- 페이지: 키워드·카테고리 검색 ``page`` 1~45, ``size`` 1~15. 주소 검색 ``page`` 1~45, ``size`` 1~30.
  ``meta.pageable_count``(최대 45쪽 분량)가 ``total_count``보다 작을 수 있다 — 전체를 다 볼 수
  없다는 뜻이니 소비자가 ``is_end``와 함께 판단한다.
"""

from __future__ import annotations

from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from . import _fields as f
from ._drift import RowSchema, SchemaDriftMode, check_schema_drift, validate_schema_drift_mode
from ._http import (
    HttpTransport,
    require_key,
    validate_finite_float,
    validate_int_range,
    validate_wgs84,
)
from .exceptions import PlacesApiInvalidParameterError
from .models import GeocodeResult, Place, ReverseGeocodeResult

PROVIDER = "kakao"
DEFAULT_BASE_URL = "https://dapi.kakao.com"
KEYWORD_PATH = "/v2/local/search/keyword.json"
CATEGORY_PATH = "/v2/local/search/category.json"
ADDRESS_PATH = "/v2/local/search/address.json"
COORD2ADDRESS_PATH = "/v2/local/geo/coord2address.json"
COORD2REGION_PATH = "/v2/local/geo/coord2regioncode.json"

KakaoSort = Literal["accuracy", "distance"]
KakaoAnalyzeType = Literal["similar", "exact"]
KakaoCoordSystem = Literal["WGS84", "WCONGNAMUL", "CONGNAMUL", "WTM", "TM"]

# ---------------------------------------------------------------------------
# "모델 필드 → 원천 키" 표. 파서는 이 표로 읽고, 같은 표로 응답 단위 형식 변경을 검사한다.
# 2026-12 기준 카카오 개발자 문서 응답 예시의 키 집합과 대조했다.
# ---------------------------------------------------------------------------
_KEYWORD_DOC = RowSchema(
    {
        "id": ("id",),
        "place_name": ("place_name",),
        "category_name": ("category_name",),
        "category_group_code": ("category_group_code",),
        "category_group_name": ("category_group_name",),
        "phone": ("phone",),
        "address_name": ("address_name",),
        "road_address_name": ("road_address_name",),
        "x": ("x",),
        "y": ("y",),
        "place_url": ("place_url",),
        "distance": ("distance",),
    },
    # distance: 중심 좌표(x,y)를 주지 않은 호출에서는 원천이 키를 빼거나 빈 값으로 준다.
    optional=frozenset({"distance"}),
)
_KEYWORD_META = RowSchema(
    {
        "total_count": ("total_count",),
        "pageable_count": ("pageable_count",),
        "is_end": ("is_end",),
        "same_name": ("same_name",),
    },
    # same_name: 질의에서 지역명을 인식했을 때의 부가 정보라 문서상 선택 항목이다.
    optional=frozenset({"same_name"}),
)
_ADDRESS_DOC = RowSchema(
    {
        "address_name": ("address_name",),
        "address_type": ("address_type",),
        "x": ("x",),
        "y": ("y",),
        "address": ("address",),
        "road_address": ("road_address",),
    }
)
_ADDRESS_META = RowSchema(
    {
        "total_count": ("total_count",),
        "pageable_count": ("pageable_count",),
        "is_end": ("is_end",),
    }
)
_JIBUN = RowSchema(
    {
        "address_name": ("address_name",),
        "region_1depth_name": ("region_1depth_name",),
        "region_2depth_name": ("region_2depth_name",),
        "region_3depth_name": ("region_3depth_name",),
        "h_code": ("h_code",),
        "b_code": ("b_code",),
        "mountain_yn": ("mountain_yn",),
        "main_address_no": ("main_address_no",),
        "sub_address_no": ("sub_address_no",),
        "x": ("x",),
        "y": ("y",),
    }
)
_ROAD = RowSchema(
    {
        "address_name": ("address_name",),
        "region_1depth_name": ("region_1depth_name",),
        "region_2depth_name": ("region_2depth_name",),
        "region_3depth_name": ("region_3depth_name",),
        "road_name": ("road_name",),
        "underground_yn": ("underground_yn",),
        "main_building_no": ("main_building_no",),
        "sub_building_no": ("sub_building_no",),
        "building_name": ("building_name",),
        "zone_no": ("zone_no",),
        "x": ("x",),
        "y": ("y",),
    }
)
_COORD_META = RowSchema(
    {
        "total_count": ("total_count",),
    }
)
_COORD2ADDR_DOC = RowSchema(
    {
        "road_address": ("road_address",),
        "address": ("address",),
    }
)
_COORD_JIBUN = RowSchema(
    {
        "address_name": ("address_name",),
        "region_1depth_name": ("region_1depth_name",),
        "region_2depth_name": ("region_2depth_name",),
        "region_3depth_name": ("region_3depth_name",),
        "mountain_yn": ("mountain_yn",),
        "main_address_no": ("main_address_no",),
        "sub_address_no": ("sub_address_no",),
        "zip_code": ("zip_code",),
    },
    # zip_code: 구 우편번호라 원천이 생략하거나 빈 문자열을 줄 수 있다.
    optional=frozenset({"zip_code"}),
)
_COORD_ROAD = RowSchema(
    {
        "address_name": ("address_name",),
        "region_1depth_name": ("region_1depth_name",),
        "region_2depth_name": ("region_2depth_name",),
        "region_3depth_name": ("region_3depth_name",),
        "road_name": ("road_name",),
        "underground_yn": ("underground_yn",),
        "main_building_no": ("main_building_no",),
        "sub_building_no": ("sub_building_no",),
        "building_name": ("building_name",),
        "zone_no": ("zone_no",),
    }
)
_REGION_DOC = RowSchema(
    {
        "region_type": ("region_type",),
        "code": ("code",),
        "address_name": ("address_name",),
        "region_1depth_name": ("region_1depth_name",),
        "region_2depth_name": ("region_2depth_name",),
        "region_3depth_name": ("region_3depth_name",),
        "region_4depth_name": ("region_4depth_name",),
        "x": ("x",),
        "y": ("y",),
    }
)


class KakaoMeta(BaseModel):
    """검색 결과 메타.

    ``total_count``는 전체 건수, ``pageable_count``는 노출 가능 건수(최대 45쪽 분량).
    """

    model_config = ConfigDict(frozen=True)

    total_count: int | None
    pageable_count: int | None
    is_end: bool | None
    same_name: dict[str, Any] | None = None


class KakaoPlace(BaseModel):
    """키워드 검색 문서 한 건. 빈 문자열은 None."""

    model_config = ConfigDict(frozen=True)

    id: str | None
    place_name: str | None
    category_name: str | None
    category_group_code: str | None
    category_group_name: str | None
    phone: str | None
    address_name: str | None = Field(description="지번 주소")
    road_address_name: str | None = Field(description="도로명 주소")
    x: float | None = Field(description="경도(WGS84)")
    y: float | None = Field(description="위도(WGS84)")
    place_url: str | None
    distance: int | None = Field(description="중심 좌표에서의 거리(m). 중심을 안 주면 None.")
    raw: dict[str, Any] = Field(repr=False)

    def to_place(self) -> Place:
        return Place(
            provider="kakao",
            id=self.id,
            name=self.place_name,
            road_address=self.road_address_name,
            jibun_address=self.address_name,
            lon=self.x,
            lat=self.y,
            category=self.category_name,
            phone=self.phone,
            url=self.place_url,
            raw=self.raw,
        )


class KakaoKeywordPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    meta: KakaoMeta
    documents: tuple[KakaoPlace, ...]


class KakaoJibunAddress(BaseModel):
    model_config = ConfigDict(frozen=True)

    address_name: str | None
    region_1depth_name: str | None
    region_2depth_name: str | None
    region_3depth_name: str | None
    h_code: str | None
    b_code: str | None
    mountain_yn: str | None
    main_address_no: str | None
    sub_address_no: str | None
    x: float | None
    y: float | None


class KakaoRoadAddress(BaseModel):
    model_config = ConfigDict(frozen=True)

    address_name: str | None
    region_1depth_name: str | None
    region_2depth_name: str | None
    region_3depth_name: str | None
    road_name: str | None
    underground_yn: str | None
    main_building_no: str | None
    sub_building_no: str | None
    building_name: str | None
    zone_no: str | None
    x: float | None
    y: float | None


class KakaoAddressDocument(BaseModel):
    """주소 검색 문서 한 건. ``address``(지번)·``road_address``(도로명)는 없으면 None."""

    model_config = ConfigDict(frozen=True)

    address_name: str | None
    address_type: str | None = Field(description="REGION / ROAD / REGION_ADDR / ROAD_ADDR")
    x: float | None = Field(description="경도(WGS84)")
    y: float | None = Field(description="위도(WGS84)")
    address: KakaoJibunAddress | None
    road_address: KakaoRoadAddress | None
    raw: dict[str, Any] = Field(repr=False)

    def to_geocode_result(self) -> GeocodeResult:
        return GeocodeResult(
            provider="kakao",
            address=self.address_name,
            road_address=self.road_address.address_name if self.road_address else None,
            jibun_address=self.address.address_name if self.address else None,
            lon=self.x,
            lat=self.y,
            raw=self.raw,
        )


class KakaoAddressPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    meta: KakaoMeta
    documents: tuple[KakaoAddressDocument, ...]


class KakaoCoordMeta(BaseModel):
    """좌표 → 주소/행정구역 변환 결과 메타."""

    model_config = ConfigDict(frozen=True)

    total_count: int | None


class KakaoCoordJibunAddress(BaseModel):
    model_config = ConfigDict(frozen=True)

    address_name: str | None
    region_1depth_name: str | None
    region_2depth_name: str | None
    region_3depth_name: str | None
    mountain_yn: str | None
    main_address_no: str | None
    sub_address_no: str | None
    zip_code: str | None = None


class KakaoCoordRoadAddress(BaseModel):
    model_config = ConfigDict(frozen=True)

    address_name: str | None
    region_1depth_name: str | None
    region_2depth_name: str | None
    region_3depth_name: str | None
    road_name: str | None
    underground_yn: str | None
    main_building_no: str | None
    sub_building_no: str | None
    building_name: str | None
    zone_no: str | None


class KakaoCoord2AddressDocument(BaseModel):
    """좌표 → 주소 변환 문서 한 건."""

    model_config = ConfigDict(frozen=True)

    road_address: KakaoCoordRoadAddress | None
    address: KakaoCoordJibunAddress | None
    raw: dict[str, Any] = Field(repr=False)

    def to_reverse_geocode_result(
        self, *, lon: float | None = None, lat: float | None = None
    ) -> ReverseGeocodeResult:
        road = self.road_address
        jibun = self.address
        road_name = road.address_name if road else None
        jibun_name = jibun.address_name if jibun else None
        return ReverseGeocodeResult(
            provider="kakao",
            address=road_name or jibun_name,
            road_address=road_name,
            jibun_address=jibun_name,
            region_1depth=(
                (road.region_1depth_name if road else None)
                or (jibun.region_1depth_name if jibun else None)
            ),
            region_2depth=(
                (road.region_2depth_name if road else None)
                or (jibun.region_2depth_name if jibun else None)
            ),
            region_3depth=(
                (road.region_3depth_name if road else None)
                or (jibun.region_3depth_name if jibun else None)
            ),
            lon=lon,
            lat=lat,
            raw=self.raw,
        )


class KakaoCoord2AddressPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    meta: KakaoCoordMeta
    documents: tuple[KakaoCoord2AddressDocument, ...]


class KakaoRegionDocument(BaseModel):
    """좌표 → 행정구역정보 변환 문서 한 건(법정동 B / 행정동 H)."""

    model_config = ConfigDict(frozen=True)

    region_type: str | None = Field(description="H(행정동) 또는 B(법정동)")
    code: str | None
    address_name: str | None
    region_1depth_name: str | None
    region_2depth_name: str | None
    region_3depth_name: str | None
    region_4depth_name: str | None
    x: float | None = Field(description="중심 경도")
    y: float | None = Field(description="중심 위도")
    raw: dict[str, Any] = Field(repr=False)


class KakaoCoord2RegionPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    meta: KakaoCoordMeta
    documents: tuple[KakaoRegionDocument, ...]


def _kakao_error(body: Any) -> tuple[str | None, str | None, bool]:
    if not isinstance(body, dict):
        return None, None, False
    code = body.get("errorType") or body.get("code")
    message = body.get("message") or body.get("msg")
    code_text = str(code) if code is not None else None
    # 카카오 공통 오류 -10 / RequestThrottled = 허용 호출량 초과.
    quota = code_text in {"-10", "RequestThrottled"}
    return code_text, str(message) if message is not None else None, quota


def _check_range(name: str, value: int | None, low: int, high: int) -> None:
    validate_int_range(PROVIDER, name, value, low, high)


def _check_coord(x: float, y: float, input_coord: KakaoCoordSystem | None) -> None:
    if input_coord is None or input_coord == "WGS84":
        validate_wgs84(PROVIDER, x, y, lon_name="x", lat_name="y")
    else:
        validate_finite_float(PROVIDER, "x", x)
        validate_finite_float(PROVIDER, "y", y)


class KakaoLocalClient:
    """카카오 로컬 API 클라이언트.

    ``http_client``를 주면 그 :class:`httpx.AsyncClient`를 쓰고 닫지 않는다(시험의
    ``MockTransport``나 공유 연결 풀). 주지 않으면 직접 만들고 :meth:`aclose`에서 닫는다.
    """

    provider = PROVIDER

    def __init__(
        self,
        rest_api_key: str,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int = 0,
        retry_backoff: float = 0.5,
        schema_drift: SchemaDriftMode = "raise",
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        key = require_key(rest_api_key, name="rest_api_key", provider=PROVIDER)
        self.schema_drift = validate_schema_drift_mode(schema_drift)
        self._base_url = base_url.rstrip("/")
        self._http = HttpTransport(
            provider=PROVIDER,
            secrets=(key,),
            auth_headers={"Authorization": f"KakaoAK {key}"},
            extract_error=_kakao_error,
            http_client=http_client,
            timeout=timeout,
            max_retries=max_retries,
            retry_backoff=retry_backoff,
        )

    def __repr__(self) -> str:
        return f"KakaoLocalClient(base_url={self._base_url!r})"

    async def __aenter__(self) -> KakaoLocalClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def search_keyword(
        self,
        query: str,
        *,
        category_group_code: str | None = None,
        x: float | None = None,
        y: float | None = None,
        radius: int | None = None,
        rect: str | None = None,
        page: int | None = None,
        size: int | None = None,
        sort: KakaoSort | None = None,
    ) -> KakaoKeywordPage:
        """키워드로 장소를 검색한다(``/v2/local/search/keyword.json``).

        ``x``/``y``는 중심 경도/위도, ``radius``는 0~20000m. 생략한 인자는 보내지 않는다
        (원천 기본값: ``page=1``, ``size=15``, ``sort="accuracy"``).
        """
        if not query or not query.strip():
            raise PlacesApiInvalidParameterError("query is required", provider=PROVIDER)
        validate_wgs84(PROVIDER, x, y, lon_name="x", lat_name="y")
        _check_range("page", page, 1, 45)
        _check_range("size", size, 1, 15)
        _check_range("radius", radius, 0, 20000)
        params = {
            "query": query,
            "category_group_code": category_group_code,
            "x": x,
            "y": y,
            "radius": radius,
            "rect": rect,
            "page": page,
            "size": size,
            "sort": sort,
        }
        body = await self._http.request_json(
            "GET", self._base_url + KEYWORD_PATH, params=params
        )
        return parse_keyword_response(body, schema_drift=self.schema_drift)

    async def search_address(
        self,
        query: str,
        *,
        analyze_type: KakaoAnalyzeType | None = None,
        page: int | None = None,
        size: int | None = None,
    ) -> KakaoAddressPage:
        """주소 문자열로 좌표를 찾는다(``/v2/local/search/address.json``).

        원천 기본값: ``analyze_type="similar"``, ``page=1``, ``size=10``.
        """
        if not query or not query.strip():
            raise PlacesApiInvalidParameterError("query is required", provider=PROVIDER)
        _check_range("page", page, 1, 45)
        _check_range("size", size, 1, 30)
        params = {"query": query, "analyze_type": analyze_type, "page": page, "size": size}
        body = await self._http.request_json(
            "GET", self._base_url + ADDRESS_PATH, params=params
        )
        return parse_address_response(body, schema_drift=self.schema_drift)

    async def search_category(
        self,
        category_group_code: str,
        *,
        x: float | None = None,
        y: float | None = None,
        radius: int | None = None,
        rect: str | None = None,
        page: int | None = None,
        size: int | None = None,
        sort: KakaoSort | None = None,
    ) -> KakaoKeywordPage:
        """카테고리 그룹 코드로 장소를 검색한다(``/v2/local/search/category.json``).

        ``x``/``y``는 중심 경도/위도, ``radius``는 0~20000m.
        """
        if not category_group_code or not category_group_code.strip():
            raise PlacesApiInvalidParameterError(
                "category_group_code is required", provider=PROVIDER
            )
        validate_wgs84(PROVIDER, x, y, lon_name="x", lat_name="y")
        _check_range("page", page, 1, 45)
        _check_range("size", size, 1, 15)
        _check_range("radius", radius, 0, 20000)
        params = {
            "category_group_code": category_group_code,
            "x": x,
            "y": y,
            "radius": radius,
            "rect": rect,
            "page": page,
            "size": size,
            "sort": sort,
        }
        body = await self._http.request_json(
            "GET", self._base_url + CATEGORY_PATH, params=params
        )
        return parse_category_response(body, schema_drift=self.schema_drift)

    async def coord_to_address(
        self,
        x: float,
        y: float,
        *,
        input_coord: KakaoCoordSystem | None = None,
    ) -> KakaoCoord2AddressPage:
        """좌표를 주소로 변환한다(``/v2/local/geo/coord2address.json``). ``x``=경도, ``y``=위도."""
        _check_coord(x, y, input_coord)
        params: dict[str, Any] = {"x": x, "y": y, "input_coord": input_coord}
        body = await self._http.request_json(
            "GET", self._base_url + COORD2ADDRESS_PATH, params=params
        )
        return parse_coord2address_response(body, schema_drift=self.schema_drift)

    async def coord_to_region(
        self,
        x: float,
        y: float,
        *,
        input_coord: KakaoCoordSystem | None = None,
        output_coord: KakaoCoordSystem | None = None,
    ) -> KakaoCoord2RegionPage:
        """좌표를 행정구역(법정동·행정동) 정보로 변환(``/v2/local/geo/coord2regioncode.json``)."""
        _check_coord(x, y, input_coord)
        params: dict[str, Any] = {
            "x": x,
            "y": y,
            "input_coord": input_coord,
            "output_coord": output_coord,
        }
        body = await self._http.request_json(
            "GET", self._base_url + COORD2REGION_PATH, params=params
        )
        return parse_coord2region_response(body, schema_drift=self.schema_drift)

    async def search_places(self, query: str, *, limit: int = 15) -> list[Place]:
        """통합 계층: 키워드 검색 첫 페이지를 :class:`~placesapi.Place`로."""
        page = await self.search_keyword(query, size=limit)
        return [doc.to_place() for doc in page.documents]

    async def geocode(self, query: str, *, limit: int = 10) -> list[GeocodeResult]:
        """통합 계층: 주소 검색 첫 페이지를 :class:`~placesapi.GeocodeResult`로."""
        page = await self.search_address(query, size=limit)
        return [doc.to_geocode_result() for doc in page.documents]

    async def reverse_geocode(self, lon: float, lat: float) -> list[ReverseGeocodeResult]:
        """통합 계층: 좌표 → 주소 변환 결과를 :class:`~placesapi.ReverseGeocodeResult`로."""
        page = await self.coord_to_address(x=lon, y=lat)
        return [doc.to_reverse_geocode_result(lon=lon, lat=lat) for doc in page.documents]


# ---------------------------------------------------------------------------
# 파서(네트워크 없이 시험·재사용할 수 있게 공개)
# ---------------------------------------------------------------------------


def _parse_meta(
    body: dict[str, Any], schema: RowSchema, *, where: str, mode: SchemaDriftMode
) -> KakaoMeta:
    meta = f.require_object(body, "meta", provider=PROVIDER, where=where)
    check_schema_drift([meta], schema, endpoint=f"{where} meta", provider=PROVIDER, mode=mode)
    kw = {"provider": PROVIDER, "where": f"{where} meta"}
    return KakaoMeta(
        total_count=f.integer(meta, schema["total_count"], **kw),
        pageable_count=f.integer(meta, schema["pageable_count"], **kw),
        is_end=f.boolean(meta, schema["is_end"], **kw),
        same_name=f.mapping(meta, ("same_name",), **kw),
    )


def _parse_place_list_response(
    body: dict[str, Any], *, where: str, schema_drift: SchemaDriftMode
) -> KakaoKeywordPage:
    rows = f.require_rows(body, "documents", provider=PROVIDER, where=where)
    meta = _parse_meta(body, _KEYWORD_META, where=where, mode=schema_drift)
    check_schema_drift(
        rows, _KEYWORD_DOC, endpoint=f"{where} documents", provider=PROVIDER, mode=schema_drift
    )
    s = _KEYWORD_DOC
    kw = {"provider": PROVIDER, "where": f"{where} documents"}
    docs = tuple(
        KakaoPlace(
            id=f.text(row, s["id"], **kw),
            place_name=f.text(row, s["place_name"], **kw),
            category_name=f.text(row, s["category_name"], **kw),
            category_group_code=f.text(row, s["category_group_code"], **kw),
            category_group_name=f.text(row, s["category_group_name"], **kw),
            phone=f.text(row, s["phone"], **kw),
            address_name=f.text(row, s["address_name"], **kw),
            road_address_name=f.text(row, s["road_address_name"], **kw),
            x=f.number(row, s["x"], **kw),
            y=f.number(row, s["y"], **kw),
            place_url=f.text(row, s["place_url"], **kw),
            distance=f.integer(row, s["distance"], **kw),
            raw=row,
        )
        for row in rows
    )
    return KakaoKeywordPage(meta=meta, documents=docs)


def parse_keyword_response(
    body: dict[str, Any], *, schema_drift: SchemaDriftMode = "raise"
) -> KakaoKeywordPage:
    return _parse_place_list_response(
        body, where="kakao:search/keyword.json", schema_drift=schema_drift
    )


def parse_category_response(
    body: dict[str, Any], *, schema_drift: SchemaDriftMode = "raise"
) -> KakaoKeywordPage:
    return _parse_place_list_response(
        body, where="kakao:search/category.json", schema_drift=schema_drift
    )


def _parse_jibun(obj: dict[str, Any], where: str) -> KakaoJibunAddress:
    s = _JIBUN
    kw = {"provider": PROVIDER, "where": where}
    return KakaoJibunAddress(
        **{name: f.text(obj, s[name], **kw) for name in s.fields if name not in ("x", "y")},
        x=f.number(obj, s["x"], **kw),
        y=f.number(obj, s["y"], **kw),
    )


def _parse_road(obj: dict[str, Any], where: str) -> KakaoRoadAddress:
    s = _ROAD
    kw = {"provider": PROVIDER, "where": where}
    return KakaoRoadAddress(
        **{name: f.text(obj, s[name], **kw) for name in s.fields if name not in ("x", "y")},
        x=f.number(obj, s["x"], **kw),
        y=f.number(obj, s["y"], **kw),
    )


def parse_address_response(
    body: dict[str, Any], *, schema_drift: SchemaDriftMode = "raise"
) -> KakaoAddressPage:
    where = "kakao:search/address.json"
    rows = f.require_rows(body, "documents", provider=PROVIDER, where=where)
    meta = _parse_meta(body, _ADDRESS_META, where=where, mode=schema_drift)
    check_schema_drift(
        rows, _ADDRESS_DOC, endpoint=f"{where} documents", provider=PROVIDER, mode=schema_drift
    )
    s = _ADDRESS_DOC
    kw = {"provider": PROVIDER, "where": f"{where} documents"}
    jibun_rows: list[dict[str, Any]] = []
    road_rows: list[dict[str, Any]] = []
    parsed: list[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]] = []
    for row in rows:
        jibun = f.mapping(row, s["address"], **kw)
        road = f.mapping(row, s["road_address"], **kw)
        if jibun is not None:
            jibun_rows.append(jibun)
        if road is not None:
            road_rows.append(road)
        parsed.append((row, jibun, road))
    # 중첩 객체도 null이 아닌 것들끼리 같은 규칙으로 검사한다.
    check_schema_drift(
        jibun_rows, _JIBUN, endpoint=f"{where} documents.address", provider=PROVIDER,
        mode=schema_drift,
    )
    check_schema_drift(
        road_rows, _ROAD, endpoint=f"{where} documents.road_address", provider=PROVIDER,
        mode=schema_drift,
    )
    docs = tuple(
        KakaoAddressDocument(
            address_name=f.text(row, s["address_name"], **kw),
            address_type=f.text(row, s["address_type"], **kw),
            x=f.number(row, s["x"], **kw),
            y=f.number(row, s["y"], **kw),
            address=(
                _parse_jibun(jibun, f"{where} documents.address") if jibun is not None else None
            ),
            road_address=(
                _parse_road(road, f"{where} documents.road_address") if road is not None else None
            ),
            raw=row,
        )
        for row, jibun, road in parsed
    )
    return KakaoAddressPage(meta=meta, documents=docs)


def _parse_coord_meta(
    body: dict[str, Any], *, where: str, mode: SchemaDriftMode
) -> KakaoCoordMeta:
    meta = f.require_object(body, "meta", provider=PROVIDER, where=where)
    check_schema_drift([meta], _COORD_META, endpoint=f"{where} meta", provider=PROVIDER, mode=mode)
    kw = {"provider": PROVIDER, "where": f"{where} meta"}
    return KakaoCoordMeta(total_count=f.integer(meta, _COORD_META["total_count"], **kw))


def _parse_coord_jibun(obj: dict[str, Any], where: str) -> KakaoCoordJibunAddress:
    s = _COORD_JIBUN
    kw = {"provider": PROVIDER, "where": where}
    return KakaoCoordJibunAddress(**{name: f.text(obj, s[name], **kw) for name in s.fields})


def _parse_coord_road(obj: dict[str, Any], where: str) -> KakaoCoordRoadAddress:
    s = _COORD_ROAD
    kw = {"provider": PROVIDER, "where": where}
    return KakaoCoordRoadAddress(**{name: f.text(obj, s[name], **kw) for name in s.fields})


def parse_coord2address_response(
    body: dict[str, Any], *, schema_drift: SchemaDriftMode = "raise"
) -> KakaoCoord2AddressPage:
    where = "kakao:geo/coord2address.json"
    rows = f.require_rows(body, "documents", provider=PROVIDER, where=where)
    meta = _parse_coord_meta(body, where=where, mode=schema_drift)
    check_schema_drift(
        rows, _COORD2ADDR_DOC, endpoint=f"{where} documents", provider=PROVIDER, mode=schema_drift
    )
    s = _COORD2ADDR_DOC
    kw = {"provider": PROVIDER, "where": f"{where} documents"}
    jibun_rows: list[dict[str, Any]] = []
    road_rows: list[dict[str, Any]] = []
    parsed: list[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]] = []
    for row in rows:
        jibun = f.mapping(row, s["address"], **kw)
        road = f.mapping(row, s["road_address"], **kw)
        if jibun is not None:
            jibun_rows.append(jibun)
        if road is not None:
            road_rows.append(road)
        parsed.append((row, jibun, road))
    check_schema_drift(
        jibun_rows,
        _COORD_JIBUN,
        endpoint=f"{where} documents.address",
        provider=PROVIDER,
        mode=schema_drift,
    )
    check_schema_drift(
        road_rows,
        _COORD_ROAD,
        endpoint=f"{where} documents.road_address",
        provider=PROVIDER,
        mode=schema_drift,
    )
    docs = tuple(
        KakaoCoord2AddressDocument(
            road_address=(
                _parse_coord_road(road, f"{where} documents.road_address")
                if road is not None
                else None
            ),
            address=(
                _parse_coord_jibun(jibun, f"{where} documents.address")
                if jibun is not None
                else None
            ),
            raw=row,
        )
        for row, jibun, road in parsed
    )
    return KakaoCoord2AddressPage(meta=meta, documents=docs)


def parse_coord2region_response(
    body: dict[str, Any], *, schema_drift: SchemaDriftMode = "raise"
) -> KakaoCoord2RegionPage:
    where = "kakao:geo/coord2regioncode.json"
    rows = f.require_rows(body, "documents", provider=PROVIDER, where=where)
    meta = _parse_coord_meta(body, where=where, mode=schema_drift)
    check_schema_drift(
        rows, _REGION_DOC, endpoint=f"{where} documents", provider=PROVIDER, mode=schema_drift
    )
    s = _REGION_DOC
    kw = {"provider": PROVIDER, "where": f"{where} documents"}
    docs = tuple(
        KakaoRegionDocument(
            region_type=f.text(row, s["region_type"], **kw),
            code=f.text(row, s["code"], **kw),
            address_name=f.text(row, s["address_name"], **kw),
            region_1depth_name=f.text(row, s["region_1depth_name"], **kw),
            region_2depth_name=f.text(row, s["region_2depth_name"], **kw),
            region_3depth_name=f.text(row, s["region_3depth_name"], **kw),
            region_4depth_name=f.text(row, s["region_4depth_name"], **kw),
            x=f.number(row, s["x"], **kw),
            y=f.number(row, s["y"], **kw),
            raw=row,
        )
        for row in rows
    )
    return KakaoCoord2RegionPage(meta=meta, documents=docs)
