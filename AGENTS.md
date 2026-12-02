# AGENTS.md

## 목표

이 저장소(GitHub/배포 이름 `python-places-api`, import 패키지 이름 `placesapi`)는 카카오 로컬, 네이버 검색(지역)·
네이버 클라우드 Maps Geocoding, Google Places API (New)를 비동기로 쓰는 **클라이언트 라이브러리**다.
HTTP 호출·엄격한 파싱·오류 매핑·좌표 변환을 맡는다. 순위 매기기·병합·중복 제거·점수는 소비자 정책이라
넣지 않는다.

## 규칙

- provider 응답의 키를 읽을 때는 파서 근처의 `RowSchema` 표("모델 필드 → 원천 키")로 읽고, 같은 표가
  형식 변경 검사를 맡는다. 새 alias는 표에만 더한다. 원천이 통째로 빼는 필드는 `optional`에 이유 주석과 함께 둔다.
- 값이 있는데 읽을 수 없으면 None으로 삼키지 않고 `PlacesApiParseError`를 낸다(`_fields.py`).
- 키는 헤더로만 보낸다. 오류·repr·로그에 키가 남지 않게 한다.
- 재시도 기본값은 0이다(호출 수가 과금·쿼터). 바꾸지 않는다.
- 기본 시험은 네트워크 없이 통과해야 한다. 실제 원천 시험은 `tests/test_live.py`(`-m live`, `PLACES_API_LIVE=1`)에만 둔다.
- `ruff format`을 저장소 전체에 돌리지 않는다. `ruff check`, `mypy --strict`, pytest(커버리지 90% 이상)를 통과시킨다.
- 엔드포인트를 더하거나 바꾸면 `endpoints.md`·`README.md`·`CHANGELOG.md`를 같은 변경에서 고친다.

## 문서 언어

README·CHANGELOG·endpoints·docstring은 한국어로 쓴다. 식별자와 원천 필드 이름은 원문 그대로 둔다.
