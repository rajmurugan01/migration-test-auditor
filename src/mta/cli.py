"""Command line: setup, record, check, mutate, run."""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from pathlib import Path

from . import report
from .audit import CaseSuite, CommandSuite, audit, prove
from .cases import load_suite
from .config import DEFAULT_SESSION_TZ, load_env
from .db import Copies, Oracle, connect, create_oracle_user, schema_of
from .errors import MtaError
from .outcome import run_case
from .routines import mutants
from .values import same, strict

REFERENCE_FORMAT = 2


def _scripts(project: Path, name: str) -> list[Path]:
    root = project / name
    found = sorted(root.glob("*.sql")) + sorted((root / "routines").glob("*.sql"))
    if not found:
        raise MtaError(f"no .sql scripts under {root}; nothing was changed")
    return found


def setup(args) -> int:
    """Load a project's schema, data and routines into both databases."""
    project = Path(args.project)
    scripts = {name: _scripts(project, name) for name in ("oracle", "postgres")}
    for path in scripts["oracle"]:
        Oracle.statements(path)  # reject a malformed script before anything is dropped
    env = load_env()
    schema = schema_of(env)
    engines = {}
    try:
        # PostgreSQL is looked at first, so that a refused setup has created no Oracle user.
        engines["postgres"] = connect("postgres", env, args.session_tz)
        held = len(engines["postgres"].objects())
        if held and not args.yes:
            raise MtaError(f"schema {schema} already holds {held} PostgreSQL objects, which "
                           "would be dropped. Re-run with --yes to replace them.")
        create_oracle_user(env)
        for name in ("oracle",):
            engines[name] = connect(name, env, args.session_tz)
        existing = {name: len(engine.objects()) for name, engine in engines.items()}
        if any(existing.values()) and not args.yes:
            raise MtaError(
                f"schema {schema} already holds {existing['oracle']} Oracle and "
                f"{existing['postgres']} PostgreSQL objects, which would be dropped. "
                "Re-run with --yes to replace them.")
        engines["postgres"].rollback()
        # PostgreSQL first: its changes are committed only after Oracle has loaded too.
        for name in ("postgres", "oracle"):
            engine, current = engines[name], None
            try:
                engine.reset()
                for current in scripts[name]:
                    engine.load(current)
                current = "validation"
                engine.check_valid()
            except (engine.error, MtaError) as exc:
                partly = " Oracle is now partly loaded." if name == "oracle" else ""
                raise MtaError(f"{name}: {current}: {str(exc).strip()}{partly}") from exc
        for name in ("oracle", "postgres"):
            engines[name].commit()
            print(f"{name}: loaded {project / name}")
    finally:
        for engine in engines.values():
            engine.close()
    return 0


def _reference(path: Path) -> dict:
    if not path.is_file():
        raise MtaError(f"{path} not found; run `mta record` first")
    try:
        data = json.loads(path.read_text())
        if data["format"] != REFERENCE_FORMAT or not (data["session_tz"] and data["outcomes"]):
            raise KeyError("format")
    except (ValueError, KeyError, TypeError) as exc:
        raise MtaError(f"{path} is not a current reference file; run `mta record` again") from exc
    return data


def record(args) -> int:
    """Run every case on Oracle and store the outcomes: the reference."""
    cases = load_suite(args.suite)
    engine = connect("oracle", load_env(), args.session_tz, block_commits=True)
    try:
        version = engine.conn.version
        outcomes = {c.key: run_case(engine, c) for c in cases}
    finally:
        engine.close()
    out = Path(args.reference)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"format": REFERENCE_FORMAT, "session_tz": args.session_tz,
                               "oracle": version,
                               "outcomes": outcomes}, indent=1) + "\n")
    errors = {k: v["error"] for k, v in outcomes.items() if "error" in v}
    print(f"recorded {len(outcomes)} Oracle outcomes to {out}; {len(errors)} ended in an error")
    for key, code in errors.items():
        why = " (it tried to commit, which is blocked)" if code == "ORA-00034" else ""
        print(f"  error: {key}: {code}{why}")
    return 0


