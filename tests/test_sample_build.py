"""The sample build, against a miniature stand-in for the sample repository."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "examples" / "dbmig-sample"))
import build  # noqa: E402
import compare_report  # noqa: E402
import seed  # noqa: E402

SCHEMA_PROMPT = '''<!-- bundle -->
=== TASK ===
--- SOURCE DDL (Oracle) — DEMO.T (~unknown rows) ---
-- === TABLE ===
CREATE TABLE "DEMO"."T" 
   (	"ID" NUMBER(19,0) NOT NULL ENABLE, 
	"P" NUMBER
   ) ;
ALTER TABLE "DEMO"."T" ADD PRIMARY KEY ("ID")
  USING INDEX  ENABLE;
-- === CONSTRAINTS ===
ALTER TABLE "DEMO"."T" MODIFY ("ID" NOT NULL ENABLE);
  ALTER TABLE "DEMO"."T" ADD PRIMARY KEY ("ID")
  USING INDEX  ENABLE;
-- === INDEXES ===
CREATE INDEX "DEMO"."IDX_P" ON "DEMO"."T" ("P") ;
-- === FOREIGN KEYS ===
ALTER TABLE "DEMO"."T" ADD CONSTRAINT "FK" FOREIGN KEY ("P")
	  REFERENCES "DEMO"."T" ("ID") ENABLE;
-- === TRIGGERS ===
CREATE OR REPLACE EDITIONABLE TRIGGER "DEMO"."TG" BEFORE INSERT ON demo.t FOR EACH ROW
BEGIN
  NULL;
END;
ALTER TRIGGER "DEMO"."TG" ENABLE;
'''
CODE_PROMPT = '''=== TASK ===
--- SOURCE (PACKAGE) — DEMO.PK ---
CREATE OR REPLACE EDITIONABLE PACKAGE "DEMO"."PK" AS
    PROCEDURE go;
END pk;

CREATE OR REPLACE EDITIONABLE PACKAGE BODY "DEMO"."PK" AS
    PROCEDURE go IS
    BEGIN
        DELETE FROM t;
        COMMIT;
    END;
END pk;

=== OUTPUT ===
Return only SQL.
'''
FILES = {
    "02-construction/prompts/DEMO/batch_001.prompt.md": SCHEMA_PROMPT,
    "02-construction/code_prompts/DEMO/batch_0001.prompt.md": CODE_PROMPT,
    "02-construction/ddl/demo/t.sql": "CREATE TABLE demo.t (id int PRIMARY KEY, p int);\n"
        "ALTER TABLE demo.t ADD CONSTRAINT fk FOREIGN KEY (p)\n  REFERENCES demo.t (id);\n",
    "02-construction/code/demo/package__pk.sql": "CREATE PROCEDURE demo.pk_go() LANGUAGE sql AS $$ SELECT 1 $$;\n",
    "03-validation/tests/DEMO/package__pk.test.yaml": "object: PK\nschema: DEMO\ncases: []\n",
}


@pytest.fixture
def clone(tmp_path, monkeypatch):
    root = tmp_path / "clone"
    for name, text in FILES.items():
        path = root / build.RUN / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git = ["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=t",
           "-c", "core.hooksPath=/dev/null"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
        subprocess.run([*git, *args], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    monkeypatch.setattr(build, "COMMIT", head.stdout.strip())
    monkeypatch.setattr(build, "EXPECTED", dict.fromkeys(build.EXPECTED, 1))
    return root


def test_gates_build_splits_the_sample_into_a_project(clone, tmp_path):
    out = tmp_path / "out"
    notes = build.build(clone, out)
    tables = (out / "oracle" / "01_tables.sql").read_text()
    assert tables.count("ADD PRIMARY KEY") == 1 and "MODIFY" not in tables
    assert "FOREIGN KEY" not in tables and "CREATE INDEX" not in tables
    assert "FOREIGN KEY" in (out / "oracle" / "04_foreign_keys.sql").read_text()
    trigger = (out / "oracle" / "02_triggers.sql").read_text()
    assert trigger.rstrip().endswith("END;\n/") and "ALTER TRIGGER" not in trigger
    package = (out / "oracle" / "routines" / "pk.sql").read_text()
    assert package.count("\n/\n") == 2 and "COMMIT;" not in package and "Return only" not in package
    assert any("removed 1 COMMIT" in n for n in notes)
    assert "FOREIGN KEY" not in (out / "postgres" / "01_tables.sql").read_text()
    assert "FOREIGN KEY" in (out / "postgres" / "04_foreign_keys.sql").read_text()
    mine = {p.name for p in (Path(build.__file__).parent / "proof").glob("*.test.yaml")}
    assert "extra.test.yaml" in mine
    assert {p.name for p in (out / "proof").iterdir()} == mine | {"package__pk.test.yaml"}
    assert sorted(p.name for p in (out / "improved").iterdir()) == ["added.test.yaml",
                                                                   "package__pk.test.yaml"]


def test_gates_build_reads_the_pinned_commit_not_the_working_tree(clone, tmp_path):
    (clone / build.RUN / "02-construction/code/demo/package__pk.sql").write_text("changed")
    build.build(clone, tmp_path / "out")
    assert "pk_go" in (tmp_path / "out/postgres/routines/package__pk.sql").read_text()


def test_gates_build_will_not_write_over_files(clone, tmp_path):
    (tmp_path / "keep").write_text("x")
    with pytest.raises(SystemExit, match="not empty"):
        build.build(clone, tmp_path)


def test_gates_seed_follows_the_sample_inventory():
    found = {table: (columns, rows) for table, columns, rows in seed.rows()}
    counts = {table: len(rows) for table, (_, rows) in found.items()}
    assert counts == {"conditions": 4, "customers": 3, "genres": 8, "book_types": 3,
                      "publishers": 10, "addresses": 3, "books": 56, "listings": 56,
                      "books_cover": 56}
    assert sum(counts.values()) == 199


def column(table, name):
    columns, rows = next((c, r) for t, c, r in seed.rows() if t == table)
    return [row[columns.index(name)] for row in rows]


def test_gates_seed_agrees_with_what_the_sample_publishes():
    assert column("listings", "quantity")[:3] == [25, 3, 10]
    assert column("listings", "price")[:3] == ["10.95", "13.95", "6.50"]
    assert set(column("listings", "listing_type")) == {"SYSTEM", "CUSTOMER"}
    assert column("customers", "first_name") == ["Admin", "John", "Jane"]
    assert all(column("customers", "last_name")) and all(column("books", "isbn"))
    assert column("books", "title")[29] == "The Devil in the White City"
    assert column("genres", "name")[1] == "Children's Books"


def test_gates_both_engines_get_the_same_rows():
    oracle, postgres = seed.statements("oracle"), seed.statements("postgres")
    assert len(oracle) == len(postgres) == 199
    for left, right in zip(oracle, postgres):
        if "HEXTORAW" in left:
            blob = left.split("HEXTORAW('")[1].split("'")[0]
            left = left.replace(f"HEXTORAW('{blob}')", f"decode('{blob}', 'hex')")
        assert left == right


@pytest.mark.parametrize("published, recorded, expected", [
    ({"source": "0"}, {"value": {"n": "0"}}, 0),
    ({"source": None}, {"value": None}, 0),
    ({"source": "Jane Doe"}, {"value": "Jane Doe"}, 0),
    ({"source": "0"}, {"value": {"n": "20"}}, 1),
    ({"source": "Admin User"}, {"value": "John Doe"}, 1),
    ({"q": {"source_delta": "-2.0"}}, {"probes": {"q": [{"n": "25"}, {"n": "23"}]}}, 0),
    ({"q": {"source_delta": "1.0"}}, {"probes": {"q": [{"n": "0"}, {"n": "0"}]}}, 1),
])
def test_gates_comparison_with_the_published_results(published, recorded, expected):
    report = [{"object": "DEMO.X", "case": "c", "detail": published}]
    assert len(compare_report.differences(report, {"DEMO.X [c]": recorded})) == expected


def test_gates_comparison_notices_a_missing_case():
    report = [{"object": "DEMO.X", "case": "c", "detail": {"source": "1"}}]
    assert compare_report.differences(report, {}) == ["DEMO.X [c]: not recorded"]


def test_gates_build_stops_when_something_is_not_found(clone, tmp_path, monkeypatch):
    monkeypatch.setattr(build, "EXPECTED", dict.fromkeys(build.EXPECTED, 2))
    with pytest.raises(SystemExit, match="does not parse as expected"):
        build.build(clone, tmp_path / "out")


@pytest.mark.parametrize("recorded, published, why", [
    ({"error": "ORA-00942"}, {"source": None}, "recorded the error"),
    ({"error": "ORA-00942"}, {"q": {"source_delta": "0.0"}}, "recorded the error"),
    ({"probes": {}}, {"q": {"source_delta": "0.0"}}, "probes differ"),
    ({"value": None}, {"error": "boom"}, "recorded"),
])
def test_gates_comparison_cannot_pass_on_nothing(recorded, published, why):
    report = [{"object": "DEMO.X", "case": "c", "detail": published}]
    found = compare_report.differences(report, {"DEMO.X [c]": recorded})
    assert len(found) == 1 and why in found[0]


def test_gates_comparison_notices_a_case_the_sample_does_not_have():
    assert compare_report.differences([], {"DEMO.X [c]": {"value": None}}) == [
        "DEMO.X [c]: not in the published report"]


PROMPT = """--- SAMPLED REAL DATA (use these actual values) ---
### CUSTOMERS  (columns: ID, SUB, PASSWORD_HASH, FIRST_NAME, LAST_LOGIN, DATE_OF_BIRTH)
  2 | auth0|123456 | <redacted> | John |  | 1985-05-15 00:00:00
