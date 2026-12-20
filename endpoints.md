# Endpoints Reference

라이브러리 메서드와 원천 엔드포인트의 1:1 매핑, 파라미터 제한, 응답 필드 매핑.

> **표기 규약**
> - **R** = 필수, **O** = 선택. 생략한 선택 인자는 요청에 싣지 않는다(원천 기본값).
> - "→ None"은 키가 있고 값이 빈(`""`/null) 경우다. 키가 모든 행에서 없으면 형식 변경 오류다.

## 목차

- [카카오 키워드 검색 (`KakaoLocalClient.search_keyword`)](#카카오-키워드-검색)
- [카카오 카테고리 검색 (`KakaoLocalClient.search_category`)](#카카오-카테고리-검색)
- [카카오 주소 검색 (`KakaoLocalClient.search_address`)](#카카오-주소-검색)
- [카카오 좌표 → 주소 / 행정구역 (`KakaoLocalClient.coord_to_address`, `coord_to_region`)](#카카오-좌표--주소--행정구역)
- [네이버 지역 검색 (`NaverLocalSearchClient.search`)](#네이버-지역-검색)
- [NCP Geocoding / Reverse Geocoding (`NaverCloudGeocodeClient`)](#ncp-geocoding)
- [Google Places (New) & Reverse Geocoding (`GooglePlacesClient`)](#google-text-search)

---

## 카카오 키워드 검색

`GET https://dapi.kakao.com/v2/local/search/keyword.json` · 헤더 `Authorization: KakaoAK {REST API 키}`

| 인자 | 원천 | R/O | 제한 |
|---|---|---|---|
| `query` | `query` | R | |
| `category_group_code` | `category_group_code` | O | MT1, CS2, PK6, OL7, SW8, AT4, AD5, FD6, CE7 … |
| `x`, `y` | `x`, `y` | O | 중심 경도, 위도 |
| `radius` | `radius` | O | 0~20000(m) |
| `rect` | `rect` | O | `"좌x,좌y,우x,우y"` |
| `page` | `page` | O | 1~45 |
| `size` | `size` | O | 1~15 |
| `sort` | `sort` | O | `accuracy` / `distance` |

응답 → `KakaoKeywordPage(meta: KakaoMeta, documents: tuple[KakaoPlace, ...])`

| 원천 | 모델 | 공통 `Place` |
|---|---|---|
| `meta.total_count` / `pageable_count` / `is_end` / `same_name` | `KakaoMeta` | — |
| `id` | `id` | `id` |
| `place_name` | `place_name` | `name` |
| `category_name` | `category_name` | `category` |
| `category_group_code` / `_name` | 같은 이름 | — |
| `phone` | `phone` | `phone` |
| `address_name` | `address_name`(지번) | `jibun_address` |
| `road_address_name` | `road_address_name` | `road_address` |
| `x` / `y` | `x`(경도) / `y`(위도), float | `lon` / `lat` |
| `place_url` | `place_url` | `url` |
| `distance` | `distance`(int m) | — (검사 제외: 중심 없으면 빈 값) |

## 카카오 카테고리 검색

`GET https://dapi.kakao.com/v2/local/search/category.json`

`category_group_code`(필수: `MT1`, `CS2`, `CE7`, `FD6` 등), `x`/`y`, `radius`(0~20000), `rect`, `page`(1~45), `size`(1~15), `sort`(`accuracy`/`distance`).
응답 구조는 키워드 검색과 같은 `KakaoKeywordPage`.

## 카카오 주소 검색

`GET https://dapi.kakao.com/v2/local/search/address.json`

| 인자 | 원천 | R/O | 제한 |
|---|---|---|---|
| `query` | `query` | R | |
| `analyze_type` | `analyze_type` | O | `similar` / `exact` |
| `page` | `page` | O | 1~45 |
| `size` | `size` | O | 1~30 |

응답 → `KakaoAddressPage(meta, documents: tuple[KakaoAddressDocument, ...])`.
문서: `address_name`, `address_type`(REGION/ROAD/REGION_ADDR/ROAD_ADDR), `x`, `y`,
`address: KakaoJibunAddress | None`(지번: 행정구역·`h_code`·`b_code`·`mountain_yn`·본번/부번),
`road_address: KakaoRoadAddress | None`(도로명: `road_name`·건물번호·`building_name`·`zone_no`).
`to_geocode_result()`: `address`=`address_name`, `road_address`=`road_address.address_name`,
`jibun_address`=`address.address_name`.

## 카카오 좌표 → 주소 / 행정구역

- `GET https://dapi.kakao.com/v2/local/geo/coord2address.json` (`coord_to_address(x, y, *, input_coord=None)`)
  → `KakaoCoord2AddressPage(meta: KakaoCoordMeta, documents: tuple[KakaoCoord2AddressDocument, ...])`.
  `to_reverse_geocode_result()` 및 통합 `reverse_geocode(lon, lat)` 지원.
- `GET https://dapi.kakao.com/v2/local/geo/coord2regioncode.json` (`coord_to_region(x, y, *, input_coord=None, output_coord=None)`)
  → `KakaoCoord2RegionPage(meta: KakaoCoordMeta, documents: tuple[KakaoRegionDocument, ...])` (`region_type`: `B` 법정동 / `H` 행정동).

## 네이버 지역 검색

`GET https://openapi.naver.com/v1/search/local.json` · 헤더 `X-Naver-Client-Id`, `X-Naver-Client-Secret`

| 인자 | 원천 | R/O | 제한 |
|---|---|---|---|
| `query` | `query` | R | |
| `display` | `display` | O | 1~5 |
| `start` | `start` | O | 1만 |
| `sort` | `sort` | O | `random` / `comment` |

응답 → `NaverLocalPage(last_build_date, total, start, display, items)`

| 원천 | 모델 | 공통 `Place` |
|---|---|---|
| `title` | `title`(원문) / `name`(태그 제거·엔터티 해제) | `name` |
| `link` | `link` | `url` |
| `category` | `category` | `category` |
| `description` | `description` | — |
| `telephone` | `telephone` | `phone` |
| `address` | `address`(지번) | `jibun_address` |
| `roadAddress` | `road_address` | `road_address` |
| `mapx` / `mapy` | `mapx`/`mapy`(원값), `lon`/`lat`, `coord_system` | `lon` / `lat` |

`id`는 None(원천이 안정 ID를 주지 않음). 원천은 문자열을 HTML로 보낸다 — `title`·`description`·`category`·`address`·`roadAddress`는
`<b>` 태그를 지우고 HTML 엔터티를 푼 값으로 읽는다(`title` 원문은 모델 `title`, 전부 `raw`에). `mapx`/`mapy`가 `0`/`0`이면 좌표 없음,
형식 불일치·한국 범위 밖이면 파싱 오류. 오류 코드 `010`(한도)·`012`(속도)는 `PlacesApiRateLimitError`.

## NCP Geocoding

`GET https://naveropenapi.apigw.ntruss.com/map-geocode/v2/geocode`
(신규 Maps Application은 `base_url=MAPS_GEOCODE_BASE_URL` → `maps.apigw.ntruss.com`)
· 헤더 `X-NCP-APIGW-API-KEY-ID`, `X-NCP-APIGW-API-KEY`

| 인자 | 원천 | R/O | 제한 |
|---|---|---|---|
| `query` | `query` | R | |
| `coordinate` | `coordinate` | O | `(경도, 위도)` → `"lon,lat"` |
| `filter` | `filter` | O | `HCODE@...;BCODE@...` |
| `language` | `language` | O | `kor` / `eng` |
| `page` | `page` | O | 1~10000 |
| `count` | `count` | O | 1~100 |

응답 → `NaverGeocodePage(status, total_count, page, count, addresses, error_message)`.
주소: `roadAddress`→`road_address`, `jibunAddress`→`jibun_address`, `englishAddress`→`english_address`,
`addressElements`→`address_elements`, `x`/`y`(WGS84), `distance`(검사 제외).
HTTP 200이어도 `status`가 `INVALID_REQUEST`면 `PlacesApiBadRequestError`, `SYSTEM_ERROR`면 `PlacesApiServerError`(재시도 대상).

- **NCP Reverse Geocoding** (`reverse_geocode_page(lon, lat, *, orders=None)` / 통합 `reverse_geocode(lon, lat)`):
  `GET /map-reversegeocode/v2/gc` (`coords="lon,lat"`, `output="json"`, `orders`).
  `status.code` 0은 성공, 3은 빈 결과, 그 외는 오류. 응답 → `NaverReverseGeocodePage`.

## Google Text Search

`POST https://places.googleapis.com/v1/places:searchText` · 헤더 `X-Goog-Api-Key`, `X-Goog-FieldMask`

| 인자 | 원천 | R/O | 제한 |
|---|---|---|---|
| `text_query` | `textQuery` | R | |
| `field_mask` | 헤더 | O | 기본 `DEFAULT_FIELD_MASK`(Pro SKU). `nextPageToken`을 원하면 mask에 넣는다 |
| `language_code` | `languageCode` | O | |
| `region_code` | `regionCode` | O | |
| `page_size` | `pageSize` | O | 1~20 (`maxResultCount`는 원천에서 폐기 예정) |
| `page_token` | `pageToken` | O | |
| `included_type` | `includedType` | O | |
| `location_bias` / `location_restriction` | 같은 이름 | O | 원천 구조 그대로 |
| `extra_body` | 그 밖 요청 필드 | O | `rankPreference`, `openNow`, `minRating` … |

응답 → `GoogleTextSearchPage(places, next_page_token)`. 결과 0건이면 원천이 `{}`를 준다 → 빈 목록.

| 원천 | 모델 | 공통 `Place` |
|---|---|---|
| `id` | `id` | `id` |
| `displayName.text` / `.languageCode` | `display_name` / `display_name_language` | `name` |
| `formattedAddress` | `formatted_address` | `formatted_address` |
| `shortFormattedAddress` | `short_formatted_address` | — |
| `location.latitude` / `.longitude` | `latitude` / `longitude` | `lat` / `lon` |
| `primaryType`, `types` | 같은 이름 | — |
| `primaryTypeDisplayName.text` | `primary_type_display_name` | `category` |
| `nationalPhoneNumber` / `internationalPhoneNumber` | 같은 이름 | `phone`(national) |
| `websiteUri` / `googleMapsUri` | 같은 이름 | `url`(website) |

오류 본문 `error.status`는 `code`로, `error.message`와 `details[].reason`은 메시지로 싣는다.
`RESOURCE_EXHAUSTED`/429는 `PlacesApiRateLimitError`.

- **Google Nearby Search** (`search_nearby(latitude, longitude, radius, ...)`):
  `POST /v1/places:searchNearby` (위치 인자 순서 `(latitude, longitude, radius)` 주의; `latitude` -90~90, `longitude` -180~180, `radius` (0, 50000]m, `max_result_count` 1~20, `included_types`/`excluded_types`/`included_primary_types`/`excluded_primary_types`는 문자열이 아닌 시퀀스, `rank_preference`는 `"POPULARITY"`/`"DISTANCE"`) → `GoogleNearbySearchPage`.
- **Google Place Details** (`get_place(place_id, *, field_mask=DEFAULT_PLACE_DETAIL_FIELD_MASK, language_code=None, region_code=None)`):
  `GET /v1/places/{place_id}` → `GooglePlace` (`places/` 접두사는 자동 제거, `[A-Za-z0-9_-]+` 허용 목록으로 검증).
- **Google Reverse Geocoding** (`reverse_geocode_page(lon, lat, *, language=None, result_type=None, location_type=None)` / 통합 `reverse_geocode(lon, lat, *, language="ko")`):
  `GET https://maps.googleapis.com/maps/api/geocode/json` (`httpx.Auth`가 요청 직전에 `key` 쿼리를 붙이고 오류·`url`에서 마스킹; `REQUEST_DENIED`→`PlacesApiAuthError`, `OVER_QUERY_LIMIT`/`OVER_DAILY_LIMIT`→`PlacesApiRateLimitError`, `UNKNOWN_ERROR`→`PlacesApiServerError`) → `GoogleGeocodePage`.
