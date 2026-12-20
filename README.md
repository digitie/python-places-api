# python-places-api

![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)
![GPL-3.0-or-later 라이선스](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg)
![Ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)

카카오·네이버·구글의 **장소 검색과 지오코딩**을 한 방식으로 쓰는 비공식 비동기 Python 클라이언트입니다.
배포 이름은 `python-places-api`, import 이름은 `placesapi`입니다.

- provider별 타입 클라이언트 — 원천의 파라미터·페이지 제한·고유 필드를 숨기지 않습니다.
- 얇은 통합 계층 — `Place`·`GeocodeResult`·`ReverseGeocodeResult` 공통 모델(좌표는 모두 WGS84).
- 엄격한 파싱과 **형식 변경(schema drift) 감지** — 원천이 필드 이름을 바꾸면 조용히 None이 되지 않고 실패합니다.
- 타입 예외 — 인증·한도(`Retry-After`)·잘못된 요청·서버·파싱·네트워크를 구분합니다. 키는 메시지에서 지웁니다.

| 문서 | 내용 |
|---|---|
| [endpoints.md](endpoints.md) | 엔드포인트별 파라미터·제한·응답 필드 매핑 |
| [AGENTS.md](AGENTS.md) | 작업 규칙 |
| [CHANGELOG.md](CHANGELOG.md) | 변경 이력 |

## 설치

```bash
pip install "python-places-api @ git+https://github.com/digitie/python-places-api@<커밋>"
```

의존성은 `httpx`, `pydantic` v2뿐입니다(좌표 변환에 pyproj가 필요 없습니다).

## 지원 범위

| provider | 클라이언트 | 메서드 | 원천 |
|---|---|---|---|
| 카카오 로컬 | `KakaoLocalClient(rest_api_key)` | `search_keyword()`, `search_category()`, `search_address()`, `coord_to_address()`, `coord_to_region()` | `dapi.kakao.com/v2/local/{search,geo}/*.json` |
| 네이버 검색(지역) | `NaverLocalSearchClient(client_id, client_secret)` | `search()` | `openapi.naver.com/v1/search/local.json` |
| 네이버 클라우드 Maps | `NaverCloudGeocodeClient(key_id, key)` | `geocode_page()`, `reverse_geocode_page()` | `naveropenapi.apigw.ntruss.com/map-{geocode,reversegeocode}/v2/*` |
| Google Places (New) | `GooglePlacesClient(api_key)` | `text_search()`, `search_nearby()`, `get_place()`, `reverse_geocode_page()` | `places.googleapis.com/v1/places*`, `maps.googleapis.com/maps/api/geocode/json` |

공통 역지오코딩 프로토콜 `ReverseGeocoder.reverse_geocode(lon, lat) -> list[ReverseGeocodeResult]`는 `KakaoLocalClient`·`NaverCloudGeocodeClient`·`GooglePlacesClient`가 모두 구현합니다.

## 사용 예

```python
import asyncio
from placesapi import KakaoLocalClient, NaverLocalSearchClient, GooglePlacesClient

async def main() -> None:
    async with KakaoLocalClient("카카오 REST API 키") as kakao:
        page = await kakao.search_keyword("감천문화마을", size=5)
        print(page.meta.total_count, page.meta.is_end)
        for doc in page.documents:
            print(doc.place_name, doc.x, doc.y, doc.category_group_code)

    # 통합 계층: 어느 provider든 list[Place]
    async with NaverLocalSearchClient("client id", "client secret") as naver:
        for place in await naver.search_places("감천문화마을"):
            print(place.provider, place.name, place.lon, place.lat, place.road_address)

    async with GooglePlacesClient("API 키") as google:
        page = await google.text_search(
            "감천문화마을",
            field_mask=["places.id", "places.displayName", "places.location"],
            language_code="ko",
            page_size=5,
        )

asyncio.run(main())
```

`http_client=`로 `httpx.AsyncClient`를 주면 그 클라이언트를 쓰고 닫지 않습니다(연결 풀 공유, 시험의
`httpx.MockTransport`). `timeout=`을 생략하면 주입한 클라이언트의 timeout을, 직접 만들 때는 10초를 씁니다.

## 공통 모델

| 필드 | `Place` | 비고 |
|---|---|---|
| `provider` | `"kakao"` / `"naver"` / `"google"` | |
| `id` | 카카오 장소 ID, 구글 place ID | **네이버 지역 검색은 None**(안정 ID 없음) |
| `name` | 장소 이름 | 네이버는 `<b>` 태그를 지우고 HTML 엔터티를 푼 값. 원문은 `NaverLocalItem.title` |
| | | 네이버 분류·설명·주소(지번·도로명)도 같은 규칙으로 엔터티를 풉니다(원문은 `raw`) |
| `road_address` / `jibun_address` | 카카오·네이버 | 구글은 나뉜 주소가 없어 None |
| `formatted_address` | 구글 | |
| `lon` / `lat` | WGS84 도 | 네이버 `mapx`/`mapy`는 변환(아래) |
| `category`, `phone`, `url` | | 네이버 `telephone`은 원천이 비워 보내 대개 None |
| `raw` | 원문 행 | |

