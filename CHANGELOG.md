# 변경 기록

이 프로젝트의 주요 변경 사항을 기록한다.

## Unreleased

- Python 기준을 3.12로 올렸다(`requires-python >=3.12`). 쓰는 앱이 모두 3.12다. CI도 3.12 하나로 돌린다. 공개 API와 해석 결과는 그대로다.

### 추가

- 공통 역지오코딩 모델 `ReverseGeocodeResult`와 `ReverseGeocoder` 프로토콜(`reverse_geocode(lon, lat)`).
- 카카오 로컬 확장: `search_category()`(`/v2/local/search/category.json`), `coord_to_address()`(`/v2/local/geo/coord2address.json`), `coord_to_region()`(`/v2/local/geo/coord2regioncode.json`), 통합 `reverse_geocode()`.
- Google Places (New) / Geocoding 확장: `search_nearby()`(`places:searchNearby`), `get_place()`(`places/{place_id}`), `reverse_geocode_page()` 및 통합 `reverse_geocode()`(`_SecretQueryAuth` 쿼리 인증 + 엄격 마스킹), 루트 별칭 `GOOGLE_GEOCODE_BASE_URL`.
- NCP Maps 확장: `NaverCloudGeocodeClient.reverse_geocode_page()`(`/map-reversegeocode/v2/gc`) 및 통합 `reverse_geocode()`.

### 수정

- Google Maps Geocoding v3(`reverse_geocode_page`)가 레거시 엔드포인트 요구사항에 맞게 `_SecretQueryAuth`로 `key` 쿼리를 주입하도록 수정(헤더 단독 인증 시 `REQUEST_DENIED` 해결).
- HTTP 200 본문 오류 검사(`_check_geocode_status`, `_check_reverse_geocode_status`)를 `HttpTransport.request_json` 내부 보호 경로로 옮겨 traceback 지역 변수 키 노출을 차단하고 `exc.url`을 채움.
- `redact()`가 원문뿐 아니라 percent-encoded 키 문자열도 마스킹하도록 보강.
- `GooglePlacesClient.get_place()`의 `place_id` 검증을 `[A-Za-z0-9_-]+` 허용 목록으로 강화하여 쿼리/프래그먼트/경로 주입 차단.
- 모든 좌표·정수·반경 파라미터에 유한성(`NaN`/`Inf`), WGS84 범위, `bool` 거부 검증 추가; `search_nearby` 타입 목록 인자에 `str` 전달 거부.
- Google Geocoding `REQUEST_DENIED`→`PlacesApiAuthError`, `OVER_DAILY_LIMIT`→`PlacesApiRateLimitError`, 비-2xx Geocoding 오류 본문 파싱, `status=="OK"`/`code==0`에서 `results` 누락 시 `PlacesApiParseError` 발생 및 중첩 스키마 검사 추가.
- 카카오 `coord2address`의 `region_1depth`/`2depth`/`3depth` 필드별 폴백, 구글 `address_components` 행정구역 추출, NCP `roadaddr` 포맷 및 산번지(`land.type=="2"`) `산` 접두사 지원.
- 2026-12-20 실키 live E2E 검증 통과에 따라 카카오 `coord2address`/`coord2regioncode` 및 구글 `reverse_geocode` 스키마를 `verified=True`로 승격.
- `parse_retry_after()`가 비유한(`nan`/`inf`) 문자열을 거부하고 타임존 없는 HTTP-date를 UTC로 해석하도록 수정.
- `HttpTransport._once()`의 `PlacesApiTimeoutError`/`PlacesApiConnectionError`에도 `url` 속성(키 마스킹)을 채움.
- `NaverCloudGeocodeClient.geocode_page()`의 HTTP 200 `SYSTEM_ERROR`가 `HttpTransport`의 `max_retries` 재시도 루프를 타도록 수정.
- Google `parse_text_search_response()`가 부분 `location` 필드 마스크(`places.location.latitude` 등)를 허용하도록 수정.

### 적대 리뷰 반영

