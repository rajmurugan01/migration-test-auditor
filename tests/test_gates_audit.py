"""Gate tests for `mta run`: the auditor must tell a strong suite from a weak one."""
import sys
import time
from dataclasses import replace

import pytest

from conftest import STRONG, WEAK, audit, ids, sql, suite_args
from mta import report
from mta.audit import CaseSuite, Result, prove
from mta.cases import Case, load_suite
from mta.errors import MtaError
from mta.outcome import run_case
from mta.cli import main
from mta.config import load_env
from mta.db import connect
from mta.mutators import FAULTS, GENERAL
from mta.routines import Mutant, mutants

# Written down from the weak suite's inputs, before it was first run.
WEAK_MISSES = {
    "F01-customer_label-1", "F02-discount_pct-1", "F04-average_line_qty-1",
    "F05-average_line_qty-1", "F06-orders_between-1", "F06-orders_between-2",
    "F06-orders_between-3", "F06-orders_between-4", "F07-log_order_event-1",
    "F08-first_product_codes-2", "F09-first_product_codes-1", "F09-first_product_codes-2",
    "F10-customer_label-1", "F10-discount_pct-1", "F10-order_placed_text-1",
    "F11-check_quantity-1", "F12-check_quantity-1", "F12-orders_between-1",
    "F12-orders_between-2",
}


def test_gates_strong_suite_catches_every_planted_bug(shop, tmp_path):
    code, summary, found = audit(tmp_path, *suite_args(STRONG))
    assert code == 0
    assert {m["fault"] for m in found.values()} == set(FAULTS)
    assert ids(found, "caught") == set(found) and len(found) == 25
    assert summary["excluded_cases"] == {} and summary["unused_proof_cases"] == {}
    assert found["F02-discount_pct-1"]["caught_by"] == ["MTA.DISCOUNT_PCT [c4]"]
    assert found["F07-log_order_event-1"]["caught_by"] == ["MTA.LOG_ORDER_EVENT [p1]"]
    assert summary["self_proof"] and "inflated" in (tmp_path / "audit.md").read_text()


def test_gates_weak_suite_misses_exactly_the_named_set(shop, tmp_path):
    code, summary, found = audit(tmp_path, *suite_args(WEAK), "--min-catch", "50")
    assert code == 1
    assert ids(found, "missed") == WEAK_MISSES
    assert ids(found, "caught") == set(found) - WEAK_MISSES
    assert summary["catch_rate"] == 24.0 and not summary["self_proof"]
    migration = {i for i, m in found.items() if m["fault"] not in GENERAL}
    assert summary["groups"]["migration"] == {
        "caught": len(migration - WEAK_MISSES), "missed": len(migration & WEAK_MISSES),
        "catch_rate": 21.4}
    assert summary["groups"]["general"] == {"caught": 3, "missed": 8, "catch_rate": 27.3}
    report = (tmp_path / "audit.md").read_text()
    assert "caught 6 of 25 (24.0%)" in report
    assert all(i in report for i in WEAK_MISSES)


def test_gates_utc_session_hides_the_sysdate_bug(shop, tmp_path):
    _, _, found = audit(tmp_path, *suite_args(STRONG), "--session-tz", "UTC")
    assert ids(found, "missed") == {"F07-log_order_event-1"}


def test_gates_bug_without_visible_effect_is_not_scored(shop, tmp_path):
    _, summary, found = audit(tmp_path, *suite_args(STRONG, proof=WEAK))
    assert ids(found, "unproven") == WEAK_MISSES
    assert summary["caught"] + summary["missed"] == 25 - len(WEAK_MISSES)


def test_gates_suite_as_its_own_proof_is_refused(shop, tmp_path, capsys):
    run = ["run", "--out", str(tmp_path), "--suite", "dbmig", WEAK,
           "--reference", "examples/shop/reference/weak.json", "--proof", WEAK]
    assert main(run) == 2
    assert main([*run, "--allow-self-proof", "--min-catch", "80"]) == 2
    assert "inflated" in capsys.readouterr().err
    assert not (tmp_path / "audit.json").exists()


