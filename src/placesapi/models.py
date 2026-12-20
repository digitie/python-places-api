"""provider를 가로지르는 공통 모델(얇은 통합 계층).

각 provider 응답 모델(:mod:`placesapi.kakao`, :mod:`placesapi.naver`, :mod:`placesapi.google`)은
``to_place()``/``to_geocode_result()``/``to_reverse_geocode_result()``로 이 모델을 만든다.
공통 모델은 provider 차이를 숨기지 않는다 — 원문 행은 ``raw``에, provider 고유 값은 provider
모델에 그대로 있다.

provider별로 의미가 다른 칸:

- ``id``: 카카오 장소 ID, 구글 place ID. 네이버 지역 검색은 안정적인 장소 ID를 주지 않아 None.
- ``road_address``/``jibun_address``: 카카오·네이버는 도로명·지번을 나눠 준다. 구글은 나누지
  않은 ``formatted_address``만 준다(둘 다 None).
- ``name``: 네이버 지역 검색 제목의 ``<b>`` 강조 태그와 HTML 엔터티를 푼 값. 원문은
  ``NaverLocalItem.title``/``raw["title"]``에 남는다.
- ``lon``/``lat``: 모두 WGS84 도. 네이버 ``mapx``/``mapy``는 :mod:`placesapi.coords`로 변환한다.
  :class:`ReverseGeocodeResult`에서는 카카오·NCP가 응답에 좌표를 돌려주지 않아 요청 좌표를
  그대로 싣고, 구글은 매칭된 ``geometry.location`` 좌표를 싣는다.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Provider = Literal["kakao", "naver", "google"]
GeocodeProvider = Literal["kakao", "naver_cloud"]
ReverseGeocodeProvider = Literal["kakao", "naver_cloud", "google"]


class Place(BaseModel):
    """장소 검색 결과 한 건(provider 공통)."""

    model_config = ConfigDict(frozen=True)

    provider: Provider
    id: str | None = Field(description="provider 장소 ID. 네이버 지역 검색은 None.")
    name: str | None
    road_address: str | None = None
    jibun_address: str | None = None
    formatted_address: str | None = Field(
        default=None, description="도로명/지번으로 나뉘지 않은 주소(구글)."
    )
    lon: float | None = Field(default=None, description="WGS84 경도")
    lat: float | None = Field(default=None, description="WGS84 위도")
    category: str | None = None
    phone: str | None = None
    url: str | None = None
    raw: dict[str, Any] = Field(default_factory=dict, repr=False)


class GeocodeResult(BaseModel):
    """주소 → 좌표 결과 한 건(provider 공통)."""

    model_config = ConfigDict(frozen=True)

    provider: GeocodeProvider
    address: str | None = Field(description="원천이 대표로 준 주소 문자열")
    road_address: str | None = None
    jibun_address: str | None = None
    lon: float | None = Field(default=None, description="WGS84 경도")
    lat: float | None = Field(default=None, description="WGS84 위도")
    raw: dict[str, Any] = Field(default_factory=dict, repr=False)


class ReverseGeocodeResult(BaseModel):
    """좌표 → 주소 결과 한 건(provider 공통)."""

    model_config = ConfigDict(frozen=True)

    provider: ReverseGeocodeProvider
    address: str | None = Field(description="원천이 대표로 준 주소 문자열")
    road_address: str | None = None
    jibun_address: str | None = None
    formatted_address: str | None = Field(
        default=None, description="도로명/지번으로 나뉘지 않은 주소(구글)."
    )
    region_1depth: str | None = Field(default=None, description="시/도")
    region_2depth: str | None = Field(default=None, description="시/군/구")
    region_3depth: str | None = Field(default=None, description="읍/면/동")
    lon: float | None = Field(default=None, description="WGS84 경도")
    lat: float | None = Field(default=None, description="WGS84 위도")
    raw: dict[str, Any] = Field(default_factory=dict, repr=False)
