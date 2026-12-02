"""원천 응답 형식 변경(schema drift) 검사.

파서마다 "모델 필드 → 원천 키(alias) 목록" 표(:class:`RowSchema`)를 두고, 파서는 그 표로 값을
읽는다. 같은 표로 응답 한 페이지를 검사해 어떤 필드의 alias가 **모든 행에서 하나도 없으면**
원천이 필드 이름을 바꾼 것으로 본다(2026-12 휴게소 표준데이터 ``routeNm``→``roadRouteNm`` 사고와
같은 부류).

- 키가 있고 값이 빈 것(``""``, null)은 정상 결측이다 — 검사하지 않는다.
- 일부 행에서만 키가 없는 것은 희소 필드다 — 검사하지 않는다.
- 행이 0개인 응답은 판단할 근거가 없다 — 검사하지 않는다.
- 알려진 alias 밖의 새 키는 실패 사유가 아니다. 실패 메시지에 같이 싣기만 한다.

## 검증된 표와 미검증 표

- 검증(`RowSchema.verified=True`, 기본): 실제 응답(실키 live 시험)으로 키가 온다는 것을 확인한
  표. 사라지면 클라이언트 모드(기본 ``schema_drift="raise"``)를 따른다.
- 미검증(`verified=False` 또는 `unverified`에 든 필드): 실응답을 뜨지 못해 원천 문서로만 아는
  표·필드. 표가 틀렸을 수 있으므로 사라져도 모드와 무관하게
  :class:`~placesapi.PlacesApiSchemaDriftWarning` 경고만 낸다. 검증된 필드와 함께 사라지면 예외
  메시지에 ``[미검증]``으로 같이 실리고 ``PlacesApiSchemaDriftError.unverified_fields``에 든다.

미검증을 검증으로 올리는 법: 그 엔드포인트의 live 시험(``tests/test_live.py``)을 실키로 통과시키고
(파서가 ``raise`` 모드로 검사하므로 통과 = 선언한 키가 실제로 옴), 표의 ``verified=False``를 지우고
README·CHANGELOG의 live 검증 기록에 날짜와 함께 남긴다.

모든 형식 변경은 ``warnings``(기본 필터는 같은 위치 경고를 한 번만 보인다)와 별도로 logger
``placesapi``에 매번 WARNING으로 남긴다(키 이름만, 값 없음). 장기 수집기는 이 logger를 본다.
"""

from __future__ import annotations

import logging
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from .exceptions import (
    PlacesApiInvalidParameterError,
    PlacesApiSchemaDriftError,
    PlacesApiSchemaDriftWarning,
)

SchemaDriftMode = Literal["raise", "warn"]
SCHEMA_DRIFT_MODES: tuple[str, ...] = ("raise", "warn")

logger = logging.getLogger("placesapi")


@dataclass(frozen=True, slots=True)
class RowSchema:
    """한 파서의 "모델 필드 → 원천 키(alias)" 표. 파서는 ``schema["field"]``로 alias를 읽는다.

    ``optional``은 원천이 통째로 보내지 않을 수 있는 필드다(검사 제외). 넣을 때는 이유를
    표 옆 주석으로 남긴다.
    """

    fields: Mapping[str, tuple[str, ...]]
    optional: frozenset[str] = field(default_factory=frozenset)
    #: False면 표 전체가 미검증이다(실응답으로 확인하지 못함).
    verified: bool = True
    #: ``verified=True``인 표에서 개별로 미검증인 필드.
    unverified: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        unknown = (self.optional | self.unverified) - set(self.fields)
        if unknown:
            raise ValueError(f"optional/unverified fields not in schema: {sorted(unknown)}")

    def is_verified(self, name: str) -> bool:
        return self.verified and name not in self.unverified

    def __getitem__(self, name: str) -> tuple[str, ...]:
        return self.fields[name]

    def known_keys(self) -> frozenset[str]:
        return frozenset(alias for aliases in self.fields.values() for alias in aliases)


def validate_schema_drift_mode(mode: str) -> SchemaDriftMode:
    if mode not in SCHEMA_DRIFT_MODES:
        raise PlacesApiInvalidParameterError(
            f"schema_drift must be one of {SCHEMA_DRIFT_MODES}, got {mode!r}"
        )
    return mode  # type: ignore[return-value]


def missing_fields(
    rows: Sequence[Mapping[str, Any]],
    schema: RowSchema,
    *,
    skip: frozenset[str] = frozenset(),
) -> dict[str, tuple[str, ...]]:
    """모든 행에서 alias가 하나도 없는 필드를 돌려준다(``schema.optional``과 ``skip`` 제외)."""
    if not rows:
        return {}
    present: set[str] = set()
    for row in rows:
        present.update(row)
    excluded = schema.optional | skip
    return {
        name: aliases
        for name, aliases in schema.fields.items()
        if name not in excluded and not present.intersection(aliases)
    }


def unknown_keys(rows: Sequence[Mapping[str, Any]], schema: RowSchema) -> tuple[str, ...]:
    known = schema.known_keys()
    seen: set[str] = set()
    for row in rows:
        seen.update(str(key) for key in row)
    return tuple(sorted(seen - known)[: PlacesApiSchemaDriftError.MAX_UNKNOWN_KEYS])


def check_schema_drift(
    rows: Sequence[Mapping[str, Any]],
    schema: RowSchema,
    *,
    endpoint: str,
    provider: str,
    mode: SchemaDriftMode = "raise",
    skip: frozenset[str] = frozenset(),
) -> None:
    """한 응답의 원문 행으로 형식 변경을 검사한다. 변경이면 ``mode``에 따라 raise 또는 warn.

    ``skip``은 이번 호출에서만 검사하지 않을 필드다(예: 구글 field mask에 넣지 않은 필드).
    """
    missing = missing_fields(rows, schema, skip=skip)
    if not missing:
        return
    unknown = unknown_keys(rows, schema)
    unverified = tuple(name for name in missing if not schema.is_verified(name))
    described = ", ".join(
        f"{name}<-{'/'.join(aliases)}" + ("[미검증]" if name in unverified else "")
        for name, aliases in missing.items()
    )
    message = (
        f"schema drift at {endpoint}: no row has any known key for {described}"
        f" (rows={len(rows)}; unknown keys: {', '.join(unknown) or '-'})"
    )
    # 키 이름만 담긴 같은 메시지를 매번 남긴다(warnings 기본 필터는 반복을 한 번만 보인다).
    logger.warning(message)
    # 미검증 필드만 사라졌으면 표가 틀렸을 수 있으므로 모드와 무관하게 경고만 낸다.
    if mode == "warn" or len(unverified) == len(missing):
        warnings.warn(message, PlacesApiSchemaDriftWarning, stacklevel=3)
        return
    raise PlacesApiSchemaDriftError(
        message,
        endpoint=endpoint,
        missing_fields=missing,
        unknown_keys=unknown,
        unverified_fields=unverified,
        provider=provider,
    )
