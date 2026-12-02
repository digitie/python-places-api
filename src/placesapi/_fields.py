"""원문 행에서 값을 엄격하게 읽는 헬퍼.

규칙(모든 파서 공통):

- 키가 있고 값이 ``None`` 또는 공백뿐인 문자열이면 정상 결측 → ``None``.
- 키가 아예 없는 것은 여기서 ``None``으로 돌려주되, 그 판정은 :mod:`._drift`의 페이지 단위
  검사가 맡는다(모든 행에서 없으면 형식 변경).
- 값이 있는데 기대한 타입으로 읽을 수 없으면(숫자 자리에 ``"abc"``, 문자열 자리에 객체 등)
  조용히 ``None``으로 바꾸지 않고 :class:`~placesapi.PlacesApiParseError`를 낸다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from .exceptions import PlacesApiParseError


def _first(row: Mapping[str, Any], aliases: tuple[str, ...]) -> tuple[str | None, Any]:
    for alias in aliases:
        if alias in row:
            return alias, row[alias]
    return None, None


def _fail(provider: str, where: str, key: str, expected: str, value: Any) -> PlacesApiParseError:
    # 값은 싣지 않는다(개인정보·키 노출 방지). 타입 이름만 싣는다.
    return PlacesApiParseError(
        f"{where}: field {key!r} is not {expected} (got {type(value).__name__})",
        provider=provider,
    )


def text(
    row: Mapping[str, Any], aliases: tuple[str, ...], *, provider: str, where: str
) -> str | None:
    """문자열 필드. 빈 문자열·null은 None. 숫자는 문자열로 받아들인다(원천이 섞어 보냄)."""
    key, value = _first(row, aliases)
    if key is None or value is None:
        return None
    if isinstance(value, bool):
        raise _fail(provider, where, key, "a string", value)
    if isinstance(value, (int, float)):
        return str(value)
    if not isinstance(value, str):
        raise _fail(provider, where, key, "a string", value)
    stripped = value.strip()
    return stripped or None


def number(
    row: Mapping[str, Any], aliases: tuple[str, ...], *, provider: str, where: str
) -> float | None:
    """실수 필드. 문자열 숫자(``"129.01"``)를 받아들인다. 빈 값은 None, 읽을 수 없으면 오류."""
    key, value = _first(row, aliases)
    if key is None or value is None:
        return None
    if isinstance(value, bool):
        raise _fail(provider, where, key, "a number", value)
    if isinstance(value, (int, float)):
        result = float(value)
    elif isinstance(value, str):
        if not value.strip():
            return None
        try:
            result = float(value)
        except ValueError:
            raise _fail(provider, where, key, "a number", value) from None
    else:
        raise _fail(provider, where, key, "a number", value)
    if not math.isfinite(result):
        raise _fail(provider, where, key, "a finite number", value)
    return result


def integer(
    row: Mapping[str, Any], aliases: tuple[str, ...], *, provider: str, where: str
) -> int | None:
    """정수 필드. ``"12"``·``12``를 받아들이고 ``12.5``·``"abc"``는 오류."""
    key, value = _first(row, aliases)
    if key is None or value is None:
        return None
    if isinstance(value, bool):
        raise _fail(provider, where, key, "an integer", value)
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            return int(value.strip())
        except ValueError:
            raise _fail(provider, where, key, "an integer", value) from None
    raise _fail(provider, where, key, "an integer", value)


def boolean(
    row: Mapping[str, Any], aliases: tuple[str, ...], *, provider: str, where: str
) -> bool | None:
    """참/거짓 필드. JSON bool만 받아들인다."""
    key, value = _first(row, aliases)
    if key is None or value is None:
        return None
    if not isinstance(value, bool):
        raise _fail(provider, where, key, "a boolean", value)
    return value


def mapping(
    row: Mapping[str, Any], aliases: tuple[str, ...], *, provider: str, where: str
) -> dict[str, Any] | None:
    """객체 필드. null은 None, 객체가 아니면 오류."""
    key, value = _first(row, aliases)
    if key is None or value is None:
        return None
    if not isinstance(value, dict):
        raise _fail(provider, where, key, "an object", value)
    return value


def object_list(
    row: Mapping[str, Any], aliases: tuple[str, ...], *, provider: str, where: str
) -> list[dict[str, Any]] | None:
    """객체 배열 필드. null은 None, 배열이 아니거나 원소가 객체가 아니면 오류."""
    key, value = _first(row, aliases)
    if key is None or value is None:
        return None
    if not isinstance(value, list):
        raise _fail(provider, where, key, "an array", value)
    for item in value:
        if not isinstance(item, dict):
            raise _fail(provider, where, key, "an array of objects", item)
    return value


def string_list(
    row: Mapping[str, Any], aliases: tuple[str, ...], *, provider: str, where: str
) -> tuple[str, ...] | None:
    key, value = _first(row, aliases)
    if key is None or value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _fail(provider, where, key, "an array of strings", value)
    return tuple(value)


def require_rows(
    payload: Mapping[str, Any], key: str, *, provider: str, where: str, allow_absent: bool = False
) -> list[dict[str, Any]]:
    """envelope의 행 배열. 없거나(허용 안 할 때) 배열이 아니면 파싱 오류.

    빈 결과로 삼키지 않는다.
    """
    if key not in payload:
        if allow_absent:
            return []
        raise PlacesApiParseError(f"{where}: response has no {key!r} array", provider=provider)
    rows = payload[key]
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise PlacesApiParseError(
            f"{where}: {key!r} is not an array of objects (got {type(rows).__name__})",
            provider=provider,
        )
    return rows


def require_object(
    payload: Mapping[str, Any], key: str, *, provider: str, where: str
) -> dict[str, Any]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise PlacesApiParseError(f"{where}: response has no {key!r} object", provider=provider)
    return value
