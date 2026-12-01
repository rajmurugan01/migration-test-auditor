"""Plant each bug, prove it changes behaviour, then ask the test suite to find it."""
from __future__ import annotations

import os
import signal
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

from .cases import Case
from .compare import passes
from .db import Copies, Engine
from .errors import MtaError
from .outcome import run_case
from .routines import Mutant, definition
from .values import strict

# caught, missed: scored. unproven: no change seen on the proof inputs.
# broken: the planted routine only fails to run. invalid: it would not install.
CAUGHT, MISSED, UNPROVEN, BROKEN, INVALID = "caught", "missed", "unproven", "broken", "invalid"

IN_TRANSACTION = "2D000"  # a routine that commits cannot run inside our transaction
UNSTABLE = "gives a different result each run"


def cannot_run(outcome: dict) -> bool:
    """PostgreSQL's class 42, syntax and access rules: the changed routine cannot run.
    Except 42501, permission denied, which code raises on purpose."""
    code = str(outcome.get("error", ""))
    return code.startswith("42") and code != "42501"


@dataclass
class Result:
    mutant: Mutant
    status: str
    caught_by: list[str]


@contextmanager
def planted(engine: Engine, mutant: Mutant):
    """The mutant exists only inside an open transaction, which is always rolled back."""
    engine.rollback()
    try:
        engine.execute(mutant.mutated_sql)
        yield
    finally:
        engine.rollback()


@dataclass
class Proof:
    verdicts: dict[str, str]  # mutant id -> "" if it counts, else why not
    unused: dict[str, str]    # proof case -> why it was not used
    raising: dict[str, str]   # proof case -> the error it raises on the unchanged routines


def _outcome(engine: Engine, case: Case) -> dict:
    return strict(run_case(engine, case))


def prove(engine: Engine, mutants: list[Mutant], proof: list[Case]) -> Proof:
    """Original, planted, original again, inside one transaction.

    Whatever is fixed for a transaction, such as now(), is the same for all three. A
    difference counts only if the original still gives its first result afterwards; a
    case that has moved on, such as one reading the clock, is dropped altogether.
    """
    result = Proof({}, {}, {})
    differences: dict[str, dict[str, dict]] = {}
    for mutant in mutants:
        engine.rollback()
        try:
            before = {}
            for case in proof:
                if case.key in result.unused:
                    continue
                first, second = _outcome(engine, case), _outcome(engine, case)
                if first != second:
                    result.unused[case.key] = UNSTABLE
                elif first.get("error") == IN_TRANSACTION:
                    result.unused[case.key] = "cannot run inside a transaction"
                else:
                    before[case.key] = first
                    if "error" in first:
                        result.raising[case.key] = first["error"]
            if not before:
                raise MtaError("no proof case gives a repeatable result; nothing can be proven")
            engine.execute("SAVEPOINT mta_planted")
            try:
                engine.execute(mutant.mutated_sql)
            except engine.error:
                result.verdicts[mutant.id] = INVALID
                continue
            during = {c.key: _outcome(engine, c) for c in proof if c.key in before}
            engine.execute("ROLLBACK TO SAVEPOINT mta_planted")
            differences[mutant.id] = {}
            for case in proof:
                if case.key in during and during[case.key] != before[case.key]:
                    if _outcome(engine, case) == before[case.key]:
                        differences[mutant.id][case.key] = during[case.key]
                    else:
                        result.unused[case.key] = UNSTABLE
        finally:
            engine.rollback()
    # Only now, so that a case found unstable late counts for no planted bug at all.
    for mutant_id, found in differences.items():
        changed = [o for key, o in found.items() if key not in result.unused]
        if not changed:
            result.verdicts[mutant_id] = UNPROVEN
        elif all(cannot_run(o) for o in changed):
            result.verdicts[mutant_id] = BROKEN
        else:
            result.verdicts[mutant_id] = ""
    if proof and all(c.key in result.unused for c in proof):
        raise MtaError("no proof case gives a repeatable result; nothing can be proven")
    return result


