"""Pattern rules: what they must change, and what they must leave alone."""
import pytest

from mta.mutators import GENERAL, edits


def planted(body, ts=frozenset()):
    return [(e.fault, body[:e.start] + e.replacement + body[e.end:]) for e in edits(body, ts)]


def test_gates_comments_and_strings_are_never_changed():
    body = "-- round(x) LIMIT 1 RAISE; a < b\n/* INTO STRICT */ SELECT 'trunc( COLLATE \"C\" <';"
    assert planted(body) == []


def test_gates_operators_that_are_not_range_boundaries():
    assert planted("x := a <> b; PERFORM f(p => 1); y := j->>'k';") == []


def test_gates_each_comparison_is_swapped():
    assert [text for _, text in planted("a >= b AND c < d")] == [
        "a > b AND c < d", "a >= b AND c <= d"]


def test_gates_insert_column_list_keeps_its_names():
    body = "INSERT INTO log (logged_at) VALUES (x);"
    assert planted(body, {"logged_at"}) == []


def test_gates_nested_default_is_unwrapped():
    assert planted("v := coalesce(upper(a), '');") == [("F02", "v := upper(a);")]
    assert planted("v := b || coalesce(upper(a), '');") == [("F01", "v := b || upper(a);")]
    assert planted("v := coalesce(a, 0);") == []


@pytest.mark.parametrize("body", [
    "x := E'it\\'s'; y := 'a < b';",
    "/* outer /* inner */ a < b */",
    "q := $m$ a < b; RAISE; $m$;",
    "SELECT a @> b, a <@ b, a <-> b, a ~>~ b, a << b, a >> b;",
    'ORDER BY code COLLATE "POSIX"',
])
def test_gates_text_that_must_not_change(body):
    assert planted(body) == []


def test_gates_quoted_identifier_does_not_hide_the_line():
    assert planted('SELECT "a--b" FROM t WHERE x < 1') == [
        ("F12", 'SELECT "a--b" FROM t WHERE x <= 1')]


def test_gates_comments_inside_arguments_are_left_outside():
    assert planted("v := coalesce(a -- c\n, '');") == [("F02", "v := a;")]
    assert [t for _, t in planted("(SELECT 1 LIMIT n -- rows\n)")] == [
        "(SELECT 1 LIMIT (n) + 1 -- rows\n)",
        "(SELECT 1 LIMIT greatest((n) - 1, 0) -- rows\n)"]


@pytest.mark.parametrize("body", [
    "DECLARE v t.placed_at%TYPE; BEGIN END",
    "BEGIN placed_at := now(); END",
    "BEGIN placed_at = now(); END",
    "SELECT 1 AS placed_at;",
    "SELECT x INTO placed_at FROM t;",
    "UPDATE t SET placed_at = x;",
])
def test_gates_timestamp_names_that_are_not_read(body):
    assert planted(body, {"placed_at"}) == []


def test_gates_timestamp_read_in_a_comparison():
    assert planted("SELECT 1 FROM t WHERE placed_at = x", {"placed_at"}) == [
        ("F06", "SELECT 1 FROM t WHERE date_trunc('day', placed_at) = x")]


def test_gates_limit_inside_a_cursor_loop_ends_at_loop():
    assert [t for _, t in planted("FOR r IN SELECT v FROM t LIMIT 1 LOOP s := r.v; END LOOP")] == [
        "FOR r IN SELECT v FROM t LIMIT (1) + 1 LOOP s := r.v; END LOOP",
        "FOR r IN SELECT v FROM t LIMIT greatest((1) - 1, 0) LOOP s := r.v; END LOOP"]


def test_gates_two_casts_around_a_division_are_one_bug():
    assert planted("v := a::numeric / b::numeric;") == [("F03", "v := a / b;")]


def test_gates_a_truncated_value_is_not_truncated_again():
    assert planted("v := date_trunc('day', placed_at);", {"placed_at"}) == []


def test_gates_swallowed_exception_is_a_general_check():
    assert "F11" in GENERAL