def test_gates_run_that_scores_nothing_fails(shop, tmp_path):
    (tmp_path / "one.test.yaml").write_text(
        'object: X\nschema: MTA\ncases: [{id: a, source_sql: "SELECT 1 FROM dual", '
        'target_sql: "SELECT 1"}]\n')
    code, summary, found = audit(tmp_path / "out", *suite_args(STRONG, proof=str(tmp_path)))
    assert code == 2 and summary["catch_rate"] is None
    assert ids(found, "unproven") == set(found)


def test_gates_case_failing_before_any_bug_is_left_out(shop, tmp_path):
    sql("CREATE OR REPLACE FUNCTION mta.loyalty_points(p_order_id numeric) "
        "RETURNS numeric LANGUAGE plpgsql AS $$ BEGIN RETURN -5; END; $$")
    _, summary, _ = audit(tmp_path, *suite_args(WEAK))
    assert summary["excluded_cases"] == {
        "MTA.LOYALTY_POINTS [c1]": "does not pass on the unchanged routines"}


@pytest.fixture
def own_schema(shop, tmp_path):
    """Routines of a kind the example does not have, in a schema of their own."""
    sql("CREATE SCHEMA other",
        "CREATE TABLE other.t (n int)",
        "INSERT INTO other.t VALUES (1)",
        "CREATE FUNCTION other.jitter(p int) RETURNS text LANGUAGE plpgsql AS "
        "$$ BEGIN IF p < 0 THEN RETURN 'no'; END IF; RETURN clock_timestamp()::text; END $$",
        "CREATE FUNCTION other.rows_up_to(p int) RETURNS bigint LANGUAGE plpgsql AS "
        "$$ BEGIN RETURN (SELECT count(*) FROM t WHERE n <= p); END $$",
        "CREATE FUNCTION other.joined() RETURNS text LANGUAGE plpgsql AS "
        "$$ BEGIN RETURN concat(1, 2); END $$",
        "CREATE PROCEDURE other.committing(p int) LANGUAGE plpgsql AS "
        "$$ BEGIN IF p < 5 THEN COMMIT; END IF; END $$",
        "CREATE FUNCTION other.touch() RETURNS trigger LANGUAGE plpgsql AS "
        "$$ BEGIN IF 1 < 2 THEN RETURN NEW; END IF; RETURN NEW; END $$")
    cases = [("jitter", "SELECT other.jitter(5)"), ("rows", "SELECT other.rows_up_to(1)"),
             ("joined", "SELECT other.joined()")]
    lines = ["object: X", "schema: OTHER", "cases:"]
    lines += [f'  - {{id: {i}, source_sql: "SELECT 1 FROM dual", target_sql: "{q}"}}'
              for i, q in cases]
    lines += ['  - {id: commit, type: procedure, call_source: "x", '
              'call_target: "CALL other.committing(1)"}']
    proof = tmp_path / "proof"
    proof.mkdir()
    (proof / "own.test.yaml").write_text("\n".join(lines) + "\n")
    yield str(proof)
    sql("DROP SCHEMA other CASCADE")


def test_gates_unrepeatable_broken_and_committing_cases(own_schema, tmp_path):
    _, summary, found = audit(
        tmp_path / "out", "--schema", "other", "--proof", own_schema, "--command",
        f"{sys.executable} -c \"from mta.config import load_env; from mta.db import connect; "
        "connect('postgres', load_env()).scalar('SELECT other.joined()')\"")
    assert summary["unused_proof_cases"] == {
        "OTHER.X [jitter]": "gives a different result each run",
        "OTHER.X [commit]": "cannot run inside a transaction"}
    assert found["F12-jitter-1"]["status"] == "unproven"   # only the unusable case sees it
    assert found["F01-joined-1"]["status"] == "broken"     # 1 || 2 has no operator
    assert found["F12-rows_up_to-1"]["status"] == "missed"  # --schema sets the search path
    assert [s.split(":")[0] for s in summary["skipped_routines"]] == ["other.touch()"]


