"""엄격한 값 읽기 — 빈 값은 None, 읽을 수 없는 값은 오류."""

from __future__ import annotations

from typing import Any

import pytest

from placesapi import PlacesApiParseError
from placesapi import _fields as f
from placesapi._drift import RowSchema, check_schema_drift
from placesapi._http import parse_retry_after

KW = {"provider": "t", "where": "w"}


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, None), ("", None), ("  ", None), (" a ", "a"), (12, "12"), (1.5, "1.5")],
)
def test_text(value: Any, expected: str | None) -> None:
    assert f.text({"k": value}, ("k",), **KW) == expected


@pytest.mark.parametrize("value", [True, {"a": 1}, [1]])
def test_text_rejects(value: Any) -> None:
    with pytest.raises(PlacesApiParseError):
        f.text({"k": value}, ("k",), **KW)


@pytest.mark.parametrize(
    ("value", "expected"), [(None, None), ("", None), ("1.25", 1.25), (3, 3.0), (2.5, 2.5)]
)
def test_number(value: Any, expected: float | None) -> None:
    assert f.number({"k": value}, ("k",), **KW) == expected


@pytest.mark.parametrize("value", [True, "x", "nan", "inf", [1.0]])
def test_number_rejects(value: Any) -> None:
    with pytest.raises(PlacesApiParseError):
        f.number({"k": value}, ("k",), **KW)


@pytest.mark.parametrize(
    ("value", "expected"), [(None, None), ("", None), (" 12 ", 12), (7, 7), (3.0, 3)]
)
def test_integer(value: Any, expected: int | None) -> None:
    assert f.integer({"k": value}, ("k",), **KW) == expected


@pytest.mark.parametrize("value", [True, 2.5, "12a", {}])
def test_integer_rejects(value: Any) -> None:
    with pytest.raises(PlacesApiParseError):
        f.integer({"k": value}, ("k",), **KW)


def test_boolean_mapping_lists() -> None:
    assert f.boolean({"k": True}, ("k",), **KW) is True
    assert f.boolean({}, ("k",), **KW) is None
    with pytest.raises(PlacesApiParseError):
        f.boolean({"k": "true"}, ("k",), **KW)
    with pytest.raises(PlacesApiParseError):
        f.mapping({"k": []}, ("k",), **KW)
    assert f.object_list({"k": None}, ("k",), **KW) is None
    with pytest.raises(PlacesApiParseError):
        f.object_list({"k": {}}, ("k",), **KW)
    with pytest.raises(PlacesApiParseError):
        f.object_list({"k": [1]}, ("k",), **KW)
    assert f.string_list({"k": ["a"]}, ("k",), **KW) == ("a",)
    assert f.string_list({}, ("k",), **KW) is None
    with pytest.raises(PlacesApiParseError):
        f.string_list({"k": [1]}, ("k",), **KW)
    with pytest.raises(PlacesApiParseError):
        f.require_object({"k": []}, "k", **KW)


def test_alias_order() -> None:
    assert f.text({"new": "b", "old": "a"}, ("old", "new"), **KW) == "a"
    assert f.text({"new": "b"}, ("old", "new"), **KW) == "b"


def test_parse_error_never_carries_value() -> None:
    with pytest.raises(PlacesApiParseError) as info:
        f.number({"k": "secret-ish-value"}, ("k",), **KW)
    assert "secret-ish-value" not in str(info.value)


def test_row_schema_rejects_unknown_optional() -> None:
    with pytest.raises(ValueError):
        RowSchema({"a": ("a",)}, optional=frozenset({"b"}))


def test_unverified_field_mixed_with_verified_still_raises() -> None:
    from placesapi import PlacesApiSchemaDriftError, PlacesApiSchemaDriftWarning

    schema = RowSchema({"a": ("a",), "b": ("b",)}, unverified=frozenset({"b"}))
    with pytest.raises(PlacesApiSchemaDriftError) as info:
        check_schema_drift([{"z": 1}], schema, endpoint="e", provider="t")
    assert info.value.unverified_fields == ("b",)
    assert "b<-b[미검증]" in str(info.value)
    with pytest.warns(PlacesApiSchemaDriftWarning):
        check_schema_drift([{"a": 1}], schema, endpoint="e", provider="t")
    with pytest.raises(ValueError):
        RowSchema({"a": ("a",)}, unverified=frozenset({"x"}))


def test_alias_satisfies_drift_check() -> None:
    schema = RowSchema({"route": ("routeNm", "roadRouteNm")})
    check_schema_drift([{"roadRouteNm": "x"}], schema, endpoint="e", provider="t")


def test_retry_after() -> None:
    assert parse_retry_after(None) is None
    assert parse_retry_after(" ") is None
    assert parse_retry_after("3") == 3.0
    assert parse_retry_after("-1") == 0.0
    assert parse_retry_after("garbage") is None
    when = "Wed, 02 Dec 2026 10:00:10 GMT"
    assert parse_retry_after(when, now=1796205600.0) == pytest.approx(10.0)
