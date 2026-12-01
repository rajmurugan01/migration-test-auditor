"""Gate tests for `mta setup` and `mta check`."""
import shutil

import pytest

from conftest import CHECK, REFERENCE, STRONG, sql
from mta.cli import main
from mta.config import load_env
from mta.db import connect

CHECK_ARGS = ["check", "--suite", STRONG, "--reference", REFERENCE[STRONG]]

# routine -> (correct text, broken text, the case that must be reported)
BROKEN = {
    "customer_label": ("coalesce(middle_name, '')", "middle_name", "MTA.CUSTOMER_LABEL [c1]"),
    "log_order_event": ("date_trunc('second', statement_timestamp() AT TIME ZONE 'UTC')",
                        "localtimestamp", "MTA.LOG_ORDER_EVENT [p1]"),
}


def copy(shop, tmp_path):
    project = tmp_path / "shop"
    shutil.copytree(shop, project)
    return project


def test_gates_good_conversions_pass(shop, capsys):
    assert main(CHECK_ARGS) == 0
    assert "DIFF" not in capsys.readouterr().out


@pytest.mark.parametrize("routine", sorted(BROKEN))
def test_gates_broken_conversion_is_reported(routine, shop, tmp_path, capsys):
    good, bad, expected_case = BROKEN[routine]
    project = copy(shop, tmp_path)
    script = project / "postgres" / "routines" / f"{routine}.sql"
    text = script.read_text()
    assert text.count(good) == 1
    script.write_text(text.replace(good, bad))

    assert main(["setup", "--project", str(project), "--yes"]) == 0
    assert main(CHECK_ARGS) == 1
    differing = [line for line in capsys.readouterr().out.splitlines() if line.startswith("DIFF")]
    assert len(differing) == 1 and differing[0].startswith(f"DIFF {expected_case}:")


def test_gates_case_raising_on_both_engines_does_not_pass(shop, tmp_path, capsys):
    (tmp_path / "x.test.yaml").write_text(
        "object: X\nschema: MTA\ncases:\n"
        '  - {id: e, source_sql: "SELECT nothing() FROM dual", target_sql: "SELECT nothing()"}\n')
    args = ["--suite", str(tmp_path), "--reference", str(tmp_path / "ref.json")]
    assert main(["record", *args]) == 0
    assert main(["check", *args]) == 1
    assert "both engines raise" in capsys.readouterr().out


def test_gates_setup_with_a_wrong_path_drops_nothing(shop, capsys):
    assert main(["setup", "--project", "examples/shpo", "--yes"]) == 2
    assert "nothing was changed" in capsys.readouterr().err
    assert main(CHECK_ARGS) == 0


def test_gates_setup_asks_before_replacing_a_schema(shop, capsys):
    assert main(["setup"]) == 2
    assert "--yes" in capsys.readouterr().err
    assert main(CHECK_ARGS) == 0


def test_gates_setup_replaces_sequences_and_views(shop, tmp_path):
    project = copy(shop, tmp_path)
    (project / "oracle" / "03_extra.sql").write_text(
        "CREATE SEQUENCE extra_seq\n/\nCREATE VIEW extra_view AS SELECT id FROM customers\n/\n")
    assert main(["setup", "--project", str(project), "--yes"]) == 0
    assert main(["setup", "--project", str(project), "--yes"]) == 0
    assert main(["setup", "--yes"]) == 0
    engine = connect("oracle", load_env())
    try:
        assert not [name for _, name in engine.objects() if name.startswith("EXTRA")]
    finally:
        engine.close()


def test_gates_oracle_compile_error_leaves_postgres_alone(shop, tmp_path, capsys):
    project = copy(shop, tmp_path)
    (project / "oracle" / "routines" / "zz.sql").write_text(
        "CREATE OR REPLACE FUNCTION zz RETURN NUMBER IS BEGIN RETURN nope; END;\n/\n")
    (project / "postgres" / "routines" / "loyalty_points.sql").write_text("SELECT 1;\n")
    assert main(["setup", "--project", str(project), "--yes"]) == 2
    assert "compile errors" in capsys.readouterr().err
    engine = connect("postgres", load_env())
    try:
        assert engine.scalar("SELECT loyalty_points(2)") == 6
    finally:
        engine.close()