def test_gates_bug_that_will_not_install_is_not_scored(shop):
    prover = connect("postgres", load_env())
    try:
        good = mutants(prover, "mta")[0][0]
        broken = replace(good, mutated_sql=good.mutated_sql.replace("BEGIN", "BEGIN IF", 1))
        verdicts = prove(prover, [broken], load_suite(STRONG)).verdicts
    finally:
        prover.close()
    assert verdicts == {good.id: "invalid"}


def one_case(directory, query, schema="other"):
    directory.mkdir()
    (directory / "x.test.yaml").write_text(
        f"object: X\nschema: {schema.upper()}\ncases:\n"
        f'  - {{id: a, source_sql: "SELECT 1 FROM dual", target_sql: "{query}"}}\n')
    return str(directory)


def test_gates_now_does_not_make_a_harmless_change_look_real(shop, tmp_path):
    sql("CREATE SCHEMA other",
        "CREATE FUNCTION other.stamp(p int) RETURNS text LANGUAGE plpgsql AS "
        "$$ BEGIN IF p < 0 THEN RETURN 'neg'; END IF; RETURN now()::text; END $$")
    try:
        proof = one_case(tmp_path / "proof", "SELECT other.stamp(5)")
        engine = connect("postgres", load_env(), schema="other")
        try:
            planted = mutants(engine, "other")[0]
            proven = prove(engine, planted, load_suite(proof))
        finally:
            engine.close()
    finally:
        sql("DROP SCHEMA other CASCADE")
    assert proven.verdicts == {"F12-stamp-1": "unproven"} and proven.unused == {}


def test_gates_proof_cases_that_raise_are_listed(shop, tmp_path):
    proof = tmp_path / "proof"
    proof.mkdir()
    for path in (shop / "tests" / "strong").iterdir():
        (proof / path.name).write_text(path.read_text())
    (proof / "typo.test.yaml").write_text(
        'object: T\nschema: MTA\ncases: [{id: a, source_sql: "SELECT 1 FROM dual", '
        'target_sql: "SELECT no_such_function()"}]\n')
    _, summary, _ = audit(tmp_path / "out", *suite_args(WEAK, proof=str(proof)))
    assert summary["raising_proof_cases"] == {"MTA.T [a]": "42883"}


def test_gates_too_many_unproven_bugs_fail_the_run(shop, tmp_path):
    code, summary, _ = audit(tmp_path, *suite_args(STRONG, proof=WEAK), "--max-unproven", "5")
    assert code == 1 and summary["unproven"] == 19
    assert any("unproven" in w for w in summary["warnings"])
    assert summary["run"]["proof"] == WEAK and summary["run"]["postgres"]


def test_gates_out_that_is_a_file_is_rejected_before_the_audit(shop, tmp_path, capsys):
    target = tmp_path / "file"
    target.write_text("x")
    assert main(["run", "--out", str(target), *suite_args(WEAK)]) == 2
    assert "not a directory" in capsys.readouterr().err


@pytest.fixture
def broken_kinds(shop):
    sql("CREATE SCHEMA other",
        "CREATE FUNCTION other.same(p int) RETURNS int LANGUAGE plpgsql AS "
        "$$ BEGIN IF p < 0 THEN RETURN 0; END IF; RETURN p; END $$",
        # Reads the clock to the second, after waiting long enough for the second to change.
        "CREATE FUNCTION other.zclock() RETURNS text LANGUAGE plpgsql AS $$ BEGIN "
        "PERFORM pg_sleep(0.4); RETURN to_char(clock_timestamp(), 'HH24:MI:SS'); END $$",
        "CREATE FUNCTION other.approve(p int) RETURNS text LANGUAGE plpgsql AS $$ BEGIN "
        "IF p < 5 THEN RAISE EXCEPTION 'no' USING ERRCODE = 'insufficient_privilege'; END IF; "
        "RETURN 'ok'; END $$")
    yield
    sql("DROP SCHEMA other CASCADE")


