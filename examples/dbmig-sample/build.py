"""Assemble an auditable project from the sample run in aws-samples/sample-dbmig-aidlc.

    python examples/dbmig-sample/build.py <path to a clone of the sample> <output directory>

Everything is read from the pinned commit, so the clone's working tree does not matter.
The Oracle source comes from the sample's conversion prompts, the PostgreSQL side from its
converted files, the tests from its validation folder. The sample publishes only a few of
its rows; seed.py uses those and writes the rest. The script lists every change it makes and every
object it leaves out.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seed  # noqa: E402

COMMIT = "7da2fc2"
# What the pinned commit holds. Parsing that finds anything else has lost something.
EXPECTED = {"tables": 14, "triggers": 1, "code units": 15, "PostgreSQL code files": 15,
            "test files": 15, "commits removed": 4}
RUN = "sample-run-oracle-to-pg"


class Sample:
    def __init__(self, clone: Path):
        self.clone = clone

    def _git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.clone), *args], check=True,
                              capture_output=True, text=True).stdout

    def files(self, folder: str, suffix: str) -> list[str]:
        listed = self._git("ls-tree", "-r", "--name-only", COMMIT, f"{RUN}/{folder}")
        return sorted(p for p in listed.splitlines() if p.endswith(suffix))

    def read(self, path: str) -> str:
        return self._git("show", f"{COMMIT}:{path}")


def sections(text: str, header: str) -> dict[str, str]:
    """The blocks of a prompt file that start with the given '--- ... ---' header."""
    found = {}
    parts = re.split(r"^--- (.*?) ---$", text, flags=re.M)
    for title, body in zip(parts[1::2], parts[2::2]):
        match = re.match(header, title)
        if match:
            found[match.group(1)] = re.split(r"^=== ", body, flags=re.M)[0]
    return found


def oracle_tables(sample: Sample, notes: list[str]):
    """(table statements, trigger statements, foreign keys) from the schema prompts."""
    tables, triggers, keys, names = [], [], [], []
    for path in sample.files("02-construction/prompts", ".prompt.md"):
        for name, body in sections(sample.read(path), r"SOURCE DDL \(Oracle\) — DEMO\.(\w+)").items():
            names.append(name)
            create = re.search(r'^CREATE TABLE "DEMO".*?\n\s*\)\s*;', body, re.S | re.M)
            tables.append(create.group().rstrip().rstrip(";"))
            seen = set()
            for statement in re.findall(r'^\s*(ALTER TABLE "DEMO"[^;]*);', body, re.M):
                key = " ".join(statement.split()).upper()
                if key in seen or " MODIFY " in key:
                    continue  # repeated, or NOT NULL that the column already has
                seen.add(key)
                (keys if "FOREIGN KEY" in key else tables).append(statement.strip())
            for trigger in re.findall(r"^\s*(CREATE OR REPLACE EDITIONABLE TRIGGER.*?^\s*END(?: \w+)?;)",
                                      body, re.S | re.M):
                triggers.append(trigger.strip())
            for index in re.findall(r'CREATE (?:UNIQUE )?INDEX "DEMO"\."([^"]+)"', body):
                if not index.startswith("SYS_"):
                    notes.append(f"Oracle index {index} left out")
    notes.append(f"Oracle tables: {len(names)}")
    return tables, triggers, keys


def oracle_code(sample: Sample, notes: list[str]):
    """(code units by name, number of COMMITs removed)."""
    units: dict[str, list[str]] = {}
    removed = 0
    for path in sample.files("02-construction/code_prompts", ".prompt.md"):
        found = sections(sample.read(path), r"SOURCE \(\w+\) — DEMO\.(\w+)")
        for name, body in found.items():
            parts = re.split(r"(?=^CREATE OR REPLACE EDITIONABLE PACKAGE BODY)", body.strip(),
                             flags=re.M)
            statements = []
            for part in parts:
                # each statement ends at its last "END ...;" line
                end = list(re.finditer(r"^END(?: \w+)?;[ \t]*$", part, re.M | re.I))
                statement = part[: end[-1].end()].strip()
                statement, count = re.subn(r"(?im)^(\s*)COMMIT\s*;", r"\1NULL; -- COMMIT removed",
                                           statement)
                if re.search(r"(?im)^\s*COMMIT\b", statement):
                    raise SystemExit(f"{name}: a COMMIT is left that the build does not remove")
                removed += count
                if count:
                    notes.append(f"{name}: removed {count} COMMIT from the Oracle source, as the "
                                 "sample's PostgreSQL conversion does")
                statements.append(statement)
            units[name] = statements
    notes.append(f"Oracle code units: {len(units)}")
    return units, removed


def postgres_files(sample: Sample, notes: list[str]):
    tables, keys, routines = [], [], {}
    for path in sample.files("02-construction/ddl", ".sql"):
        text = sample.read(path)
        found = re.findall(r"^ALTER TABLE [^;]*?FOREIGN KEY[^;]*;", text, re.M)
        for statement in found:
            text = text.replace(statement, "")
        tables.append(text.strip())
        keys += found
    for path in sample.files("02-construction/code", ".sql"):
        routines[Path(path).stem] = sample.read(path)
    notes.append(f"PostgreSQL table files: {len(tables)}, code files: {len(routines)}")
    return tables, keys, routines


def build(clone: Path, out: Path) -> list[str]:
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    sample, notes = Sample(clone), [f"sample commit {COMMIT}"]
    ora_tables, triggers, ora_keys = oracle_tables(sample, notes)
    units, commits = oracle_code(sample, notes)
    pg_tables, pg_keys, pg_routines = postgres_files(sample, notes)

    def write(path: str, text: str) -> None:
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text.rstrip() + "\n")

    slashed = lambda statements: "".join(f"{s}\n/\n" for s in statements)
    write("oracle/01_tables.sql", slashed(ora_tables))
    write("oracle/02_triggers.sql", slashed(triggers))
    write("oracle/03_data.sql", slashed(seed.statements("oracle")))
    write("oracle/04_foreign_keys.sql", slashed(ora_keys))
    for name, statements in units.items():
        write(f"oracle/routines/{name.lower()}.sql", slashed(statements))
    write("postgres/01_tables.sql", "\n\n".join(pg_tables))
    write("postgres/03_data.sql", "".join(f"{s};\n" for s in seed.statements("postgres")))
    write("postgres/04_foreign_keys.sql", "\n".join(pg_keys))
    for name, text in pg_routines.items():
        write(f"postgres/routines/{name}.sql", text)
    tests = sample.files("03-validation/tests", ".test.yaml")
    found = {"tables": len(pg_tables), "triggers": len(triggers), "code units": len(units),
             "PostgreSQL code files": len(pg_routines), "test files": len(tests),
             "commits removed": commits}
    if found != EXPECTED or f"Oracle tables: {EXPECTED['tables']}" not in notes:
        raise SystemExit(f"the sample does not parse as expected: found {found}")
    for path in tests:
        write(f"tests/{Path(path).name}", sample.read(path))
        write(f"proof/{Path(path).name}", sample.read(path))
        write(f"improved/{Path(path).name}", sample.read(path))
    here = Path(__file__).resolve().parent
    # The improved suite is the sample's cases and the ones added after the audit.
    for path in sorted((here / "added").glob("*.test.yaml")):
        write(f"improved/{path.name}", path.read_text())
    # The proof inputs are the sample's cases and ours.
    for path in sorted((Path(__file__).resolve().parent / "proof").glob("*.test.yaml")):
        write(f"proof/{path.name}", path.read_text())
    notes.append(f"test files: {len(tests)}")
    notes.append("data rows: the sample's published rows, the rest written by seed.py")
    write("BUILD-NOTES.txt", "\n".join(notes))
    return notes


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print("\n".join(build(Path(sys.argv[1]), Path(sys.argv[2]))))
