# Auditing the tests in sample-dbmig-aidlc

Audits the `.test.yaml` files of the Oracle to PostgreSQL sample run in
[aws-samples/sample-dbmig-aidlc](https://github.com/aws-samples/sample-dbmig-aidlc),
at commit `7da2fc2`.

**Most data rows are ours.** The sample publishes its row count per table, a few rows of
five tables (in its test prompts), notes about the rest, and the result of each of its 58
tests. `seed.py` uses the published rows, apart from what the sample does not show (a
redacted password hash and the rest of three shortened descriptions), and writes the others
to follow the counts and notes. `compare_report.py` checks the published cells and all
58 published results. The sample's own rows could still differ where no test or note looks.

The sample was run on Oracle 19c and Aurora PostgreSQL 18.6. These steps use Oracle
Database Free 23.26.4 and PostgreSQL 17.12.

Other changes made by `build.py`, also listed in `BUILD-NOTES.txt`:

- `COMMIT` is removed from four Oracle procedures, as the sample's PostgreSQL conversion
  does. Without this their cases cannot be recorded.
- Oracle indexes that are not part of a constraint are left out.
- No converted PostgreSQL code and no test case is changed.

## Steps

From the repository root, after the quickstart in the main README. Set `MTA_SCHEMA=demo`
before `mta setup`: without it `setup --yes` works in the default `mta` schema, drops the shop
example there and then fails, because the sample's scripts use the `demo` schema.

```bash
git clone https://github.com/aws-samples/sample-dbmig-aidlc ../sample-dbmig-aidlc
.venv/bin/python examples/dbmig-sample/build.py ../sample-dbmig-aidlc build/dbmig-sample
export MTA_SCHEMA=demo
B=build/dbmig-sample

.venv/bin/mta setup --project $B --yes
.venv/bin/mta record --suite $B/tests --reference $B/ref-tests.json
.venv/bin/python examples/dbmig-sample/compare_report.py ../sample-dbmig-aidlc $B/ref-tests.json
.venv/bin/mta check  --suite $B/tests --reference $B/ref-tests.json
.venv/bin/mta run --suite dbmig $B/tests --reference $B/ref-tests.json --proof $B/proof \
    --out $B/report
```

`$B/proof` holds the sample's cases and ours (`proof/`). To see where the converted code
and Oracle disagree on those inputs:

```bash
.venv/bin/mta record --suite $B/proof --reference $B/ref-proof.json
.venv/bin/mta check  --suite $B/proof --reference $B/ref-proof.json
```

To measure the cases added after the audit (`added/`):

```bash
.venv/bin/mta record --suite $B/improved --reference $B/ref-improved.json
.venv/bin/mta check  --suite $B/improved --reference $B/ref-improved.json
.venv/bin/mta run --suite dbmig $B/improved --reference $B/ref-improved.json \
    --proof $B/proof --out $B/report-added
```

Add `--session-tz UTC --out $B/report-utc` to the first `run` to repeat it in a UTC
session. Run `unset MTA_SCHEMA` to return to the main example.

## Result of my run (2 December 2026)

The `run` command printed these lines at the end (Oracle Database Free 23.26.4, PostgreSQL
17.12, session time zone Australia/Sydney, three runs gave the same eight):

```
Oracle-to-PostgreSQL differences: caught 3 of 12 (25.0%)
General boundary and arithmetic checks: caught 5 of 11 (45.5%)
All: caught 8 of 23 (34.8%). Not counted: 0 (no change seen on the proof inputs), 0 (the planted routine only fails to run), 0 (would not install)
```

The 12 and 11 count planted bugs, not fault classes. Five fault classes found no place to
plant a bug, and the trigger function was skipped.

## Reading the numbers

- The sample marks four objects `LOW_COVERAGE` because their tables are empty. Several
  of the missed bugs are in those objects.
- The added cases are copies of proof inputs, the same inputs that decide whether a bug
  counts, chosen knowing which bugs were missed. A high second score is therefore certain.
  It shows what input each gap needs, and nothing about how well generated tests can do.

One bug stays missed: the boundary in `archive_old_orders`, which compares against the
current clock. A case for it would depend on two statements on Oracle running within the
same second.
