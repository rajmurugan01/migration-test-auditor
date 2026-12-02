# migration-test-auditor

Would your migration tests catch a bug?

A converted database is usually declared correct because its tests pass. That only means
something if the tests would fail on a wrong conversion. This tool plants small bugs of
the kind an Oracle-to-PostgreSQL conversion can introduce into converted PostgreSQL
routines, one at a time, runs your tests against each, and reports which were caught and
which got through (mutation testing, specialised for migrations).

An independent project, not an AWS sample.

## Quickstart

Needs Docker, Python 3.12 or later, and about 11 GB of disk for the two database images
and the running Oracle container.

```bash
cp .env.example .env
docker compose up -d --wait

python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'

# load the example schema, data and routines into both databases
# (the schema is named by MTA_SCHEMA, default mta; the sample audit uses demo)
.venv/bin/mta setup

# run the weak example suite on Oracle and keep the results
.venv/bin/mta record --suite examples/shop/tests/weak \
    --reference examples/shop/reference/weak.json

# the converted routines agree with Oracle before any bug is planted
.venv/bin/mta check --suite examples/shop/tests/weak \
    --reference examples/shop/reference/weak.json

# plant the bugs and see which the suite catches
.venv/bin/mta run --suite dbmig examples/shop/tests/weak \
    --reference examples/shop/reference/weak.json \
    --proof examples/shop/tests/strong
```

The report is written to `reports/audit.md` and `reports/audit.json`. To load the
example again later, use `.venv/bin/mta setup --yes`.

On an Apple silicon Mac, going from a fresh clone to the first report took about 35 seconds with
the images and Python packages already downloaded (packages installed with `uv`; `pip` was
not timed). A first run takes longer because it downloads them.

## What the example shows

Ten routines and 25 planted bugs covering all 12 fault classes. Each suite passes on the
correct conversions.

| Suite | What it is | Oracle-to-PostgreSQL differences (14) | General checks (11) | All (25) |
|---|---|---|---|---|
| `tests/weak` | one typical input per routine | 3 | 3 | 6 |
| `pytest_suite` | three plain pytest tests | 1 | 6 | 7 |

`tests/strong` holds 38 cases with NULLs, missing rows, fractions and boundaries. It is
the proof set above, so it catches all 25 by construction: it shows what each planted bug
needs in order to be seen, and is not evidence of how good a suite can be. Run in a UTC
session it catches 24, because the `SYSDATE` bug is invisible there:

```bash
.venv/bin/mta record --suite examples/shop/tests/strong \
    --reference examples/shop/reference/strong.json
.venv/bin/mta run --suite dbmig examples/shop/tests/strong \
    --reference examples/shop/reference/strong.json \
    --proof examples/shop/tests/strong --allow-self-proof --session-tz UTC
```

## Auditing a public sample