### LISTINGS  (columns: ID, PRICE, CREATED_ON)
  3 | 6.5 | 2026-10-30 01:53:57.013576
=== TASK ===
"""


def test_gates_published_rows_are_compared_cell_by_cell(monkeypatch):
    rows = compare_report.published_rows(PROMPT)
    assert rows["customers"][0]["sub"] == "auth0|123456"
    assert compare_report.row_differences(rows) == []
    for table, column, value in (("customers", "first_name", "Jon"), ("listings", "price", "7"),
                                 ("customers", "last_login", "2026-01-01 00:00:00"),
                                 ("listings", "created_on", "2026-10-30 01:53:57")):
        changed = compare_report.published_rows(PROMPT)
        changed[table][0][column] = value
        assert len(compare_report.row_differences(changed)) == 1, column


def test_gates_comparison_exits_non_zero(clone, tmp_path, monkeypatch):
    class Stub:
        def __init__(self, path):
            pass

        def files(self, folder, suffix):
            return ["prompt"]

        def read(self, path):
            if path == "prompt":
                return PROMPT
            return "results: [{object: DEMO.X, case: c, detail: {source: '1'}}]"

    monkeypatch.setattr(build, "Sample", Stub)
    reference = tmp_path / "r.json"
    for value, code in (("1", 0), ("2", 1)):
        reference.write_text('{"outcomes": {"DEMO.X [c]": {"value": {"n": "%s"}}}}' % value)
        assert compare_report.main(clone, reference) == code


def test_gates_literals_are_quoted_for_both_engines():
    """An apostrophe is doubled, and blobs and dates use each engine's own syntax."""
    for engine in ("oracle", "postgres"):
        text = "\n".join(seed.statements(engine))
        assert "'Children''s Books'" in text
        assert "DATE '1980-01-01'" in text
    assert "HEXTORAW('89504E47" in "\n".join(seed.statements("oracle"))
    assert "decode('89504E47" in "\n".join(seed.statements("postgres"))
