"""provider 클라이언트가 공유하는 HTTP 전송 계층.

- 기본은 키를 헤더로만 보낸다(URL·쿼리에 싣지 않는다). 레거시 쿼리 인증이 필요한 엔드포인트
  (예: Google Maps Geocoding v3)도 :class:`_SecretQueryAuth`(``httpx.Auth``)로 요청 직전에만
  붙이고, 오류 메시지·``code``·``url``에서 원문과 percent-encoded 키 문자열을 모두 지운다.
- 키 헤더·쿼리는 :class:`_SecretHeaderAuth` / :class:`_SecretQueryAuth`(``httpx.Auth``)가 요청
  직전에 붙인다. 그래서 우리 함수의 frame 지역 변수에 키가 든 평문 dict·tuple이 없고(오류
  수집기가 traceback 지역 변수를 repr해도 안전), 타입 예외는 ``except`` 블록 **밖에서** 올려
  ``__context__``/``__cause__``가 None이다 — httpx 예외(요청 헤더/URL을 품은 ``.request``)가
  예외 사슬로 새지 않는다.
- 상태 코드를 타입 예외로 바꾼다: 401/403 → 인증, 429 → 한도(``Retry-After`` 반영),
  400/404/405/422 → 잘못된 요청, 5xx → 서버, 그 밖 4xx → 잘못된 요청.
- 재시도는 기본 꺼짐(``max_retries=0``). 이 API들은 호출 수로 과금·쿼터를 세므로 재시도 여부는
  소비자가 정한다. 켜면 한도·5xx·네트워크 오류만 지수 대기로 다시 부르고, ``Retry-After``가
  있으면 그 이상 기다린다.
- ``timeout``을 생략하고 ``http_client``를 주입하면 그 클라이언트의 timeout을 그대로 쓴다.
"""

from __future__ import annotations

import asyncio
import datetime
import email.utils
import json
import math
import time
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from typing import Any

import httpx

from .exceptions import (
    PlacesApiAuthError,
    PlacesApiBadRequestError,
    PlacesApiConfigError,
    PlacesApiConnectionError,
    PlacesApiError,
    PlacesApiInvalidParameterError,
    PlacesApiParseError,
    PlacesApiRateLimitError,
    PlacesApiServerError,
    PlacesApiTimeoutError,
)

DEFAULT_TIMEOUT = 10.0
_MAX_BACKOFF_SECONDS = 30.0
_MAX_RETRY_AFTER_WAIT = 60.0
_BODY_PREVIEW = 300

#: 응답 본문에서 (오류 코드, 사람이 읽을 메시지, 한도 오류 여부)를 뽑는 provider별 함수.
ErrorDetail = tuple[str | None, str | None, bool]
ErrorExtractor = Callable[[Any], ErrorDetail]


def redact(text: str, secrets: Iterable[str | _Secret | None]) -> str:
    for secret in secrets:
        if secret is None:
            continue
        raw = secret.reveal() if isinstance(secret, _Secret) else secret
        if not raw:
            continue
        text = text.replace(raw, "<REDACTED>")
        for encoded in (urllib.parse.quote(raw, safe=""), urllib.parse.quote_plus(raw)):
            if encoded != raw:
                text = text.replace(encoded, "<REDACTED>")
    return text


def parse_retry_after(value: str | None, *, now: float | None = None) -> float | None:
    """``Retry-After`` 헤더(초 또는 HTTP-date)를 대기 초로. 읽을 수 없으면 None."""
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=datetime.UTC)
        current = time.time() if now is None else now
        return max(0.0, when.timestamp() - current)
    if not math.isfinite(seconds):
        return None
    return max(0.0, seconds)


def require_key(value: str | None, *, name: str, provider: str) -> str:
    """키 인자를 확인한다. 복붙으로 섞인 앞뒤 공백은 지운다. 비었으면 설정 오류."""
    key = (value or "").strip()
    if not key:
        raise PlacesApiConfigError(f"{name} is required", provider=provider)
    return key


def validate_int_range(
    provider: str, name: str, value: int | None, low: int, high: int
) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or not (low <= value <= high):
        raise PlacesApiInvalidParameterError(
            f"{name} must be between {low} and {high}, got {value!r}", provider=provider
        )


