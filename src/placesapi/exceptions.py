"""python-places-api 예외 계층.

모든 예외는 :class:`PlacesApiError` 아래에 있다. 메시지·속성에는 API 키를 싣지 않는다 —
전송 계층이 오류를 올리기 전에 알려진 키 문자열을 ``<REDACTED>``로 바꾼다.
"""

from __future__ import annotations

from typing import Any


class PlacesApiError(Exception):
    """모든 python-places-api 예외의 공통 기반 클래스.

    속성:
        provider: ``"kakao"``, ``"naver"``, ``"naver_cloud"``, ``"google"`` 중 하나(알 수 있을 때).
        code: 원천이 준 오류 코드(카카오 ``errorType``/``code``, 네이버 ``errorCode``,
            구글 ``error.status`` 등). 없으면 None.
        http_status: HTTP 상태 코드(응답이 있었을 때).
        url: 호출 URL. 키는 헤더로만 보내므로 URL에 키가 없다.
        retry_after: 원천이 ``Retry-After``로 알려 준 대기 초(없으면 None).
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        code: str | None = None,
        http_status: int | None = None,
        url: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.code = code
        self.http_status = http_status
        self.url = url
        self.retry_after = retry_after


class PlacesApiConfigError(PlacesApiError):
    """키 등 클라이언트에 필요한 로컬 설정이 없을 때."""


class PlacesApiAuthError(PlacesApiError):
    """키가 없거나 틀렸거나, 해당 API 사용 권한이 없을 때(HTTP 401/403)."""


class PlacesApiRateLimitError(PlacesApiError):
    """호출 한도(초당·일일·월간 쿼터)를 넘었을 때(HTTP 429 또는 원천의 한도 오류 코드).

    ``retry_after``가 있으면 그만큼 기다린 뒤 다시 부를 수 있다. 없으면 일일 쿼터처럼
    오래 기다려야 하는 한도일 수 있다.
    """


class PlacesApiBadRequestError(PlacesApiError):
    """원천이 요청을 거부했을 때(HTTP 400/404/422 등)."""


class PlacesApiInvalidParameterError(PlacesApiBadRequestError):
    """호출 전에 로컬에서 잡은 잘못된 파라미터(범위 밖 page/size 등)."""


class PlacesApiServerError(PlacesApiError):
    """원천 서버·게이트웨이 장애(HTTP 5xx, 또는 200 본문의 시스템 오류)."""


class PlacesApiParseError(PlacesApiError):
    """응답을 예상한 형태로 읽을 수 없을 때(JSON 아님, envelope 구조 불일치, 숫자 변환 실패 등)."""


class PlacesApiSchemaDriftError(PlacesApiParseError):
    """원천 응답 형식이 바뀌었다(필드 키가 응답의 모든 행에서 사라짐).

    행이 1개 이상인 응답에서, 라이브러리가 원천에서 읽는다고 선언한 필드의 알려진 키(alias)가
    **모든 행에서 하나도 없을 때** 낸다. 값이 빈(``""``, null) 것은 정상 결측이라 해당하지 않는다.
    일부 행에서만 없는 것도 희소 필드라 해당하지 않는다.

    :class:`PlacesApiParseError`의 하위 클래스라 기존 ``except PlacesApiParseError``가
    그대로 잡는다.
    같은 응답을 다시 받아도 같으므로 재호출 근거가 아니다. 키 이름만 싣고 값은 싣지 않는다.

    속성:
        endpoint: 검사한 응답 위치(예: ``"kakao:search/keyword.json documents"``).
        missing_fields: ``{필드: (알려진 원천 키, ...)}`` — 모든 행에서 사라진 필드.
        unknown_keys: 응답 행에서 처음 보는 키(정렬, 최대 :data:`MAX_UNKNOWN_KEYS`개).
        unverified_fields: ``missing_fields`` 중 실응답으로 확인하지 못한 필드(메시지에
            ``[미검증]``). 미검증 필드만 사라졌으면 이 예외 대신 경고만 난다.
    """

    MAX_UNKNOWN_KEYS = 20

    def __init__(
        self,
        message: str,
        *,
        endpoint: str = "",
        missing_fields: dict[str, tuple[str, ...]] | None = None,
        unknown_keys: tuple[str, ...] = (),
        unverified_fields: tuple[str, ...] = (),
        **kwargs: Any,
    ) -> None:
        # 키워드 인자에 기본값이 있어야 pickle(BaseException.__reduce__ = cls(*args) + __dict__)이
        # 다시 만들 수 있다 — 다중 프로세스 작업자(Dagster 등)가 예외를 넘길 때 필요하다.
        kwargs.setdefault("code", "SCHEMA_DRIFT")
        super().__init__(message, **kwargs)
        self.endpoint = endpoint
        self.missing_fields = missing_fields or {}
        self.unknown_keys = unknown_keys
        self.unverified_fields = unverified_fields


class PlacesApiSchemaDriftWarning(UserWarning):
    """``schema_drift="warn"``일 때 :class:`PlacesApiSchemaDriftError` 대신 내는 경고."""


class PlacesApiNetworkError(PlacesApiError):
    """네트워크 계층 장애."""


class PlacesApiTimeoutError(PlacesApiNetworkError):
    """요청 시간이 초과됐을 때."""


class PlacesApiConnectionError(PlacesApiNetworkError):
    """연결을 만들 수 없거나 전송이 끊겼을 때."""


#: 같은 요청을 잠시 뒤 다시 보내면 성공할 수 있는 오류. 소비자 재시도 정책용.
TRANSIENT_ERRORS: tuple[type[PlacesApiError], ...] = (
    PlacesApiRateLimitError,
    PlacesApiServerError,
    PlacesApiNetworkError,
)