def proof_of(mutant_id, *queries):
    engine = connect("postgres", load_env(), schema="other")
    try:
        chosen = [m for m in mutants(engine, "other")[0] if m.id == mutant_id]
        cases = [Case(f"c{i}", "function", {"source_sql": "x", "target_sql": q})
                 for i, q in enumerate(queries)]
        return chosen, prove(engine, chosen, cases)
    finally:
        engine.close()


def test_gates_a_case_reading_the_clock_never_counts(broken_kinds):
    # p < 0 and p <= 0 cannot differ for 5. Several runs, as the second ticks at random.
    results = [proof_of("F12-same-1", "SELECT other.same(5)", "SELECT other.zclock()")[1]
               for _ in range(8)]
    assert {r.verdicts["F12-same-1"] for r in results} == {"unproven"}
    assert any(r.unused == {"c1": "gives a different result each run"} for r in results)


def test_gates_an_error_raised_on_purpose_is_a_real_change(broken_kinds):
    _, proven = proof_of("F12-approve-1", "SELECT other.approve(5)")
    assert proven.verdicts == {"F12-approve-1": ""}


def test_gates_a_suite_case_that_moves_is_not_credited_with_a_catch(broken_kinds):
    engine = connect("postgres", load_env(), schema="other")
    try:
        chosen = [m for m in mutants(engine, "other")[0] if m.id == "F12-same-1"]
        case = Case("c", "function", {"source_sql": "x", "target_sql": "SELECT other.zclock()"})
        for _ in range(8):
            first = run_case(engine, case)
            if run_case(engine, case) == first:
                break
        try:
            suite = CaseSuite(engine, [case], {"c": first})
        except MtaError:
            return  # already moved on before any bug was planted: also right
        time.sleep(1.1)
        assert suite.judge(chosen[0]) == [] and "c" in suite.excluded
    finally:
        engine.close()


def test_gates_report_names_unplanted_faults_and_keeps_rows_on_one_line(tmp_path):
    mutant = Mutant("F12-f-1", "F12", "f", "mta.f()", 1, "a <\n b", "a <=\n b", "", "")
    summary = report.summarise(
        [Result(mutant, "missed", [])], "s", excluded={}, unused_proof={}, raising_proof={},
        skipped=[], self_proof=False, run={})
    text = report.markdown(summary)
    assert "| F12-f-1 | mta.f(), 1 | `a < b` | `a <= b` |" in text
    assert "| F12 | Range boundary | 1 | 0 | 1 | 0 |" in text
    assert "| F01 |" not in text and "No place was found to plant: F01 (NULL" in text
    assert report.NOTHING_CAUGHT in summary["warnings"]


def test_gates_a_name_that_is_also_a_plain_date_is_not_truncated(shop):
    sql("CREATE SCHEMA other", "CREATE TABLE other.a (due date, seen timestamp)",
        "CREATE TABLE other.b (due timestamp)",
        "CREATE FUNCTION other.f() RETURNS text LANGUAGE sql AS "
        "$$ SELECT due::text || (SELECT max(seen)::text FROM other.a) FROM other.a $$")
    try:
        engine = connect("postgres", load_env(), schema="other")
        try:
            planted = [m.after for m in mutants(engine, "other")[0] if m.fault == "F06"]
        finally:
            engine.close()
    finally:
        sql("DROP SCHEMA other CASCADE")
    assert len(planted) == 1 and "date_trunc('day', seen)" in planted[0]