`GeocodeResult`는 `provider`(`"kakao"`/`"naver_cloud"`), `address`, `road_address`, `jibun_address`, `lon`, `lat`, `raw`.
`ReverseGeocodeResult`는 `provider`(`"kakao"`/`"naver_cloud"`/`"google"`), `address`, `road_address`, `jibun_address`,
`formatted_address`(구글), `region_1depth`/`region_2depth`/`region_3depth`, `lon`, `lat`, `raw`(카카오·NCP는 요청 좌표를
그대로 싣고, 구글은 매칭된 `geometry.location` 좌표를 싣습니다).
provider 고유 값(카카오 `category_group_code`·`b_code`, 네이버 `coord_system`·`address_elements`, 구글 `types` 등)은
provider 모델에 그대로 있습니다.

## provider 차이(숨기지 않는 것)

| | 카카오 키워드 | 카카오 주소 | 네이버 지역 | NCP Geocoding | 구글 Text Search |
|---|---|---|---|---|---|
| 한 번에 | `size` 1~15 | `size` 1~30 | `display` 1~**5** | `count` 1~100 | `pageSize` 1~20 |
| 다음 쪽 | `page` 1~45 | `page` 1~45 | 없음(`start`=1만) | `page` | `nextPageToken` |
| 장소 ID | 있음 | — | **없음** | — | 있음 |
| 좌표 | WGS84 문자열 | WGS84 문자열 | WGS84×10^7 정수(이전 KATEC) | WGS84 문자열 | WGS84 숫자 |
| 빈 값 | `""` | `""`, 객체 null | `""` | `""` | **키 자체를 뺌** |

범위 밖 인자는 호출 전에 `PlacesApiInvalidParameterError`로 막습니다.

## 네이버 `mapx`/`mapy` 좌표 변환

네이버 지역 검색 좌표는 2023-08 개편 뒤 **WGS84×10^7 정수**(`mapx="1290104393"` → 129.0104393), 그 전에는
**KATEC(TM128) 미터**(`mapx="309913"`)였습니다. 한국 범위의 KATEC 값은 1e6 미만이라 크기로 구분합니다.

- WGS84×10^7: `mapx / 1e7` 한 번의 나눗셈(원천 정밀도 10^-7도 유지).
- KATEC: Bessel 타원체 횡축 메르카토르 역변환 + 3-변수 지심 평행이동(`towgs84=-146.43,507.89,681.46`).
  같은 정의의 pyproj 결과와 한국 전역에서 최대 6.3e-9도(1mm 미만) 차이(`tests/test_coords.py`).
- 어느 쪽으로 읽었는지는 `NaverLocalItem.coord_system`(`"wgs84_e7"`/`"katec"`)에 남습니다.
- `0`/`0`은 좌표 없음(None)입니다. 두 값이 다른 형식을 가리키거나, 변환 결과가 대략의 한국 범위(경도 124~132,
  위도 33~39.5) 밖이면 `PlacesApiParseError` — 조용히 엉뚱한 좌표를 내지 않습니다.

## 오류

```
PlacesApiError
├── PlacesApiConfigError            키 없음
├── PlacesApiAuthError              401/403
├── PlacesApiRateLimitError         429·원천 한도 코드(.retry_after)
├── PlacesApiBadRequestError        400 등 / 200 본문 오류(NCP status)
│   └── PlacesApiInvalidParameterError   로컬 검증
├── PlacesApiServerError            5xx / NCP SYSTEM_ERROR
├── PlacesApiParseError             JSON 아님·envelope 불일치·숫자 변환 실패
│   └── PlacesApiSchemaDriftError   형식 변경
└── PlacesApiNetworkError
    ├── PlacesApiTimeoutError
    └── PlacesApiConnectionError
```

모든 예외는 `provider`, `code`(원천 오류 코드), `http_status`, `retry_after`를 가집니다. `TRANSIENT_ERRORS`는
잠시 뒤 다시 부를 만한 예외 튜플입니다. 재시도는 기본 꺼짐(`max_retries=0`) — 호출 수가 과금·쿼터라
소비자가 정합니다. 켜면 한도·5xx·네트워크 오류만 지수 대기로 다시 부르고 `Retry-After`를 따릅니다.

기본은 키를 헤더로만 보내고(URL에 없음), 레거시 쿼리 인증이 필요한 Google Maps Geocoding v3도
`httpx.Auth`가 요청 직전에만 `key` 쿼리를 붙입니다. 오류 메시지·`code`·`url`에서 원문 및
percent-encoded 키 문자열을 `<REDACTED>`로 바꿉니다. 클라이언트 `repr`에도 키가 없습니다.
키 인증 객체가 요청 직전에 붙이므로 라이브러리 frame의 지역 변수에 평문 키 dict·tuple이 없고
(오류 수집기가 traceback 지역 변수를 repr해도 안전), HTTP 200 본문 오류도 본문 지역 변수를 지우고
올립니다. 타입 예외는 `__context__`/`__cause__`가 None이라 httpx 예외(요청 헤더/URL을 품은 `.request`)가
예외 사슬로 새지 않습니다. 모든 예외는 pickle됩니다(다중 프로세스 작업자).