def validate_finite_float(
    provider: str,
    name: str,
    value: float,
    *,
    low: float | None = None,
    high: float | None = None,
    exclusive_low: bool = False,
) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise PlacesApiInvalidParameterError(
            f"{name} must be a finite number, got {value!r}", provider=provider
        )
    if low is not None and (value <= low if exclusive_low else value < low):
        op = ">" if exclusive_low else ">="
        raise PlacesApiInvalidParameterError(
            f"{name} must be {op} {low}, got {value!r}", provider=provider
        )
    if high is not None and value > high:
        raise PlacesApiInvalidParameterError(
            f"{name} must be <= {high}, got {value!r}", provider=provider
        )


def validate_wgs84(
    provider: str,
    lon: float | None,
    lat: float | None,
    *,
    lon_name: str = "lon",
    lat_name: str = "lat",
) -> None:
    if lon is not None:
        validate_finite_float(provider, lon_name, lon, low=-180.0, high=180.0)
    if lat is not None:
        validate_finite_float(provider, lat_name, lat, low=-90.0, high=90.0)


class _Secret:
    """repr·str에 값을 드러내지 않는 문자열 상자."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "<secret>"

    __str__ = __repr__


class _SecretHeaderAuth(httpx.Auth):
    """키 헤더를 요청 직전에 붙이는 httpx 인증. repr에 값이 없다."""

    def __init__(self, headers: Mapping[str, str]) -> None:
        self._headers = tuple((name, _Secret(value)) for name, value in headers.items())

    def auth_flow(self, request: httpx.Request) -> Any:
        for name, value in self._headers:
            request.headers[name] = value.reveal()
        yield request

    def __repr__(self) -> str:
        return f"_SecretHeaderAuth({', '.join(name for name, _ in self._headers)})"


class _SecretQueryAuth(httpx.Auth):
    """키 쿼리 파라미터를 요청 직전에 붙이는 httpx 인증. repr에 값이 없다."""

    def __init__(self, param: str, value: str) -> None:
        self._param = param
        self._value = _Secret(value)

    def auth_flow(self, request: httpx.Request) -> Any:
        request.url = request.url.copy_add_param(self._param, self._value.reveal())
        yield request

    def __repr__(self) -> str:
        return f"_SecretQueryAuth({self._param})"


class HttpTransport:
    """한 provider 클라이언트가 소유하는 전송 객체."""

    def __init__(
        self,
        *,
        provider: str,
        secrets: tuple[str, ...],
        auth_headers: Mapping[str, str],
        extract_error: ErrorExtractor,
        http_client: httpx.AsyncClient | None = None,
        timeout: float | httpx.Timeout | None = None,
        max_retries: int = 0,
        retry_backoff: float = 0.5,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        self.provider = provider
        self._secrets: tuple[_Secret, ...] = tuple(_Secret(s) for s in secrets if s)
        self._auth = _SecretHeaderAuth(auth_headers)
        self._extract_error = extract_error
        self._timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT if timeout is None else timeout
        )
        self._closed = False

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            if self._owns_client:
                await self._client.aclose()

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        check_body: Callable[[dict[str, Any]], PlacesApiError | None] | None = None,
        auth: httpx.Auth | None = None,
    ) -> dict[str, Any]:
        """요청을 보내고 JSON 객체 본문을 돌려준다. 실패는 모두 :class:`PlacesApiError` 하위로.

        ``headers``는 키가 아닌 헤더만 받는다(키는 생성자의 ``auth_headers`` 또는 ``auth``).
        ``check_body``를 주면 HTTP 200 본문 오류(예: NCP ``SYSTEM_ERROR``)도 재시도 루프 안에서
        검사하고, 반환된 예외는 키 마스킹 후 본문 지역 변수를 지우고 올린다.
        """
        if self._closed:
            raise RuntimeError(f"{self.provider} client is closed")
        attempt = 0
        while True:
            try:
                body = await self._once(
                    method, url, headers=headers, params=params, json_body=json_body, auth=auth
                )
                if check_body is not None:
                    body_error = check_body(body)
                    if body_error is not None:
                        if body_error.url is None:
                            body_error.url = url
                        error = self._protect(body_error)
                        del body, body_error
                        raise error
                return body
            except (PlacesApiRateLimitError, PlacesApiServerError, PlacesApiConnectionError) as exc:
                # PlacesApiTimeoutError는 PlacesApiNetworkError 하위라 아래에서 같이 다룬다.
                if attempt >= self.max_retries:
                    raise
                await asyncio.sleep(self._retry_wait(attempt, exc.retry_after))
            except PlacesApiTimeoutError:
                if attempt >= self.max_retries:
                    raise
                await asyncio.sleep(self._retry_wait(attempt, None))
            attempt += 1

    def _retry_wait(self, attempt: int, retry_after: float | None) -> float:
        backoff = min(self.retry_backoff * float(2**attempt), _MAX_BACKOFF_SECONDS)
        if retry_after is not None:
            return max(backoff, min(retry_after, _MAX_RETRY_AFTER_WAIT))
        return backoff

    async def _once(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None,
        params: Mapping[str, Any] | None,
        json_body: Mapping[str, Any] | None,
        auth: httpx.Auth | None = None,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "headers": dict(headers or {}),
            "auth": self._auth if auth is None else auth,
        }
        if params is not None:
            kwargs["params"] = {k: v for k, v in params.items() if v is not None}
        if json_body is not None:
            kwargs["json"] = dict(json_body)
        if self._timeout is not None:
            kwargs["timeout"] = self._timeout
        error: PlacesApiError | None = None
        try:
            response = await self._client.request(method, url, **kwargs)
        except httpx.TimeoutException as exc:
            error = PlacesApiTimeoutError(
                f"{self.provider}: request timed out ({type(exc).__name__})",
                url=url,
            )
        except httpx.HTTPError as exc:
            error = PlacesApiConnectionError(
                f"{self.provider}: {type(exc).__name__}: {exc}",
                url=url,
            )
        # except 블록 밖에서 올린다: httpx 예외(.request에 키 헤더)가 __context__로 남지 않는다.
        if error is not None:
            raise self._protect(error)
        return self._handle(response, url)

    def _handle(self, response: httpx.Response, url: str) -> dict[str, Any]:
        status = response.status_code
        body: Any
        try:
            body = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            body = None
        if status >= 400:
            error = self._protect(self._status_error(response, body, url))
            # 원천 본문이 키를 되풀이할 수 있다 — traceback 지역 변수에 남기지 않는다.
            del body
            raise error
        if not isinstance(body, dict):
            raise self._protect(
                PlacesApiParseError(
                    f"{self.provider}: HTTP {status} body is not a JSON object",
                    provider=self.provider,
                    http_status=status,
                    url=url,
                )
            )
        return body

    def _status_error(self, response: httpx.Response, body: Any, url: str) -> PlacesApiError:
        status = response.status_code
        code, detail, quota = self._extract_error(body) if body is not None else (None, None, False)
        if detail is None:
            detail = " ".join(response.text.split())[:_BODY_PREVIEW] or response.reason_phrase
        message = f"{self.provider} HTTP {status}" + (f" {code}" if code else "") + f": {detail}"
        common: dict[str, Any] = {
            "provider": self.provider,
            "code": code,
            "http_status": status,
            "url": url,
        }
        if status == 429 or quota:
            return PlacesApiRateLimitError(
                message,
                retry_after=parse_retry_after(response.headers.get("Retry-After")),
                **common,
            )
        if status in (401, 403):
            return PlacesApiAuthError(message, **common)
        if status >= 500:
            return PlacesApiServerError(
                message,
                retry_after=parse_retry_after(response.headers.get("Retry-After")),
                **common,
            )
        return PlacesApiBadRequestError(message, **common)

    def _protect(self, exc: PlacesApiError) -> PlacesApiError:
        exc.message = redact(exc.message, self._secrets)
        exc.args = (exc.message,)
        if exc.code is not None:
            exc.code = redact(exc.code, self._secrets)
        if exc.url is not None:
            exc.url = redact(exc.url, self._secrets)
        exc.provider = exc.provider or self.provider
        return exc


def raise_body_error(
    exc_type: type[PlacesApiError],
    message: str,
    *,
    provider: str,
    secrets: Iterable[str | _Secret] = (),
    code: str | None = None,
    http_status: int | None = None,
    url: str | None = None,
) -> PlacesApiError:
    """HTTP 200 본문의 오류(예: NCP ``status != "OK"``)를 키를 지운 예외로 만든다."""
    text = redact(message, secrets)
    return exc_type(
        text,
        provider=provider,
        code=redact(code, secrets) if code else None,
        http_status=http_status,
        url=redact(url, secrets) if url else None,
    )