@pytest.mark.parametrize("body, mutant_id", [
    ("SELECT string_agg(n::text, ',') FROM (SELECT seen, count(*) AS n FROM other.e "
     "GROUP BY seen) g", "F06-f-2"),
    ('SELECT string_agg(x, \',\') FROM (SELECT DISTINCT name COLLATE "C" AS x FROM other.e '
     'ORDER BY name COLLATE "C") g', "F08-f-1"),
])
def test_gates_a_query_that_only_fails_to_run_is_broken(body, mutant_id, shop):
    sql("CREATE SCHEMA other", "CREATE TABLE other.e (seen timestamp, name text)",
        "INSERT INTO other.e VALUES (localtimestamp, 'a')",
        f"CREATE FUNCTION other.f() RETURNS text LANGUAGE plpgsql AS "
        f"$f$ BEGIN RETURN ({body}); END $f$")
    try:
        engine = connect("postgres", load_env(), schema="other")
        try:
            chosen = [m for m in mutants(engine, "other")[0] if m.id == mutant_id]
            proven = prove(engine, chosen, [
                Case("c", "function", {"source_sql": "x", "target_sql": "SELECT other.f()"})])
        finally:
            engine.close()
    finally:
        sql("DROP SCHEMA other CASCADE")
    assert proven.verdicts == {mutant_id: "broken"}


def test_gates_a_name_that_is_also_a_date_parameter_or_variable_is_left_alone(shop):
    sql("CREATE SCHEMA other", "CREATE TABLE other.inv (due date, seen timestamp)",
        # a timestamp parameter named like a date column
        "CREATE FUNCTION other.after_due(due timestamp) RETURNS text LANGUAGE sql AS "
        "$$ SELECT max(i.due)::text FROM other.inv i $$",
        # a date parameter, and a date variable, named like a timestamp column
        "CREATE FUNCTION other.by_param(seen date) RETURNS text LANGUAGE sql AS "
        "$$ SELECT seen::text $$",
        "CREATE FUNCTION other.by_local() RETURNS text LANGUAGE plpgsql AS "
        "$$ DECLARE seen date := current_date; BEGIN RETURN seen::text; END $$",
        "CREATE FUNCTION other.reads() RETURNS text LANGUAGE sql AS "
        "$$ SELECT max(seen)::text FROM other.inv $$")
    try:
        engine = connect("postgres", load_env(), schema="other")
        try:
            planted = [m.id for m in mutants(engine, "other")[0] if m.fault == "F06"]
        finally:
            engine.close()
    finally:
        sql("DROP SCHEMA other CASCADE")
    assert planted == ["F06-reads-1"]


@pytest.mark.parametrize("routine, expected", [
    # an output parameter, or a result column, of type date named like a timestamp column
    ("other.f(OUT seen date, OUT label text) LANGUAGE plpgsql AS "
     "$$ BEGIN label := seen::text; END $$", []),
    ("other.f() RETURNS TABLE(seen date) LANGUAGE sql AS $$ SELECT seen::date FROM other.e $$",
     []),
    # an output before an input must not shift which name has which type
    ("other.f(OUT res date, p_at timestamp) LANGUAGE plpgsql AS "
     "$$ BEGIN res := p_at; res := res; END $$", ["res := date_trunc('day', p_at); res := res;"]),
])
def test_gates_output_parameters_decide_which_names_are_timestamps(routine, expected, shop):
    sql("CREATE SCHEMA other", "CREATE TABLE other.e (seen timestamp)",
        f"CREATE FUNCTION {routine}")
    try:
        engine = connect("postgres", load_env(), schema="other")
        try:
            planted = [m.after for m in mutants(engine, "other")[0] if m.fault == "F06"]
        finally:
            engine.close()
    finally:
        sql("DROP SCHEMA other CASCADE")
    assert [text.replace("BEGIN ", "").replace(" END", "") for text in planted] == expected
