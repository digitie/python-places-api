"""원천 응답 형식 변경(schema drift) 검사.

파서마다 "모델 필드 → 원천 키(alias) 목록" 표(:class:`RowSchema`)를 두고, 파서는 그 표로 값을
읽는다. 같은 표로 응답 한 페이지를 검사해 어떤 필드의 alias가 **모든 행에서 하나도 없으면**
원천이 필드 이름을 바꾼 것으로 본다(2026-12 휴게소 표준데이터 ``routeNm``→``roadRouteNm`` 사고와
같은 부류).

- 키가 있고 값이 빈 것(``""``, null)은 정상 결측이다 — 검사하지 않는다.
- 일부 행에서만 키가 없는 것은 희소 필드다 — 검사하지 않는다.
- 행이 0개인 응답은 판단할 근거가 없다 — 검사하지 않는다.
- 알려진 alias 밖의 새 키는 실패 사유가 아니다. 실패 메시지에 같이 싣기만 한다.
"""

from __future__ import annotations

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


@dataclass(frozen=True, slots=True)
class RowSchema:
    """한 파서의 "모델 필드 → 원천 키(alias)" 표. 파서는 ``schema["field"]``로 alias를 읽는다.

    ``optional``은 원천이 통째로 보내지 않을 수 있는 필드다(검사 제외). 넣을 때는 이유를
    표 옆 주석으로 남긴다.
    """

    fields: Mapping[str, tuple[str, ...]]
    optional: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        unknown = self.optional - set(self.fields)
        if unknown:
            raise ValueError(f"optional fields not in schema: {sorted(unknown)}")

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
    described = ", ".join(f"{name}<-{'/'.join(aliases)}" for name, aliases in missing.items())
    message = (
        f"schema drift at {endpoint}: no row has any known key for {described}"
        f" (rows={len(rows)}; unknown keys: {', '.join(unknown) or '-'})"
    )
    if mode == "warn":
        warnings.warn(message, PlacesApiSchemaDriftWarning, stacklevel=3)
        return
    raise PlacesApiSchemaDriftError(
        message,
        endpoint=endpoint,
        missing_fields=missing,
        unknown_keys=unknown,
        provider=provider,
    )
