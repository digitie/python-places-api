# 시험 표본(fixtures)

각 파일은 원천 응답의 **키 집합과 값 형식**을 그대로 따른다. 값의 출처:

| 파일 | 출처 |
|---|---|
| `kakao_keyword.json` | 카카오 개발자 문서 키워드 검색 응답 예시 + kor-travel-concierge `tests/test_place_search.py`·`test_etl_geocoding.py` 표본 값 |
| `kakao_address.json` | 카카오 개발자 문서 주소 검색 응답 예시의 키 집합 + concierge `test_etl_geocoding.py` 표본 값 |
| `naver_local.json` | concierge `test_place_search.py` 표본(현재 형식 `mapx`/`mapy` = WGS84×10^7) + 엔터티가 섞인 제목 1건 |
| `naver_local_katec.json` | 2023-08 이전 형식(KATEC `mapx`/`mapy`) 표본 — 서울시청 부근 |
| `naver_geocode.json` | 네이버 클라우드 Maps Geocoding 문서 응답 예시 |
| `google_text_search.json` | concierge `test_place_search.py` 표본 + `primaryTypeDisplayName`이 빠진 장소 1건(원천은 빈 필드를 뺀다) |

실제 키로 원천 형식을 확인하는 것은 `tests/test_live.py`(`PLACES_API_LIVE=1`, `-m live`)가 맡는다 —
값이 아니라 키 존재·타입을 본다.
