"""Pass or fail, by the rules of the `dbmig` test runner.

The comparison functions follow scripts/dbmig/commands/run_tests.py in
aws-samples/sample-dbmig-aidlc (MIT-0), so that an audit judges a `.test.yaml` suite
the way its own runner would: numbers within a tolerance, text with runs of whitespace
collapsed, unordered result sets sorted, procedures compared by net effect. An error
never passes.
"""
from __future__ import annotations

import numbers

from .values import decode

TOLERANCE = 1e-9


def _equal(a, b, tol: float = TOLERANCE) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, numbers.Number) and isinstance(b, numbers.Number):
        return abs(float(a) - float(b)) <= tol
    return " ".join(str(a).split()) == " ".join(str(b).split())


def _delta(before, after):
    if isinstance(before, numbers.Number) and isinstance(after, numbers.Number):
        return float(after) - float(before)
    return (not _equal(before, after, 0.0), after)


def _delta_equal(source, target) -> bool:
    if isinstance(source, tuple) or isinstance(target, tuple):
        if not (isinstance(source, tuple) and isinstance(target, tuple)):
            return False
        if source[0] != target[0]:
            return False
        return not source[0] or _equal(source[1], target[1])
    return _equal(source, target)


def _row_key(row) -> tuple:
    return tuple((0, float(v), "") if isinstance(v, numbers.Number) else
                 (1, 0.0, "" if v is None else " ".join(str(v).split())) for v in row)


def _rows_equal(source: list, target: list, ordered: bool) -> bool:
    if len(source) != len(target):
        return False
    if not ordered:
        source, target = sorted(source, key=_row_key), sorted(target, key=_row_key)
    return all(len(s) == len(t) and all(map(_equal, s, t)) for s, t in zip(source, target))


def passes(expected: dict, actual: dict) -> bool:
    if "error" in expected or "error" in actual or expected.keys() != actual.keys():
        return False
    if "value" in expected:
        return _equal(decode(expected["value"]), decode(actual["value"]))
    if "rows" in expected:
        rows = lambda o: [[decode(v) for v in r] for r in o["rows"]]
        return _rows_equal(rows(expected), rows(actual), actual.get("ordered", False))
    e, a = expected["probes"], actual["probes"]
    if e.keys() != a.keys():
        return False
    return all(_delta_equal(_delta(*map(decode, e[n])), _delta(*map(decode, a[n]))) for n in e)
