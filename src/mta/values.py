"""How a database value is stored in a reference file, and how two engines' values match.

Values keep their type ({"n": "1.50"}, {"b": true}, {"d": "2026-01-01"}, {"t": ...}),
because the `dbmig` rules treat a date and a timestamp differently. `strict` is the
engine-neutral form used by `mta check` and by the proof rule.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any


def encode(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return {"b": value}
    if isinstance(value, (int, float, Decimal)):
        return {"n": str(value)}
    if isinstance(value, datetime):
        return {"t": value.isoformat(sep=" ")}
    if isinstance(value, date):
        return {"d": value.isoformat()}
    return str(value)


def decode(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    if "n" in value:
        return Decimal(value["n"])
    if "b" in value:
        return value["b"]
    if "d" in value:
        return date.fromisoformat(value["d"])
    return datetime.fromisoformat(value["t"])


def _canonical(value: Any) -> Any:
    """1.50 equals 1.5, true equals 1 (Oracle has NUMBER(1)), a date equals midnight."""
    if not isinstance(value, dict):
        return value
    if "b" in value:
        return {"n": "1" if value["b"] else "0"}
    if "d" in value:
        return {"t": f"{value['d']} 00:00:00"}
    if "n" in value:
        number = Decimal(value["n"])
        if not number.is_finite():
            return {"n": str(number)}
        if number.is_zero():
            return {"n": "0"}
        text = format(number, "f")
        return {"n": text.rstrip("0").rstrip(".") if "." in text else text}
    return value


def _effect(before: Any, after: Any) -> Any:
    """The net effect of a call on one probe: a numeric change, or the new value."""
    a, b = _canonical(before), _canonical(after)
    if isinstance(a, dict) and isinstance(b, dict) and "n" in a and "n" in b:
        return _canonical({"n": str(Decimal(b["n"]) - Decimal(a["n"]))})
    return "unchanged" if a == b else {"became": b}


def strict(outcome: dict) -> dict:
    if "value" in outcome:
        return {"value": _canonical(outcome["value"])}
    if "rows" in outcome:
        rows = [[_canonical(v) for v in row] for row in outcome["rows"]]
        return {"rows": rows if outcome.get("ordered") else sorted(rows, key=repr)}
    if "probes" in outcome:
        return {"effects": {name: _effect(*pair) for name, pair in outcome["probes"].items()}}
    return outcome


def same(expected: Any, actual: Any, tolerance: Decimal = Decimal("1e-9")) -> bool:
    """Equality of two strict forms, with numbers allowed the `dbmig` tolerance."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        if expected.keys() != actual.keys():
            return False
        if expected.keys() == {"n"}:
            a, b = Decimal(expected["n"]), Decimal(actual["n"])
            return a == b or (a.is_finite() and b.is_finite() and abs(a - b) <= tolerance)
        return all(same(expected[k], actual[k], tolerance) for k in expected)
    if isinstance(expected, list) and isinstance(actual, list):
        return len(expected) == len(actual) and \
            all(same(a, b, tolerance) for a, b in zip(expected, actual))
    return expected == actual