`examples/dbmig-sample` audits the 58 tests of the Oracle to PostgreSQL sample run in
[aws-samples/sample-dbmig-aidlc](https://github.com/aws-samples/sample-dbmig-aidlc)
(commit `7da2fc2`). On Oracle Database Free 23.26.4 and PostgreSQL 17.12 all 58 pass on
both databases. In my run on 2 December 2026 the audit planted 23 bugs and caught 8 (3 of the
12 planted Oracle-to-PostgreSQL bugs and 5 of the 11 planted general bugs). Most data rows are
written here to follow what the sample publishes, so read the figure as a result of this
run, not of the sample's own database. Steps and caveats are in
[examples/dbmig-sample/README.md](examples/dbmig-sample/README.md).

## Auditing your own routines (experimental)

This version was built around the example. Other routines have had little use beyond the
small cases in `tests/`, so treat the results with care.

The tool works against the two local databases in `docker-compose.yml`, as user `mta`.
Put your project in a directory laid out like `examples/shop`:

```
myproject/oracle/*.sql            each statement ended by a line holding only "/"
myproject/oracle/routines/*.sql
myproject/postgres/*.sql
myproject/postgres/routines/*.sql
```

1. `.venv/bin/mta setup --project myproject --yes` loads it. **This drops what is already
   in the `mta` schema of both databases.** On Oracle that means tables (with the foreign
   keys that point at them), views, sequences, synonyms, types and code. On PostgreSQL it
   drops the whole schema, and refuses if PostgreSQL's dependency records show that this
   would also remove anything that belongs outside it, including any event trigger on its
   functions. Default privileges and publication entries for the schema go with it.
2. Write proof cases (`.test.yaml`, below): calls with awkward inputs that your suite
   may not use. Each case also needs its Oracle statement.
3. For a `.test.yaml` suite, run `.venv/bin/mta record --suite <suite> --reference <file>`,
   then `.venv/bin/mta check` with the same two options. `record` blocks commits made by
   Oracle code, so a routine that commits is recorded as the error ORA-00034.
4. `.venv/bin/mta run` with `--proof <proof cases>` and either `--suite dbmig <suite>
   --reference <file>` or `--command "<test command>"`.

A case looks like this; a file holds `object`, `schema`, `type` and a list of `cases`:

```yaml
object: CHECK_QUANTITY
schema: MTA
type: function
cases:
  - {id: c1, source_sql: "SELECT mta.check_quantity(0) FROM dual",
     target_sql: "SELECT mta.check_quantity(0)"}
```

Case SQL runs as the superuser of the local PostgreSQL container and as the `mta` user on
Oracle. Treat test files you did not write, including generated ones, as code.

## Two kinds of test suite

- `--suite dbmig <dir>`: `.test.yaml` files in the format used by
  [aws-samples/sample-dbmig-aidlc](https://github.com/aws-samples/sample-dbmig-aidlc).
  Results are reported per case. The pass and fail comparison follows that project's
  runner (numeric tolerance, whitespace collapsed, net effect for procedures), and its
  default tolerance of 1e-9 is fixed here.
- `--command "<cmd>"`: any test command, such as
  `--command ".venv/bin/pytest -q examples/shop/pytest_suite"`.
  A non-zero exit or a timeout (`--timeout`, 120 seconds) counts as caught.

## `mta run` works on copies

`mta run` copies the PostgreSQL database, plants each bug in a copy and drops the
copies when it ends. It reads the original and does not write to it. This needs the
following:

- No other session may be connected to the database while it is first copied.
- Each planted bug gets a fresh copy under `--command`, so large databases are slow.
- Settings applied with `ALTER DATABASE ... SET` are not carried to a copy.
- A run that is killed outright leaves its copies behind, and its test command still
  running. The next run drops the copies.

`mta record` and `mta check` do run on the original databases. Their changes are rolled
back, but a sequence a case advances stays advanced, and a case written to commit in a
way the checks on case SQL do not recognise would keep its changes.

### What `--command` needs

- It must connect to the database named in the `MTA_DATABASE` or `PGDATABASE`
  environment variable. `mta` checks this by hiding the schema in a copy and expecting
  your command to fail.
- It must test the routines as installed there. A command that commits its own copy of a
  planted routine and leaves it there stops the run. One that installs its own copy inside a transaction it
  rolls back is not detected for each routine: every bug it covers that way is reported
  as missed. If nothing at all is caught, the run warns and fails.
- It must pass twice before anything is planted, and must pass again on an unchanged copy
  after every bug it catches, or the run stops. A test that fails only now and then can
  slip through both and be counted as catching a bug.

The command line is copied into the report, so keep passwords out of it. The command can
reach anything your account can. Only the copies are protected from the planted bugs;
what your tests do elsewhere is up to them.

## What counts

1. A bug is scored only if it changes at least one result on the proof inputs: the
   original, the changed routine and the original again are run inside one transaction.
   Otherwise it is "unproven": no difference was seen on those inputs, which does not
   mean none exists.
2. A changed routine is "broken" when the only differences are errors showing it cannot
   run (PostgreSQL error class 42, syntax and access rules, other than permission
   denied), and "invalid" when it will not install. Neither is scored. If the routine catches that
   error itself, for example with `WHEN others`, it cannot be told apart from a real
   change and is scored.
3. A proof case is listed and not used if it gives a different result when repeated,
   including after the changed routine has run, or if it cannot run inside a
   transaction. A case that changes only occasionally, such as a random value with few
   outcomes, can still slip through. Proof cases that raise an error are listed.
4. Suite cases that are unrepeatable, or fail before any bug is planted, are listed and
   left out. This does not change the exit code.
5. A suite cannot be its own proof unless you pass `--allow-self-proof`. A proof set
   only slightly larger than the suite still inflates the rate, so read the number of
   unproven bugs with it (`--max-unproven` fails the run above a limit).
6. Catch rate = caught / (caught + missed). It depends on which sites the planting rules
   find and on your proof inputs, so compare rates only between runs that share both.
7. The run fails if nothing can be scored, or if nothing at all is caught.

## Fault catalogue

Oracle-to-PostgreSQL differences:

| ID | Fault | What is planted |
|---|---|---|
| F01 | NULL concatenation | removes `coalesce(x, '')` next to `\|\|`, or turns `concat()` into `\|\|` |
| F02 | Empty string vs NULL | removes `nullif(x, '')`, the `OR x = ''` widening, or another `coalesce(x, '')` |
| F03 | Integer division | removes the `::numeric` or `::decimal` cast, or casts, around `/` |
| F06 | Time lost from dates | wraps a read of a timestamp in `date_trunc('day', ...)` |
| F07 | SYSDATE vs session time zone | replaces `... AT TIME ZONE '<server zone>'` with `localtimestamp` |
| F08 | Text sort order | removes `COLLATE "C"` |
| F10 | NO_DATA_FOUND | removes `STRICT` |

General boundary and arithmetic checks, ordinary slips that any rewrite can introduce,
reported separately:

| ID | Fault | What is planted |
|---|---|---|
| F04 | ROUND vs TRUNC | swaps the two |
| F05 | Numeric scale | changes the scale argument by one |
| F09 | Row limit off by one | `LIMIT n` becomes n + 1 and n - 1 |
| F11 | Swallowed exception | a bare `RAISE;` becomes `NULL;` |
| F12 | Range boundary | swaps `<` with `<=`, and `>` with `>=` |

## Limits

- **A bug is mostly planted by removing a correct guard.** Where your conversion handles
  a difference another way, or does not handle it at all, there is nothing to remove. The
  report names the fault classes it found no place for, and knows nothing about them. The
  catch rate describes the sites that were found, not the quality of the conversion. In the
  sample run described under "Auditing a public sample" the rules found places for 7 of
  the 12 fault classes.
- The planting rules are text patterns, not a parser (F03 misses
  `CAST(a AS numeric) / b`, for example). F06 matches by column and parameter name, and
  skips a name that is also used for a column, input or output parameter, or local variable
  of another type.
- Labels can be approximate: `coalesce(x, '')` is called F01 only when it sits directly
  next to `||`, and F02 otherwise. F09's lower bug turns `LIMIT NULL`, which means no
  limit, into `LIMIT 0`.
- A reference file is matched to cases by id. Run `mta record` again after editing a case.
- A case `type` must be `function` or `procedure`.
- Bugs are planted in PL/pgSQL and SQL functions and procedures whose body is a quoted
  string. Trigger functions and `BEGIN ATOMIC` or `RETURN` bodies are skipped and listed.
  Views are not touched.
- Each PostgreSQL statement run by `mta` is limited to 10 seconds. A planted bug that
  exceeds it counts as changed behaviour. Your test command sets its own limits.
- With `--suite dbmig`, a case whose expected result is an error cannot pass.
- `--command` is tested with pytest. `pg_prove` has not been tried.
- Tested with Oracle Database Free 23.26.4 (which reports itself as Oracle AI Database
  26ai Free) and PostgreSQL 17.12. Other versions may behave differently. Oracle
  Database Free is covered by Oracle's own terms.
- The passwords in `.env.example` are for these local throwaway containers only.

## Tests

```bash
.venv/bin/pytest        # about 8 minutes; drops and reloads the mta schema
```

## Licence

MIT-0.
