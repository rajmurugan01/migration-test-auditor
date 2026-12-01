"""The audit result as JSON for machines and Markdown for people."""
from __future__ import annotations

import json
from pathlib import Path

from .audit import BROKEN, CAUGHT, INVALID, MISSED, UNPROVEN, Result
from .mutators import FAULTS, GENERAL

NOT_COUNTED = {
    UNPROVEN: "no change seen on the proof inputs",
    BROKEN: "the planted routine only fails to run",
    INVALID: "would not install",
}
GROUPS = {
    "migration": "Oracle-to-PostgreSQL differences",
    "general": "General boundary and arithmetic checks",
}
SELF_PROOF = ("The proof inputs are all part of the audited suite, so bugs it cannot see are "
              "not counted. This rate is inflated and says little.")
NOTHING_CAUGHT = (
    "Nothing was caught, so this may not be a result at all. Check that your tests use the "
    "routines as installed in the database. Tests that install their own copy, even in a "
    "transaction they roll back, never see the planted bug.")
NOTHING_MISSED = ("Nothing was missed, but {} planted bugs are unproven and not counted. "
                  "Add proof inputs before relying on this rate.")


def _score(mutants: list[dict]) -> dict:
    caught = sum(m["status"] == CAUGHT for m in mutants)
    missed = sum(m["status"] == MISSED for m in mutants)
    scored = caught + missed
    return {"caught": caught, "missed": missed,
            "catch_rate": round(100 * caught / scored, 1) if scored else None}


def summarise(results: list[Result], suite: str, *, excluded: dict[str, str],
              unused_proof: dict[str, str], raising_proof: dict[str, str], skipped: list[str],
              self_proof: bool, run: dict) -> dict:
    mutants = [{
        "id": r.mutant.id, "fault": r.mutant.fault, "name": FAULTS[r.mutant.fault],
        "group": "general" if r.mutant.fault in GENERAL else "migration",
        "routine": r.mutant.signature, "line": r.mutant.line,
        "before": r.mutant.before, "after": r.mutant.after,
        "status": r.status, "caught_by": r.caught_by,
    } for r in results]
    warnings = [SELF_PROOF] if self_proof else []
    unproven = sum(m["status"] == UNPROVEN for m in mutants)
    if _score(mutants)["caught"] == 0 and any(m["status"] == MISSED for m in mutants):
        warnings.append(NOTHING_CAUGHT)
    if unproven and not any(m["status"] == MISSED for m in mutants):
        warnings.append(NOTHING_MISSED.format(unproven))
    return {
        "suite": suite,
        "run": run,
        "faults_without_a_site": [f for f in FAULTS if not any(m["fault"] == f for m in mutants)],
        "warnings": warnings,
        "raising_proof_cases": raising_proof,
        **_score(mutants),
        **{status: sum(m["status"] == status for m in mutants) for status in NOT_COUNTED},
        "groups": {g: _score([m for m in mutants if m["group"] == g]) for g in GROUPS},
        "self_proof": self_proof,
        "excluded_cases": excluded,
        "unused_proof_cases": unused_proof,
        "skipped_routines": skipped,
        "mutants": mutants,
    }


def rate(score: dict) -> str:
    return "n/a" if score["catch_rate"] is None else f"{score['catch_rate']}%"


def score_line(score: dict) -> str:
    return f"caught {score['caught']} of {score['caught'] + score['missed']} ({rate(score)})"


def not_counted(summary: dict) -> str:
    return ", ".join(f"{summary[s]} ({why})" for s, why in NOT_COUNTED.items())


def one_line(text: str) -> str:
    return " ".join(text.split())


def _cell(text: str) -> str:
    return one_line(text).replace("|", "\\|")


def no_site(summary: dict) -> str:
    listed = ", ".join(f"{f} ({FAULTS[f]})" for f in summary["faults_without_a_site"])
    return f"No place was found to plant: {listed}. Nothing is known about these." if listed else ""


def markdown(summary: dict) -> str:
    lines = ["# Migration test audit", "", f"Suite: `{summary['suite']}`", ""]
    lines += [f"{name.replace('_', ' ')}: {value}  " for name, value in summary["run"].items()
              if value] + [""]
    for warning in summary["warnings"]:
        lines += [f"**Warning.** {warning}", ""]
    lines += ["| Planted bugs | Result |", "|---|---|"]
    lines += [f"| {title} | {score_line(summary['groups'][g])} |" for g, title in GROUPS.items()]
    lines += [f"| **All** | **{score_line(summary)}** |", "",
              f"Not counted: {not_counted(summary)}.", ""]
    for title, entries in (
            ("Test cases left out", summary["excluded_cases"]),
            ("Proof cases not used", summary["unused_proof_cases"]),
            ("Proof cases that raise on the unchanged routines", summary["raising_proof_cases"])):
        if entries:
            lines += [f"## {title}", ""] + [f"- `{k}`: {why}" for k, why in entries.items()] + [""]
    if summary["skipped_routines"]:
        lines += ["## Routines nothing was planted in", ""]
        lines += [f"- `{s}`" for s in summary["skipped_routines"]] + [""]
    lines += ["| Fault | Name | Planted | Caught | Missed | Not counted |",
              "|---|---|---|---|---|---|"]
    for fault, name in FAULTS.items():
        rows = [m for m in summary["mutants"] if m["fault"] == fault]
        if not rows:
            continue
        caught = sum(m["status"] == CAUGHT for m in rows)
        missed = sum(m["status"] == MISSED for m in rows)
        lines.append(f"| {fault} | {name} | {len(rows)} | {caught} | {missed} | "
                     f"{len(rows) - caught - missed} |")
    if no_site(summary):
        lines += ["", no_site(summary)]
    sections = [("Bugs your tests missed", MISSED), ("Bugs your tests caught", CAUGHT)]
    sections += [(f"Not counted: {why}", status) for status, why in NOT_COUNTED.items()]
    for title, status in sections:
        rows = [m for m in summary["mutants"] if m["status"] == status]
        if not rows:
            continue
        lines += ["", f"## {title}", "",
                  "| Mutant | Routine, line | Original | Planted | Caught by |",
                  "|---|---|---|---|---|"]
        for m in rows:
            by = ", ".join(m["caught_by"])
            lines.append(f"| {m['id']} | {m['routine']}, {m['line']} | `{_cell(m['before'])}` | "
                         f"`{_cell(m['after'])}` | {_cell(by)} |")
    return "\n".join(lines) + "\n"


def write(summary: dict, directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    as_json, as_md = directory / "audit.json", directory / "audit.md"
    as_json.write_text(json.dumps(summary, indent=1) + "\n")
    as_md.write_text(markdown(summary))
    return as_md, as_json