- 키 노출 경로 차단: 키 헤더는 `httpx.Auth`(값 없는 repr)가 요청 직전에 붙인다 — 라이브러리 frame 지역 변수에 평문 헤더
  dict가 없다. 네트워크·상태 오류는 `except` 밖에서 올려 `__context__`/`__cause__`가 None(httpx 예외의 `.request` 헤더가
  사슬로 새지 않음). 오류 본문을 담은 지역 변수도 올리기 전에 지운다. 시험: `repr(e)`·`e.__context__`·라이브러리 traceback
  frame 지역 변수 어디에도 키가 없다.
- 모든 `PlacesApi*` 예외가 pickle된다(`PlacesApiSchemaDriftError` 키워드 인자 기본값).
- 네이버 좌표: `0`/`0`은 좌표 없음, 두 값의 형식이 다르면 파싱 오류, 변환 결과가 한국 범위(경도 124~132, 위도 33~39.5)
  밖이면 파싱 오류. `naver_mapxy_to_wgs84`는 좌표 없음에 None을 돌려준다.
- 네이버 지역 검색 분류·설명·지번·도로명 주소도 제목과 같이 `<b>` 제거·HTML 엔터티 해제(원문은 `raw`).

### 실응답 검증과 미검증 표

- 2026-12-02 n150에서 실키 live 시험(`pytest -m live`, `1d74562`): 카카오 키워드·주소, 네이버 지역 검색, 구글 Text Search
  4건 통과 → 그 표들을 **검증**으로 둔다. 네이버 지역 검색 `mapx`/`mapy`가 현재 `wgs84_e7` 형식임을 확인했다.
- NCP Geocoding은 쓸 수 있는 키가 401 errorCode 200("Authentication information are missing", 두 도메인 모두)이라
  실응답을 뜨지 못했다. 표를 **미검증**(`RowSchema(verified=False)`)으로 둔다 — 키가 사라져도 `raise` 모드에서 경고만 낸다.
  live 시험은 이 응답이면 실패 대신 이유를 달고 건너뛴다.
- `RowSchema.verified`/`unverified`, `PlacesApiSchemaDriftError.unverified_fields`, 형식 변경마다 logger `placesapi` WARNING
  (형제 라이브러리와 같은 방식).

## 0.1.0 - 2026-12-02

첫 구현. kor-travel-transport(카카오 키워드)와 kor-travel-concierge(카카오·네이버·구글 장소 검색, 카카오·NCP
지오코딩)에 흩어져 있던 직접 httpx 호출과 파싱을 한 라이브러리로 모은다.

### 추가

- `KakaoLocalClient` — 키워드 검색, 주소 검색. `NaverLocalSearchClient` — 지역 검색.
  `NaverCloudGeocodeClient` — Maps Geocoding(기존·신규 Maps 도메인). `GooglePlacesClient` — Text Search(New), field mask 지정.
- 통합 계층: `Place`·`GeocodeResult` 모델, provider 모델의 `to_place()`/`to_geocode_result()`,
  `PlaceSearcher`/`Geocoder` 프로토콜(`search_places()`/`geocode()`).
- 네이버 `mapx`/`mapy` 변환: WGS84×10^7(현재)과 KATEC(이전)을 크기로 구분, KATEC은 pyproj 없이 변환
  (pyproj 대조 최대 6.3e-9도).
- 네이버 제목의 `<b>` 태그 제거와 HTML 엔터티 해제(`name`), 원문은 `title`에 보존.
- 타입 예외 계층(`PlacesApi*`), `Retry-After` 반영 한도 예외, 키 마스킹, 로컬 파라미터 범위 검사.
- 재시도는 기본 꺼짐(`max_retries=0`), 켜면 한도·5xx·네트워크 오류만.

### 형식 변경 감지

키가 있고 값이 빈 것은 None, 키가 응답의 모든 행에서 없으면 `PlacesApiSchemaDriftError`
(`PlacesApiParseError` 하위)를 낸다. 일부 행에서만 없는 것은 희소 필드라 정상이다. 카카오 문서·meta·중첩 주소,
네이버 envelope·항목, NCP meta·주소, 구글 장소(요청 field mask에 든 핵심 필드만)를 검사한다.
`schema_drift="warn"`이면 경고만 낸다. envelope 구조가 다르거나(`documents`가 배열이 아님 등) NCP 본문
`status`가 `OK`가 아니면 빈 결과로 삼키지 않고 오류를 낸다.
