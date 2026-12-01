"""Read test cases written in the `.test.yaml` format of aws-samples/sample-dbmig-aidlc."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .errors import MtaError
from .mutators import mask

# A case that ends its own transaction would keep its changes. In PostgreSQL any
# statement starting END or ABORT does that; in Oracle, DDL commits by itself.
_TRANSACTION = re.compile(r"\b(commit|rollback|savepoint)\b", re.I)
_PG_END = re.compile(r"(^|;)\s*(end|abort)\b", re.I)
_ORACLE_DDL = re.compile(
    r"(^|;|\bbegin\b)\s*(create|drop|alter|truncate|grant|revoke|rename)\b|"
    r"\bexecute\s+immediate\b|\bexec_ddl_statement\b|\bdbms_sql\b", re.I)


@dataclass(frozen=True)
class Case:
    key: str  # "SCHEMA.OBJECT [id]", unique across the suite
    kind: str  # "function" or "procedure"
    body: dict[str, Any]

    def signature(self) -> str:
        """What the case runs on PostgreSQL, whatever it is called."""
        body = self.body
        probes = [p["target_sql"] for p in body.get("verify") or []]
        sql = body["call_target"] if self.kind == "procedure" else body["target_sql"]
        return json.dumps([self.kind, " ".join(sql.split()),
                           [" ".join(p.split()) for p in probes],
                           str(body.get("compare") or "scalar"), bool(body.get("ordered"))])


def _require(mapping: Any, keys: tuple[str, ...], where: str) -> None:
    if not isinstance(mapping, dict):
        raise MtaError(f"{where}: expected a mapping, found {type(mapping).__name__}")
    missing = [k for k in keys if not isinstance(mapping.get(k), str) or not mapping[k].strip()]
    if missing:
        raise MtaError(f"{where}: missing {', '.join(missing)}")


def _validate(case: Case, where: str) -> None:
    compare = str(case.body.get("compare") or "scalar").strip().lower()
    if compare not in ("scalar", "resultset"):
        raise MtaError(f"{where}: compare must be scalar or resultset, not {compare!r}")
    if case.kind == "function":
        _require(case.body, ("source_sql", "target_sql"), where)
        sql = [case.body["source_sql"], case.body["target_sql"]]
    elif case.kind == "procedure":
        _require(case.body, ("call_source", "call_target"), where)
        sql = [case.body["call_source"], case.body["call_target"]]
        probes = case.body.get("verify") or []
        if not isinstance(probes, list):
            raise MtaError(f"{where}: verify must be a list")
        for probe in probes:
            _require(probe, ("name", "source_sql", "target_sql"), f"{where} verify")
            sql += [probe["source_sql"], probe["target_sql"]]
    else:
        raise MtaError(f"{where}: type must be function or procedure, not {case.kind!r}")
    targets = {case.body.get("target_sql"), case.body.get("call_target")}
    targets |= {p.get("target_sql") for p in case.body.get("verify") or []}
    for statement in sql:
        masked = mask(statement)
        ends = _PG_END if statement in targets else _ORACLE_DDL
        if _TRANSACTION.search(masked) or ends.search(masked):
            raise MtaError(f"{where}: transaction control is not allowed in a case: {statement}")


def load_suite(directory: Path | str) -> list[Case]:
    cases: list[Case] = []
    for path in sorted(Path(directory).rglob("*.test.yaml")):
        try:
            spec = yaml.safe_load(path.read_text()) or {}
        except (yaml.YAMLError, UnicodeDecodeError) as exc:
            raise MtaError(f"{path}: not valid YAML: {exc}") from exc
        _require(spec, (), str(path))
        listed = spec.get("cases") or []
        if not isinstance(listed, list):
            raise MtaError(f"{path}: cases must be a list")
        obj = f"{spec.get('schema')}.{spec.get('object')}"
        default_kind = str(spec.get("type") or "function").strip().lower()
        for number, body in enumerate(listed, 1):
            _require(body, (), f"{path} case {number}")
            kind = str(body.get("type") or default_kind).strip().lower()
            case = Case(f"{obj} [{body.get('id', '?')}]", kind, body)
            _validate(case, f"{path} case {number}")
            cases.append(case)
    if not cases:
        raise MtaError(f"no test cases found under {directory}")
    keys = [c.key for c in cases]
    repeated = sorted({k for k in keys if keys.count(k) > 1})
    if repeated:
        raise MtaError(f"duplicate case ids: {', '.join(repeated)}")
    return cases
