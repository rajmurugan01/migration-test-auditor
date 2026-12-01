"""Run one case on one engine and record what happened.

An outcome is {"value": ...}, {"rows": [...], "ordered": bool},
{"probes": {name: [before, after]}} or {"error": "<ORA code or SQLSTATE>"}.
Errors are outcomes: "Oracle raises, the conversion does not" is a difference.
"""
from __future__ import annotations

from .cases import Case
from .db import Engine
from .errors import MtaError
from .values import encode


def run_case(engine: Engine, case: Case) -> dict:
    side = "source" if engine.name == "oracle" else "target"
    body = case.body
    engine.begin_case()
    try:
        if case.kind == "procedure":
            probes = body.get("verify") or []
            before = {p["name"]: encode(engine.scalar(p[f"{side}_sql"])) for p in probes}
            engine.execute(body[f"call_{side}"])
            return {"probes": {p["name"]: [before[p["name"]],
                                           encode(engine.scalar(p[f"{side}_sql"]))]
                               for p in probes}}
        if str(body.get("compare") or "scalar").strip().lower() == "resultset":
            rows = [[encode(v) for v in r] for r in engine.rows(body[f"{side}_sql"])]
            return {"rows": rows, "ordered": bool(body.get("ordered"))}
        return {"value": encode(engine.scalar(body[f"{side}_sql"]))}
    except engine.error as exc:
        return {"error": engine.error_code(exc)}
    finally:
        try:
            engine.end_case()
        except engine.error as exc:
            raise MtaError(f"could not undo case {case.key} ({exc}). Does it end its own "
                           "transaction, or did the connection drop?") from exc
