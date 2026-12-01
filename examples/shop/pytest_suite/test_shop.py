"""An ordinary pytest suite over three routines, to audit with `mta run --command`."""
from decimal import Decimal

import pytest

from mta.config import load_env
from mta.db import connect


@pytest.fixture
def db():
    engine = connect("postgres", load_env())
    yield engine
    engine.close()


def test_average_line_qty(db):
    assert db.scalar("SELECT average_line_qty(3)") == Decimal("1.67")


def test_order_total_with_tax(db):
    assert db.scalar("SELECT order_total_with_tax(1)") == Decimal("12.05")


def test_check_quantity(db):
    assert db.scalar("SELECT check_quantity(1)") == "accepted"
    assert db.scalar("SELECT check_quantity(0)") == "rejected"
