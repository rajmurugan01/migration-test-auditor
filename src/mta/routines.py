"""Read converted routines from PostgreSQL and build one mutant per planted bug."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .db import Engine
from .errors import MtaError
from .mutators import edits

_BODY = re.compile(r"\bAS (\$\w*\$)(.*)\1", re.S)


@dataclass(frozen=True)
class Mutant:
    id: str
    fault: str
    routine: str
    signature: str  # schema-qualified, with argument types: tells overloads apart
    line: int  # line within the routine body
    before: str
    after: str
    original_sql: str
    mutated_sql: str


def definition(engine: Engine, signature: str) -> str | None:
    """The routine as the server holds it now, or None if it no longer exists."""
    quoted = signature.replace("'", "''")
    return engine.scalar(f"SELECT pg_get_functiondef(to_regprocedure('{quoted}'))")


def mutants(engine: Engine, schema: str) -> tuple[list[Mutant], list[str]]:
    """The bugs that can be planted, and the routines nothing can be planted in."""
    if not re.fullmatch(r"\w+", schema):
        raise MtaError(f"not a schema name: {schema!r}")
    columns = engine.rows(
        "SELECT column_name, bool_and(data_type LIKE 'timestamp%'), "
        "       bool_or(data_type LIKE 'timestamp%') FROM information_schema.columns "
        f"WHERE table_schema = '{schema}' GROUP BY column_name")
    # F06 matches by name, so a name that is anything else somewhere is left alone.
    timestamps = {name for name, only, _ in columns if only}
    otherwise = {name for name, only, _ in columns if not only}
    found = engine.rows(
        "SELECT p.proname, "
        "       format('%I.%I(%s)', n.nspname, p.proname, oidvectortypes(p.proargtypes)), "
        "       pg_get_functiondef(p.oid), "
        # every argument, input and output: proargtypes alone leaves out OUT and TABLE
        "       ARRAY(SELECT p.proargnames[a.n] FROM unnest(coalesce(p.proallargtypes, "
        "             p.proargtypes::oid[])) WITH ORDINALITY AS a(t, n) "
        "             WHERE format_type(a.t, NULL) LIKE 'timestamp%'), "
        "       ARRAY(SELECT p.proargnames[a.n] FROM unnest(coalesce(p.proallargtypes, "
        "             p.proargtypes::oid[])) WITH ORDINALITY AS a(t, n) "
        "             WHERE format_type(a.t, NULL) NOT LIKE 'timestamp%'), "
        "       p.prorettype IN ('trigger'::regtype, 'event_trigger'::regtype) "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "JOIN pg_language l ON l.oid = p.prolang "
        f"WHERE n.nspname = '{schema}' AND l.lanname IN ('plpgsql', 'sql') "
        "AND p.prokind IN ('f', 'p') ORDER BY 1, 2")
    engine.rollback()
    result: list[Mutant] = []
    skipped: list[str] = []
    counts: dict[tuple[str, str], int] = {}
    for name, signature, source, ts_params, other_params, is_trigger in found:
        match = _BODY.search(source)
        if is_trigger or not match:
            reason = "trigger function" if is_trigger else "body is not a quoted string"
            skipped.append(f"{signature}: {reason}")
            continue
        offset, body = match.start(2), match.group(2)
        names = (timestamps | set(ts_params or [])) - otherwise - set(other_params or [])
        for edit in edits(body, names - {None, ""}):
            number = counts[(edit.fault, name)] = counts.get((edit.fault, name), 0) + 1
            line_start = body.rfind("\n", 0, edit.start) + 1
            line_end = body.find("\n", edit.end)
            line_end = len(body) if line_end < 0 else line_end
            changed = body[line_start:edit.start] + edit.replacement + body[edit.end:line_end]
            a, b = offset + edit.start, offset + edit.end
            result.append(Mutant(
                f"{edit.fault}-{name}-{number}", edit.fault, name, signature,
                body.count("\n", 0, edit.start) + 1,
                body[line_start:line_end].strip(), changed.strip(),
                source, source[:a] + edit.replacement + source[b:]))
    return sorted(result, key=lambda m: (m.fault, m.routine, m.signature, m.line)), skipped