def check(args) -> int:
    """Compare the converted routines on PostgreSQL with the recorded reference."""
    cases = load_suite(args.suite)
    reference = _reference(Path(args.reference))
    engine = connect("postgres", load_env(), reference["session_tz"])
    problems = []
    try:
        for case in cases:
            if case.key not in reference["outcomes"]:
                problems.append(f"DIFF {case.key}: not in the reference")
                continue
            expected = strict(reference["outcomes"][case.key])
            actual = strict(run_case(engine, case))
            if "error" in expected and "error" in actual:
                problems.append(f"ERROR {case.key}: both engines raise "
                                f"({expected['error']}, {actual['error']}), so nothing is compared")
            elif not same(expected, actual):
                problems.append(f"DIFF {case.key}: oracle={expected} postgres={actual}")
    finally:
        engine.close()
    for line in problems:
        print(line)
    print(f"{len(cases) - len(problems)}/{len(cases)} cases match the Oracle reference")
    return 1 if problems else 0


def mutate(args) -> int:
    """List the bugs that can be planted in the converted routines."""
    env = load_env()
    schema = args.schema or schema_of(env)
    engine = connect("postgres", env, schema=schema)
    try:
        found, skipped = mutants(engine, schema)
    finally:
        engine.close()
    for m in found:
        print(f"{m.id} (line {m.line})\n  - {m.before}\n  + {m.after}")
    for line in skipped:
        print(f"nothing planted in {line}")
    print(f"{len(found)} mutants")
    return 0


