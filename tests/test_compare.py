"""Pass and fail must follow the `dbmig` runner; check and proof use the strict form."""
import datetime as dt
from decimal import Decimal

import pytest

from mta.compare import passes
from mta.values import encode, same, strict


def value(v):
    return {"value": encode(v)}


def rows(*found, ordered=False):
    return {"rows": [[encode(v) for v in r] for r in found], "ordered": ordered}


def probes(before, after):
    return {"probes": {"p": [encode(before), encode(after)]}}


MIDNIGHT = dt.datetime(2026, 1, 1)


@pytest.mark.parametrize("source, target, expected", [
    (value(Decimal("1")), value(True), True),
    (value(Decimal("0")), value(True), False),
    (value(Decimal("7.50")), value(Decimal("7.5")), True),
    (value(Decimal("1")), value(Decimal("1.0000000001")), True),
    (value(Decimal("1")), value(Decimal("1.00001")), False),
    (value(MIDNIGHT), value(dt.date(2026, 1, 1)), False),
    (value("a  b "), value("a b"), True),
    (value(""), value(None), False),
    (rows([Decimal(2)], [Decimal(10)]), rows([10], [2]), True),
    (rows([1], [2], ordered=True), rows([2], [1], ordered=True), False),
    (rows([1]), rows([1], [1]), False),
    (probes(Decimal(5), Decimal(6)), probes(100, 101), True),
    (probes(Decimal(5), Decimal(6)), probes(5, 5), False),
    (probes("a", "a"), probes("b", "b"), True),
    (probes("a", "b"), probes("x", "b"), True),
    (probes("a", "b"), probes("a", "a"), False),
    (probes(None, True), probes(None, True), True),
    ({"error": "ORA-01403"}, {"error": "P0002"}, False),
])
def test_gates_dbmig_pass_rules(source, target, expected):
    assert passes(source, target) is expected


def test_gates_strict_form_is_engine_neutral():
    assert strict(value(Decimal("1.50"))) == strict(value(Decimal("1.5")))
    assert strict(value(MIDNIGHT)) == strict(value(dt.date(2026, 1, 1)))
    assert strict(value(Decimal(1))) == strict(value(True))
    assert strict(value("1")) != strict(value(1))
    assert strict(value("a ")) != strict(value("a"))
    assert strict(probes(None, True)) == strict(probes(None, 1))
    assert strict(rows([2], [1])) == strict(rows([1], [2]))
    assert strict({"error": "a"}) != strict({"error": "b"})


def test_gates_check_tolerance():
    third = lambda digits: strict(value(Decimal("0." + "3" * digits)))
    assert same(third(40), third(20))
    assert not same(strict(value(Decimal("1"))), strict(value(Decimal("1.00001"))))
    assert not same(strict(value("1")), strict(value(1)))
