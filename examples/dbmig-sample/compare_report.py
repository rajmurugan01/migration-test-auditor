"""Check our rows and the results recorded on them against what the sample publishes.

    python examples/dbmig-sample/compare_report.py <sample clone> <reference of its tests>
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import seed  # noqa: E402


def _plain(value):
    """A recorded or published value as a number where possible, else as text."""
    if isinstance(value, dict):
        value = next(iter(value.values()))
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return str(value)


def differences(published: list[dict], recorded: dict[str, dict]) -> list[str]:
    found = []
    for result in published:
        key = f"{result['object']} [{result['case']}]"
        if key not in recorded:
            found.append(f"{key}: not recorded")
            continue
        mine, theirs = recorded[key], result["detail"]
        if "error" in mine:
            found.append(f"{key}: recorded the error {mine['error']}")
        elif "probes" in mine:
            if not isinstance(theirs, dict) or set(mine["probes"]) != set(theirs):
                found.append(f"{key}: probes differ from the published ones")
                continue
            for name, (before, after) in mine["probes"].items():
                delta = _plain(after) - _plain(before)
                expected = _plain(theirs[name]["source_delta"])
                if delta != expected:
                    found.append(f"{key} {name}: recorded {delta}, published {expected}")
        elif "source" not in theirs or _plain(mine.get("value")) != _plain(theirs["source"]):
            found.append(f"{key}: recorded {_plain(mine.get('value'))}, "
                         f"published {theirs.get('source')}")
    extra = set(recorded) - {f"{r['object']} [{r['case']}]" for r in published}
    return found + [f"{key}: not in the published report" for key in sorted(extra)]


def published_rows(prompt: str) -> dict[str, list[dict[str, str]]]:
    """The "SAMPLED REAL DATA" tables of a test prompt."""
    found: dict[str, list[dict[str, str]]] = {}
    if "--- SAMPLED REAL DATA" not in prompt:
        return found
    block = prompt.split("--- SAMPLED REAL DATA", 1)[1]
    table, columns = None, []
    for line in block.splitlines()[1:]:
        header = re.match(r"### (\w+)\s+\(columns: (.*)\)", line)
        if header:
            table, columns = header.group(1).lower(), header.group(2).lower().split(", ")
            found[table] = []
        elif table and line.startswith("  "):
            # a bar between cells has a space before it; one inside a value does not
            cells = [c.strip() for c in re.split(r" \|(?= |$)", line.rstrip())]
            if len(cells) == len(columns):
                found[table].append(dict(zip(columns, cells)))
        elif line.startswith(("===", "---")):
            break
    return found


def _same_cell(published: str, ours) -> bool:
    if published == "":
        return ours is None
    if published == "<redacted>":
        return True
    if ours is None:
        return False
    if published.endswith("\u2026"):  # shortened by the sample
        return str(ours).startswith(published[:-1].rstrip())
    if re.match(r"\d{4}-\d\d-\d\d", published):
        return datetime.fromisoformat(published) == datetime.fromisoformat(str(ours))
    try:
        return Decimal(published) == Decimal(str(ours))
    except InvalidOperation:
        return published == str(ours)


def row_differences(published: dict[str, list[dict[str, str]]]) -> list[str]:
    ours = {table: [dict(zip(columns, row)) for row in rows] for table, columns, rows in seed.rows()}
    found = []
    for table, rows in published.items():
        key = "book_id" if table == "books_cover" else "id"
        by_key = {str(r[key]): r for r in ours.get(table, [])}
        for row in rows:
            mine = by_key.get(row[key])
            if mine is None:
                found.append(f"{table} {row[key]}: row missing")
                continue
            for column, value in row.items():
                if column != "search_text" and not _same_cell(value, mine.get(column)):  # trigger
                    found.append(f"{table} {row[key]} {column}: ours {mine.get(column)!r}, "
                                 f"published {value!r}")
    return found


def main(clone: Path, reference: Path) -> int:
    sample = build.Sample(clone)
    rows: dict[str, list] = {}
    for path in sample.files("03-validation/test_prompts", ".prompt.md"):
        rows.update(published_rows(sample.read(path)))
    cells = sum(len(r) for found in rows.values() for r in found)
    found = row_differences(rows)
    if not cells:
        found.append("no published rows were found")
    report = yaml.safe_load(sample.read(
        f"{build.RUN}/03-validation/equivalence-report-DEMO.yaml"))
    recorded = json.loads(reference.read_text())["outcomes"]
    found += differences(report["results"], recorded)
    for line in found:
        print(line)
    print(f"{sum(map(len, rows.values()))} published rows ({cells} cells) and "
          f"{len(report['results'])} published results, {len(found)} differences")
    return 1 if found else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
