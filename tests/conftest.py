"""Tests marked with the `shop` fixture need both databases: `docker compose up -d --wait`.

They drop and reload the `mta` schema, and leave the example loaded afterwards.
"""
import json
import sys
from pathlib import Path

import pytest

from mta.cli import main
from mta.config import load_env
from mta.db import connect
from mta.routines import mutants

ROOT = Path(__file__).resolve().parent.parent
STRONG = "examples/shop/tests/strong"
WEAK = "examples/shop/tests/weak"
REFERENCE = {STRONG: "examples/shop/reference/strong.json",
             WEAK: "examples/shop/reference/weak.json"}
MTA = f"{sys.executable} -m mta"
CHECK = f"{MTA} check --suite {STRONG} --reference {REFERENCE[STRONG]}"


@pytest.fixture
def shop(monkeypatch):
    """The example loaded correctly before the test, and again after it."""
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    assert main(["setup", "--yes"]) == 0
    yield ROOT / "examples" / "shop"
    assert main(["setup", "--yes"]) == 0


def suite_args(directory, proof=STRONG):
    args = ["--suite", "dbmig", directory, "--reference", REFERENCE[directory], "--proof", proof]
    return args + (["--allow-self-proof"] if directory == proof else [])


def audit(tmp_path, *args):
    code = main(["run", "--out", str(tmp_path), *args])
    summary = json.loads((tmp_path / "audit.json").read_text())
    return code, summary, {m["id"]: m for m in summary["mutants"]}


def ids(found, status):
    return {i for i, m in found.items() if m["status"] == status}


def definitions(schema="mta"):
    engine = connect("postgres", load_env(), schema=schema)
    try:
        return sorted({m.original_sql for m in mutants(engine, schema)[0]})
    finally:
        engine.close()


def sql(*statements):
    engine = connect("postgres", load_env())
    try:
        for statement in statements:
            engine.execute(statement)
        engine.commit()
    finally:
        engine.close()


def state():
    """Everything an audit must leave alone in the original database."""
    engine = connect("postgres", load_env())
    try:
        found = sorted(m.original_sql for m in mutants(engine, "mta")[0])
        tables = ("customers", "products", "discounts", "orders", "order_lines", "audit_log")
        found += [str(engine.rows(f"SELECT * FROM {t} ORDER BY 1, 2")) for t in tables]
        return found
    finally:
        engine.close()


def copies():
    engine = connect("postgres", load_env(), database="postgres")
    try:
        return sorted(r[0] for r in engine.rows(
            "SELECT datname FROM pg_database WHERE datname LIKE 'mta_audit_%'"))
    finally:
        engine.close()