def run(args) -> int:
    """Plant each bug in turn and report whether the tests catch it."""
    out = Path(args.out)
    if out.exists() and not out.is_dir():
        raise MtaError(f"--out {out} is not a directory")
    out.mkdir(parents=True, exist_ok=True)
    proof = load_suite(args.proof)
    cases = reference = None
    if args.suite:
        kind, directory = args.suite
        if kind != "dbmig":
            raise MtaError(f"unknown suite format {kind!r}; supported: dbmig")
        if not args.reference:
            raise MtaError("--suite needs --reference (the file `mta record` wrote for it)")
        cases, reference = load_suite(directory), _reference(Path(args.reference))
    self_proof = bool(cases) and \
        {c.signature() for c in proof} <= {c.signature() for c in cases}
    if self_proof and not args.allow_self_proof:
        raise MtaError("every proof case is also in the audited suite, so bugs the suite cannot "
                       "see would not be counted and the rate would be inflated. Pass --proof "
                       "with inputs the suite does not have, or --allow-self-proof.")
    if self_proof and args.min_catch is not None:
        raise MtaError("--min-catch means nothing when the suite is its own proof")

    # So that a stopped run still drops its database copies.
    for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
        signal.signal(number, lambda received, _: sys.exit(128 + received))
    env = load_env()
    schema = args.schema or schema_of(env)
    timezone = args.session_tz or (reference or {}).get("session_tz") or DEFAULT_SESSION_TZ

    def session(database=None, tz=DEFAULT_SESSION_TZ):
        return connect("postgres", env, tz, schema=schema, database=database)

    source = session()  # read only, and closed before the database is copied
    try:
        found, skipped = mutants(source, schema)
        versions = {"postgres": source.version(), "oracle": (reference or {}).get("oracle")}
    finally:
        source.close()
    if not found:
        raise MtaError(f"nothing to plant in schema {schema}")

    with Copies(env) as copies:
        # The proof runs in its own session, away from UTC, whatever the audited suite uses.
        prover = session(copies.fresh())
        try:
            proven = prove(prover, found, proof)
        finally:
            prover.close()
        if args.command_line:
            suite = CommandSuite(copies, session, schema, args.command_line, args.timeout)
            results, label = audit(found, proven.verdicts, suite), args.command_line
        else:
            engine = session(copies.fresh(), timezone)
            try:
                suite = CaseSuite(engine, cases, reference["outcomes"])
                results, label = audit(found, proven.verdicts, suite), f"dbmig {args.suite[1]}"
            finally:
                engine.close()
    summary = report.summarise(
        results, label, excluded=suite.excluded, unused_proof=proven.unused,
        raising_proof=proven.raising, skipped=skipped, self_proof=self_proof,
        run={"proof": args.proof, "schema": schema,
             "session_time_zone": "set by the command" if args.command_line else timezone,
             **versions})
    as_md, as_json = report.write(summary, out)
    for m in summary["mutants"]:
        if m["status"] != "caught":
            print(f"{m['status'].upper():9} {m['id']}: {report.one_line(m['after'])}")
    for title, entries in (("test case left out", summary["excluded_cases"]),
                           ("proof case not used", summary["unused_proof_cases"]),
                           ("proof case raises", summary["raising_proof_cases"])):
        for key, why in entries.items():
            print(f"{title}: {key}: {why}")
    for line in summary["skipped_routines"]:
        print(f"nothing planted in {line}")
    if report.no_site(summary):
        print(report.no_site(summary))
    for warning in summary["warnings"]:
        print(f"WARNING: {warning}")
    for group, title in report.GROUPS.items():
        print(f"{title}: {report.score_line(summary['groups'][group])}")
    print(f"All: {report.score_line(summary)}. Not counted: {report.not_counted(summary)}")
    print(f"report: {as_md} and {as_json}")
    if summary["catch_rate"] is None:
        print("no planted bug could be scored; check the proof inputs")
        return 2
    if report.NOTHING_CAUGHT in summary["warnings"]:
        return 2
    failed = 0
    if args.min_catch is not None and summary["catch_rate"] < args.min_catch:
        print(f"catch rate is below --min-catch {args.min_catch}")
        failed = 1
    if args.max_unproven is not None and summary["unproven"] > args.max_unproven:
        print(f"{summary['unproven']} unproven bugs, above --max-unproven {args.max_unproven}")
        failed = 1
    return failed


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="mta", description="Would your migration tests catch a bug?")
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, func):
        sub = commands.add_parser(name, help=func.__doc__)
        sub.set_defaults(func=func)
        return sub

    sub = command("setup", setup)
    sub.add_argument("--project", default="examples/shop")
    sub.add_argument("--yes", action="store_true", help="replace objects already in the schema")
    sub.add_argument("--session-tz", default=DEFAULT_SESSION_TZ)
    for name, func in (("record", record), ("check", check)):
        sub = command(name, func)
        sub.add_argument("--suite", required=True, help="directory of .test.yaml files")
        sub.add_argument("--reference", required=True, help="file of Oracle outcomes")
        if name == "record":
            sub.add_argument("--session-tz", default=DEFAULT_SESSION_TZ)
    sub = command("mutate", mutate)
    sub.add_argument("--schema", help="default: MTA_SCHEMA, or mta")
    sub = command("run", run)
    tests = sub.add_mutually_exclusive_group(required=True)
    tests.add_argument("--suite", nargs=2, metavar=("FORMAT", "DIR"), help="dbmig <directory>")
    tests.add_argument("--command", dest="command_line", help="any test command; exit code decides")
    sub.add_argument("--proof", required=True,
                     help=".test.yaml cases that show a planted bug changes behaviour")
    sub.add_argument("--reference", help="Oracle outcomes for the suite (needed with --suite)")
    sub.add_argument("--allow-self-proof", action="store_true")
    sub.add_argument("--schema", help="default: MTA_SCHEMA, or mta")
    sub.add_argument("--session-tz", help="session time zone for a dbmig suite")
    sub.add_argument("--timeout", type=int, default=120, help="seconds per command run")
    sub.add_argument("--out", default="reports")
    sub.add_argument("--min-catch", type=float, help="exit 1 below this catch rate (percent)")
    sub.add_argument("--max-unproven", type=int, help="exit 1 if more bugs than this are unproven")
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("mta: interrupted", file=sys.stderr)
        return 130
    except MtaError as exc:
        print(f"mta: error: {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        if os.environ.get("MTA_DEBUG"):
            raise
        print(f"mta: error: {type(exc).__name__}: {str(exc).strip()}\n"
              "(set MTA_DEBUG=1 for the traceback)", file=sys.stderr)
    return 2
