"""카카오 로컬 API — 키워드 장소 검색, 주소 검색.

- 인증: ``Authorization: KakaoAK {REST API 키}`` 헤더.
- 좌표: 응답 ``x``=경도, ``y``=위도(WGS84, 문자열). 이 라이브러리는 실수로 바꾼다.
- 페이지: 키워드 검색 ``page`` 1~45, ``size`` 1~15. 주소 검색 ``page`` 1~45, ``size`` 1~30.
  ``meta.pageable_count``(최대 45쪽 분량)가 ``total_count``보다 작을 수 있다 — 전체를 다 볼 수
  없다는 뜻이니 소비자가 ``is_end``와 함께 판단한다.
"""

from __future__ import annotations

from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from . import _fields as f
from ._drift import RowSchema, SchemaDriftMode, check_schema_drift, validate_schema_drift_mode
from ._http import HttpTransport, require_key
from .exceptions import PlacesApiInvalidParameterError
from .models import GeocodeResult, Place

PROVIDER = "kakao"
DEFAULT_BASE_URL = "https://dapi.kakao.com"
KEYWORD_PATH = "/v2/local/search/keyword.json"
ADDRESS_PATH = "/v2/local/search/address.json"

KakaoSort = Literal["accuracy", "distance"]
KakaoAnalyzeType = Literal["similar", "exact"]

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
    if value is not None and not (low <= value <= high):
        raise PlacesApiInvalidParameterError(
            f"{name} must be between {low} and {high}, got {value}", provider=PROVIDER
        )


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
        self._key = require_key(rest_api_key, name="rest_api_key", provider=PROVIDER)
        self.schema_drift = validate_schema_drift_mode(schema_drift)
        self._base_url = base_url.rstrip("/")
        self._http = HttpTransport(
            provider=PROVIDER,
            secrets=(self._key,),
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

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"KakaoAK {self._key}"}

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
            "GET", self._base_url + KEYWORD_PATH, headers=self._headers, params=params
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
            "GET", self._base_url + ADDRESS_PATH, headers=self._headers, params=params
        )
        return parse_address_response(body, schema_drift=self.schema_drift)

    async def search_places(self, query: str, *, limit: int = 15) -> list[Place]:
        """통합 계층: 키워드 검색 첫 페이지를 :class:`~placesapi.Place`로."""
        page = await self.search_keyword(query, size=limit)
        return [doc.to_place() for doc in page.documents]

    async def geocode(self, query: str, *, limit: int = 10) -> list[GeocodeResult]:
        """통합 계층: 주소 검색 첫 페이지를 :class:`~placesapi.GeocodeResult`로."""
        page = await self.search_address(query, size=limit)
        return [doc.to_geocode_result() for doc in page.documents]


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


def parse_keyword_response(
    body: dict[str, Any], *, schema_drift: SchemaDriftMode = "raise"
) -> KakaoKeywordPage:
    where = "kakao:search/keyword.json"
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