## 형식 변경 감지

키가 **있고 값이 빈 것**(`""`, null)은 정상 결측(None)입니다. 키가 **응답의 모든 행에서 없으면** 원천이 필드
이름을 바꾼 것으로 보고 `PlacesApiSchemaDriftError`(`PlacesApiParseError` 하위)를 냅니다. 일부 행에서만 없는
것은 희소 필드라 정상이고, 행이 0개인 응답은 검사하지 않습니다. 오류에는 엔드포인트, 사라진 필드와 alias,
처음 보는 키(최대 20개)를 싣고 값은 싣지 않습니다. 새 키가 생긴 것만으로는 실패하지 않습니다.

- 카카오: 문서·`meta`·주소 검색의 중첩 `address`/`road_address`까지 검사합니다. `distance`(중심 좌표를 줄 때만),
  `same_name`(지역명 인식 시만)은 뺍니다.
- 네이버: envelope(`total`/`start`/`display`)과 항목, NCP `meta`·`addresses`. NCP `distance`는 뺍니다.
- 구글: 원천이 빈 필드를 통째로 빼므로 **요청 field mask에 든** `id`·`displayName`·`formattedAddress`·`location`만
  검사합니다.

기본은 실패(`schema_drift="raise"`). 클라이언트 인자 `schema_drift="warn"`이면
`PlacesApiSchemaDriftWarning` 경고만 내고 결과를 돌려줍니다. 모든 형식 변경은 logger `placesapi`에도
매번 WARNING으로 남습니다(키 이름만).

### 검증 상태(실응답 확인)

실키 live 시험이 통과한 표만 **검증**입니다. 파서가 `raise` 모드로 검사하므로 통과는 선언한 키가 실제
응답에 모두 왔다는 뜻입니다. **미검증** 표는 원천 문서로만 아는 키라, 키가 사라져도 모드와 무관하게
경고·로그만 냅니다(예외 메시지·`unverified_fields`에는 `[미검증]`으로 표시).

| 엔드포인트 | 상태 | 근거 |
|---|---|---|
| 카카오 키워드 검색(문서·meta) | 검증 | 2026-12-02 / 2026-12-20 live |
| 카카오 카테고리 검색(문서·meta) | 검증 | 2026-12-20 live |
| 카카오 주소 검색(문서·meta·중첩 주소) | 검증 | 2026-12-02 / 2026-12-20 live |
| 카카오 좌표 → 주소(문서·meta·중첩 주소) | 검증 | 2026-12-20 live |
| 카카오 좌표 → 행정구역(문서·meta) | 검증 | 2026-12-20 live |
| 네이버 지역 검색(envelope·항목) | 검증 | 2026-12-02 / 2026-12-20 live — `mapx`/`mapy`는 `wgs84_e7` 형식 확인 |
| 구글 Text Search(기본 mask 핵심 필드) | 검증 | 2026-12-02 / 2026-12-20 live |
| 구글 Nearby Search(기본 mask 핵심 필드) | 검증 | 2026-12-20 live |
| 구글 Place Details(기본 mask 핵심 필드) | 검증 | 2026-12-20 live |
| 구글 Reverse Geocoding(결과·geometry·location) | 검증 | 2026-12-20 live |
| NCP Geocoding(meta·주소) | **미검증** | live에서 키가 401 errorCode 200이라 실응답을 뜨지 못함. live 시험은 이 응답이면 건너뜀 |
| NCP Reverse Geocoding(결과·region·land) | **미검증** | 같은 이유로 실응답을 뜨지 못함. live 시험은 401/403이면 건너뜀 |

## 이용 약관 메모

- Google Places 결과를 구글 지도가 아닌 지도에 표시하는 데는 제한이 있습니다.
- 네이버 검색 API·NCP Maps 결과의 저장·캐시 제한, 카카오 로컬 API의 최신성 유지 의무는 소비자 책임입니다.

## 개발

```bash
uv run --extra dev python -m pytest -q          # 네트워크 없는 시험
uv run --extra dev python -m ruff check .
uv run --extra dev python -m mypy src/placesapi
```

실제 원천 시험은 opt-in입니다(키를 출력하지 않고, 값이 아니라 키 존재·형식을 봅니다).

```bash
PLACES_API_LIVE=1 KAKAO_REST_API_KEY=... uv run --extra dev python -m pytest -m live
```

| provider | 환경 변수 |
|---|---|
| 카카오 | `KAKAO_REST_API_KEY` |
| 네이버 지역 검색 | `NAVER_SEARCH_CLIENT_ID`, `NAVER_SEARCH_CLIENT_SECRET` |
| NCP Geocoding | `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET` |
| 구글 | `GOOGLE_PLACES_API_KEY` |

키가 없는 provider는 건너뜁니다.

## 라이선스

GPL-3.0-or-later