@pytest.mark.parametrize("yaml_text, message", [
    ("cases: [", "not valid YAML"),
    ("- a\n- b\n", "expected a mapping"),
    ('cases: [{id: a, source_sql: "SELECT 1 FROM dual"}]', "missing target_sql"),
    ('cases: [{id: a, source_sql: "SELECT 1 FROM dual", target_sql: "SELECT 1; COMMIT"}]',
     "transaction control"),
    ('cases: [{id: a, source_sql: "SELECT 1 FROM dual", target_sql: "SELECT 1; END"}]',
     "transaction control"),
    ('cases: [{id: a, source_sql: "SELECT 1 FROM dual", target_sql: "SELECT 1; END TRANSACTION"}]',
     "transaction control"),
    ('cases: [{id: a, source_sql: "SELECT 1 FROM dual", target_sql: "end work"}]',
     "transaction control"),
    ('cases: [{id: a, source_sql: "TRUNCATE TABLE x", target_sql: "SELECT 1"}]',
     "transaction control"),
    ('cases: [{id: a, type: procedure, call_target: "SELECT 1", call_source: '
     '"BEGIN DBMS_UTILITY.EXEC_DDL_STATEMENT(\'TRUNCATE TABLE x\'); END;"}]',
     "transaction control"),
    ('cases: [{id: a, compare: rowset, source_sql: "SELECT 1 FROM dual", target_sql: "SELECT 1"}]',
     "compare must be scalar or resultset"),
])
def test_gates_bad_test_files_give_one_clear_error(yaml_text, message, tmp_path, capsys):
    (tmp_path / "bad.test.yaml").write_text(yaml_text)
    assert main(["record", "--suite", str(tmp_path), "--reference", str(tmp_path / "r.json")]) == 2
    err = capsys.readouterr().err
    assert message in err and "Traceback" not in err


def test_gates_environment_errors_give_one_clear_error(shop, monkeypatch, capsys):
    assert main(["check", "--suite", STRONG, "--reference", "missing.json"]) == 2
    assert main(["setup", "--yes", "--session-tz", "x'; DROP"]) == 2
    with monkeypatch.context() as patched:  # undone before the fixture reloads
        patched.setenv("POSTGRES_PORT", "1")
        assert main(CHECK_ARGS) == 2
    err = capsys.readouterr().err
    assert "run `mta record` first" in err and "not a time zone" in err
    assert "cannot open a postgres session" in err and "Traceback" not in err


def test_gates_record_blocks_source_code_that_commits(shop, tmp_path, capsys):
    engine = connect("oracle", load_env())
    try:
        engine.execute("CREATE OR REPLACE PROCEDURE zz_purge IS BEGIN "
                       "DELETE FROM order_lines; COMMIT; END;")
        (tmp_path / "x.test.yaml").write_text(
            'object: X\nschema: MTA\ntype: procedure\ncases: [{id: p, '
            'call_source: "BEGIN zz_purge; END;", call_target: "SELECT 1"}]\n')
        before = engine.scalar("SELECT COUNT(*) FROM order_lines")
        assert main(["record", "--suite", str(tmp_path),
                     "--reference", str(tmp_path / "r.json")]) == 0
        engine.rollback()
        assert engine.scalar("SELECT COUNT(*) FROM order_lines") == before > 0
    finally:
        engine.close()
    assert "ORA-00034 (it tried to commit" in capsys.readouterr().out


def test_gates_setup_loads_routines_that_call_later_ones(shop, tmp_path):
    project = copy(shop, tmp_path)
    for engine, a, z in (
            ("oracle",
             "CREATE OR REPLACE FUNCTION a_total RETURN NUMBER IS BEGIN RETURN z_tax + 1; END;\n/\n",
             "CREATE OR REPLACE FUNCTION z_tax RETURN NUMBER IS BEGIN RETURN 1; END;\n/\n"),
            ("postgres",
             "CREATE FUNCTION a_total() RETURNS int LANGUAGE sql AS $$ SELECT z_tax() + 1 $$;\n",
             "CREATE FUNCTION z_tax() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;\n")):
        (project / engine / "routines" / "a_total.sql").write_text(a)
        (project / engine / "routines" / "z_tax.sql").write_text(z)
    assert main(["setup", "--project", str(project), "--yes"]) == 0
    postgres = connect("postgres", load_env())
    try:
        assert postgres.scalar("SELECT a_total()") == 2
    finally:
        postgres.close()