class CaseSuite:
    """A `.test.yaml` suite, judged case by case against the Oracle reference."""

    def __init__(self, engine: Engine, cases: list[Case], reference: dict):
        missing = [c.key for c in cases if c.key not in reference]
        if missing:
            raise MtaError(f"not in the reference, run `mta record` again: {', '.join(missing)}")
        self.engine, self.reference = engine, reference
        self.cases, self.excluded = [], {}
        for case in cases:
            first, second = run_case(engine, case), run_case(engine, case)
            if strict(first) != strict(second):
                self.excluded[case.key] = UNSTABLE
            elif not passes(reference[case.key], first):
                self.excluded[case.key] = "does not pass on the unchanged routines"
            else:
                self.cases.append(case)
        if not self.cases:
            raise MtaError("no test case passes on the unchanged routines; nothing to audit")

    def _passes(self, case: Case) -> bool:
        return passes(self.reference[case.key], run_case(self.engine, case))

    def judge(self, mutant: Mutant) -> list[str]:
        """The cases that fail with the bug planted and pass again without it."""
        with planted(self.engine, mutant):
            failed = [c for c in self.cases if c.key not in self.excluded and not self._passes(c)]
        caught = []
        for case in failed:
            self.engine.rollback()
            if self._passes(case):
                caught.append(case.key)
            else:
                self.excluded[case.key] = UNSTABLE
        self.engine.rollback()
        return caught


class CommandSuite:
    """Any test command. A non-zero exit or a timeout means the planted bug was caught.

    Each run gets a fresh copy of the database, named in MTA_DATABASE and PGDATABASE,
    with the bug committed in the copy only.
    """

    excluded: dict[str, str] = {}

    def __init__(self, copies: Copies, connect: Callable[[str], Engine], schema: str,
                 command: str, timeout: int):
        self.copies, self.connect = copies, connect
        self.command, self.timeout = command, timeout
        for _ in range(2):  # a command that only works once would "catch" everything
            self._must_pass("must pass twice on the unchanged routines, and did not")
        # With the schema hidden in the copy, a command that tests the copy has to fail.
        engine = connect(copies.fresh())
        try:
            engine.execute(f'ALTER SCHEMA "{schema}" RENAME TO "{schema}_hidden"')
            engine.commit()
        finally:
            engine.close()
        if self._run()[0]:
            raise MtaError(
                f"the test command still passes with schema {schema} hidden in the audit copy, "
                "so it is not testing the copy. It must connect to the database named in "
                "MTA_DATABASE or PGDATABASE, and must not deploy the routines itself.")

    def _must_pass(self, what: str) -> None:
        self.copies.fresh()
        passed, output = self._run()
        if not passed:
            raise MtaError(f"the test command {what}:\n{output[-2000:]}")

    def _run(self) -> tuple[bool, str]:
        """(passed, output). Output goes to a file, so a stray child cannot block us."""
        env = {**os.environ, "MTA_DATABASE": self.copies.work, "PGDATABASE": self.copies.work}
        with tempfile.TemporaryFile() as output:
            # Its own process group, so that everything the shell started can be stopped.
            process = subprocess.Popen(self.command, shell=True, stdout=output, env=env,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            try:
                code = process.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                code = None
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                process.wait()
            output.seek(0)
            text = output.read().decode("utf-8", "replace")
        if code is None:
            text += f"\n(stopped after {self.timeout} seconds)"
        return code == 0, text

    def _definition(self, signature: str) -> str | None:
        engine = self.connect(self.copies.work)  # the command may have ended every session
        try:
            return definition(engine, signature)
        finally:
            engine.close()

    def judge(self, mutant: Mutant) -> list[str]:
        engine = self.connect(self.copies.fresh())
        try:
            engine.execute(mutant.mutated_sql)
            engine.commit()
            installed = definition(engine, mutant.signature)
        finally:
            engine.close()
        passed, _ = self._run()
        if self._definition(mutant.signature) != installed:
            raise MtaError(f"your command replaced {mutant.signature} while it ran, so the "
                           "planted bug was never tested. Remove the deployment step from it.")
        if passed:
            return []
        self._must_pass(f"also fails on an unchanged copy after {mutant.signature}, so its "
                        "failures cannot be trusted. Tests must be repeatable")
        return ["test command"]


def audit(mutants: list[Mutant], verdicts: dict[str, str], suite) -> list[Result]:
    caught = {m.id: suite.judge(m) for m in mutants if not verdicts[m.id]}
    results = []
    for mutant in mutants:
        if verdicts[mutant.id]:
            results.append(Result(mutant, verdicts[mutant.id], []))
            continue
        # A case found unstable late is taken back from every bug it seemed to catch.
        by = [key for key in caught[mutant.id] if key not in suite.excluded]
        results.append(Result(mutant, CAUGHT if by else MISSED, by))
    return results
