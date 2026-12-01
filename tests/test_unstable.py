"""A case found to be unstable late must count for no planted bug. Stubbed, so exact."""
from contextlib import nullcontext

from mta import audit
from mta.cases import Case
from mta.routines import Mutant


class FakeEngine:
    error = ValueError

    def execute(self, sql):
        pass

    def rollback(self):
        pass


def mutant(name):
    return Mutant(name, "F12", "f", "mta.f()", 1, "", "", "", "")


CASE = Case("c", "function", {})


def _by_case(values):
    feeds = {key: iter(found) for key, found in values.items()}
    return lambda engine, case: {"value": next(feeds[case.key])}


def test_gates_proof_takes_back_a_case_that_moves_later(monkeypatch):
    # bug a: original, original, planted (differs), original again (same): looks real.
    # bug b: the same case now disagrees with itself, so it proves nothing for either.
    steady = Case("s", "function", {})
    monkeypatch.setattr(audit, "_outcome", _by_case({"c": [1, 1, 2, 1, 1, 9],
                                                     "s": [0, 0, 0, 0, 0, 0]}))
    proven = audit.prove(FakeEngine(), [mutant("a"), mutant("b")], [CASE, steady])
    assert proven.verdicts == {"a": "unproven", "b": "unproven"}
    assert proven.unused == {"c": audit.UNSTABLE}


def test_gates_suite_takes_back_catches_by_a_case_that_moves_later(monkeypatch):
    suite = audit.CaseSuite.__new__(audit.CaseSuite)
    suite.engine, suite.cases, suite.excluded = FakeEngine(), [CASE], {}
    monkeypatch.setattr(audit, "planted", lambda engine, m: nullcontext())
    # bug a: fails planted, passes without. bug b: fails planted and still fails without.
    answers = iter([False, True, False, False])
    suite._passes = lambda case: next(answers)
    results = audit.audit([mutant("a"), mutant("b")], {"a": "", "b": ""}, suite)
    assert [(r.status, r.caught_by) for r in results] == [("missed", []), ("missed", [])]
    assert suite.excluded == {"c": audit.UNSTABLE}


def test_gates_proof_lists_a_case_that_disagrees_with_itself(monkeypatch):
    # Differs between its first two runs and then happens to agree: still not repeatable.
    steady = Case("s", "function", {})
    monkeypatch.setattr(audit, "_outcome", _by_case({"c": [1, 2, 1, 1], "s": [0, 0, 0]}))
    proven = audit.prove(FakeEngine(), [mutant("a")], [CASE, steady])
    assert proven.unused == {"c": audit.UNSTABLE}