def test_gates_setup_still_rejects_a_broken_postgres_routine(shop, tmp_path, capsys):
    project = copy(shop, tmp_path)
    (project / "postgres" / "routines" / "zz.sql").write_text(
        "CREATE FUNCTION zz() RETURNS int LANGUAGE plpgsql AS $$ BEGIN RETRN 1; END $$;\n")
    assert main(["setup", "--project", str(project), "--yes"]) == 2
    assert "syntax error" in capsys.readouterr().err
    assert main(CHECK_ARGS) == 0


def test_gates_setup_will_not_cascade_outside_the_schema(shop, capsys):
    sql("CREATE SCHEMA keep", "CREATE VIEW keep.v AS SELECT id FROM mta.customers")
    try:
        assert main(["setup", "--yes"]) == 2
        assert "keep.v" in capsys.readouterr().err
        assert main(CHECK_ARGS) == 0
    finally:
        sql("DROP SCHEMA keep CASCADE")


def test_gates_setup_counts_a_schema_holding_only_a_type(shop, capsys):
    sql("DROP SCHEMA mta CASCADE", "CREATE SCHEMA mta", "CREATE TYPE mta.colour AS ENUM ('red')")
    engine = connect("oracle", load_env())
    try:
        engine.reset()
    finally:
        engine.close()
    assert main(["setup"]) == 2
    assert "1 PostgreSQL objects" in capsys.readouterr().err


def test_gates_check_allows_the_dbmig_numeric_tolerance(shop, tmp_path):
    (tmp_path / "x.test.yaml").write_text(
        'object: X\nschema: MTA\ncases: [{id: a, source_sql: "SELECT 1/3 FROM dual", '
        'target_sql: "SELECT 1::numeric / 3"}]\n')
    args = ["--suite", str(tmp_path), "--reference", str(tmp_path / "r.json")]
    assert main(["record", *args]) == 0
    assert main(["check", *args]) == 0


@pytest.mark.parametrize("statements, named", [
    (["CREATE TYPE mta.colour AS ENUM ('red')", "CREATE DOMAIN keep.paint AS mta.colour"],
     "keep.paint"),
    (["CREATE FUNCTION mta.allowed() RETURNS boolean LANGUAGE sql AS 'SELECT true'",
      "CREATE TABLE keep.secret (n int)",
      "CREATE POLICY p ON keep.secret USING (mta.allowed())"], "keep.secret"),
    (["CREATE FUNCTION mta.eq(int, int) RETURNS boolean LANGUAGE sql AS 'SELECT $1 = $2'",
      "CREATE OPERATOR keep.=== (LEFTARG = int, RIGHTARG = int, FUNCTION = mta.eq)"], "keep.==="),
    (["CREATE FUNCTION mta.watch() RETURNS event_trigger LANGUAGE plpgsql AS 'BEGIN END'",
      "CREATE EVENT TRIGGER mta_watch ON ddl_command_start WHEN TAG IN ('CREATE VIEW') "
      "EXECUTE FUNCTION mta.watch()"], "event trigger mta_watch"),
    (["CREATE TABLE keep.child (id int REFERENCES mta.customers)"], "keep.child"),
    (["CREATE FUNCTION keep.label(mta.orders) RETURNS int LANGUAGE sql AS 'SELECT 1'"],
     "keep.label"),
    (["CREATE TYPE mta.colour AS ENUM ('red')",
      "CREATE FUNCTION keep.eq(mta.colour, mta.colour) RETURNS boolean LANGUAGE sql AS "
      "'SELECT true'",
      "CREATE OPERATOR keep.~=~ (LEFTARG = mta.colour, RIGHTARG = mta.colour, "
      "FUNCTION = keep.eq)"], "keep.~=~"),
    (["CREATE TYPE mta.colour AS ENUM ('red')",
      "CREATE FUNCTION keep.to_int(mta.colour) RETURNS int LANGUAGE sql AS 'SELECT 1'",
      "CREATE CAST (mta.colour AS int) WITH FUNCTION keep.to_int(mta.colour)"], "cast (mta.colour AS"),
    (["CREATE TYPE mta.colour AS ENUM ('red')", "CREATE TYPE keep.shade AS ENUM ('red')",
      "CREATE CAST (mta.colour AS keep.shade) WITH INOUT"], "cast (mta.colour AS keep.shade)"),
    (["CREATE DOMAIN mta.code AS text",
      "CREATE FUNCTION keep.code_len(text) RETURNS int LANGUAGE sql AS 'SELECT 1'",
      "CREATE CAST (mta.code AS int) WITH FUNCTION keep.code_len(text)"], "cast (mta.code AS"),
    (["CREATE FUNCTION mta.shout(int) RETURNS text LANGUAGE sql AS 'SELECT 1::text'",
      "CREATE VIEW keep.v AS SELECT mta.shout(1)"], "keep.v"),
])
def test_gates_setup_refuses_every_kind_of_outside_dependant(statements, named, shop, capsys):
    sql("CREATE SCHEMA keep", *statements)
    try:
        assert main(["setup", "--yes"]) == 2
        assert named in capsys.readouterr().err
        assert main(CHECK_ARGS) == 0
    finally:
        sql("DROP EVENT TRIGGER IF EXISTS mta_watch", "DROP SCHEMA keep CASCADE")


def test_gates_setup_replaces_a_schema_with_its_own_dependants(shop):
    sql("CREATE TYPE mta.colour AS ENUM ('red')",
        "CREATE DOMAIN mta.paint AS mta.colour",
        "CREATE TABLE mta.notes (id serial PRIMARY KEY, tint mta.paint DEFAULT 'red', "
        "body text CHECK (body <> ''))",
        "CREATE VIEW mta.v AS SELECT * FROM mta.notes",
        "CREATE INDEX ON mta.notes (lower(body))")
    assert main(["setup", "--yes"]) == 0


OWN = {
    "domain with a check": ["CREATE DOMAIN mta.posint AS int CHECK (VALUE > 0)",
                            "CREATE TABLE mta.n (v mta.posint)"],
    "extension": ["CREATE EXTENSION citext SCHEMA mta", "CREATE TABLE mta.n (v mta.citext)"],
    "default privileges": ["ALTER DEFAULT PRIVILEGES IN SCHEMA mta GRANT SELECT ON TABLES TO PUBLIC"],
    "publication": ["CREATE PUBLICATION mta_pub FOR TABLES IN SCHEMA mta",
                    "CREATE PUBLICATION mta_pub_one FOR TABLE mta.customers"],
    "cast": ["CREATE TYPE mta.colour AS ENUM ('red')",
             "CREATE FUNCTION mta.to_int(mta.colour) RETURNS int LANGUAGE sql AS 'SELECT 1'",
             "CREATE CAST (mta.colour AS int) WITH FUNCTION mta.to_int(mta.colour)"],
    "table kinds": ["CREATE TABLE mta.p (k int) PARTITION BY LIST (k)",
                    "CREATE TABLE mta.p1 PARTITION OF mta.p FOR VALUES IN (1)",
                    "CREATE MATERIALIZED VIEW mta.m AS SELECT 1 AS a",
                    "CREATE STATISTICS mta.s ON id, first_name FROM mta.customers",
                    "CREATE POLICY pol ON mta.customers USING (true)",
                    "CREATE TABLE mta.big (t text)",
                    "CREATE FUNCTION mta.eq(int, int) RETURNS boolean LANGUAGE sql AS 'SELECT true'",
                    "CREATE OPERATOR mta.=== (LEFTARG = int, RIGHTARG = int, FUNCTION = mta.eq)",
                    "CREATE AGGREGATE mta.total(int) (SFUNC = int4pl, STYPE = int)"],
}


@pytest.mark.parametrize("kind", sorted(OWN))
def test_gates_setup_reloads_a_schema_holding_its_own_objects(kind, shop):
    try:
        sql(*OWN[kind])
        assert main(["setup", "--yes"]) == 0
        assert main(CHECK_ARGS) == 0
    finally:
        sql("DROP PUBLICATION IF EXISTS mta_pub", "DROP PUBLICATION IF EXISTS mta_pub_one")
