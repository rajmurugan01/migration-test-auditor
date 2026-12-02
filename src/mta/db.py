"""Thin wrappers over the two drivers: the same few operations on each engine."""
from __future__ import annotations

import re
import secrets
from decimal import Decimal
from pathlib import Path
from typing import Any

from .config import DEFAULT_SESSION_TZ, require
from .errors import MtaError

# The database login, and the PostgreSQL database. The schema audited is a setting.
LOGIN = "mta"


def schema_of(env: dict[str, str]) -> str:
    """The schema under audit: MTA_SCHEMA, by default "mta". On Oracle it is also the user."""
    name = env.get("MTA_SCHEMA") or LOGIN
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,29}", name) or name.startswith("pg_") \
            or name in ("public", "sys", "system", "information_schema"):
        raise MtaError(f"MTA_SCHEMA must be a lower-case schema name of your own, not {name!r}")
    return name


def create_oracle_user(env: dict[str, str]) -> None:
    """The container creates only the default user; make the schema's user if it is missing."""
    import oracledb

    name = schema_of(env)
    if name == LOGIN:
        return
    password = require(env, "ORACLE_APP_PASSWORD")
    if '"' in password:
        raise MtaError("ORACLE_APP_PASSWORD must not contain a double quote")
    dsn = f"127.0.0.1:{env.get('ORACLE_PORT', '15210')}/FREEPDB1"
    try:
        with oracledb.connect(user="system", password=require(env, "ORACLE_PASSWORD"),
                              dsn=dsn) as admin, admin.cursor() as cursor:
            cursor.execute("SELECT oracle_maintained FROM all_users WHERE username = :n",
                           n=name.upper())
            found = cursor.fetchone()
            if found and found[0] == "Y":
                raise MtaError(f"{name} is one of Oracle's own users; choose another MTA_SCHEMA")
            if found:
                try:
                    oracledb.connect(user=name, password=password, dsn=dsn).close()
                    return  # an existing user that can log in is left as it is
                except oracledb.Error as exc:
                    code = getattr(exc.args[0], "full_code", "")
                    if code != "ORA-01045":  # 01045: half made, it cannot yet log in
                        raise MtaError(f"Oracle user {name} exists and cannot be used with "
                                       f"ORACLE_APP_PASSWORD ({code}); it was not changed") from exc
            else:
                cursor.execute(f'CREATE USER {name} IDENTIFIED BY "{password}" '
                               "DEFAULT TABLESPACE users QUOTA UNLIMITED ON users")
            cursor.execute(f"GRANT CONNECT, RESOURCE, CREATE VIEW, CREATE SYNONYM TO {name}")
    except oracledb.Error as exc:
        raise MtaError(f"cannot create the Oracle user {name}: {str(exc).strip()}") from exc

# Dropped in this order by `reset`; each list is read again just before it is dropped.
ORACLE_OBJECTS = ("MATERIALIZED VIEW", "VIEW", "SYNONYM", "TABLE", "SEQUENCE", "TRIGGER",
                  "FUNCTION", "PROCEDURE", "PACKAGE", "TYPE")


class Engine:
    name = ""
    error: type[Exception] = Exception

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute(sql)

    def scalar(self, sql: str) -> Any:
        with self.conn.cursor() as cur:
            cur.execute(sql)
            row = cur.fetchone() if cur.description else None
            return None if row is None else row[0]

    def rows(self, sql: str) -> list[tuple]:
        with self.conn.cursor() as cur:
            cur.execute(sql)
            return [tuple(r) for r in cur.fetchall()]

    def rollback(self) -> None:
        self.conn.rollback()

    def begin_case(self) -> None:
        pass

    def end_case(self) -> None:
        """Undo whatever the case changed."""
        self.rollback()

    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.close()
        except self.error:
            pass  # already gone


class Oracle(Engine):
    name = "oracle"

    def __init__(self, env: dict[str, str], session_tz: str, block_commits: bool = False):
        import oracledb

        def exact_numbers(cursor, metadata):
            if metadata.type_code is oracledb.DB_TYPE_NUMBER:
                return cursor.var(Decimal, arraysize=cursor.arraysize)

        oracledb.defaults.fetch_lobs = False
        dsn = f"127.0.0.1:{env.get('ORACLE_PORT', '15210')}/FREEPDB1"
        conn = oracledb.connect(user=schema_of(env), password=require(env, "ORACLE_APP_PASSWORD"),
                                dsn=dsn)
        conn.outputtypehandler = exact_numbers
        super().__init__(conn)
        self.error = oracledb.Error
        self.execute(f"ALTER SESSION SET TIME_ZONE = '{session_tz}'")
        if block_commits:  # source code that commits raises ORA-00034 instead
            self.execute("ALTER SESSION DISABLE COMMIT IN PROCEDURE")

    def begin_case(self) -> None:
        self.execute("SAVEPOINT mta_case")

    def end_case(self) -> None:
        # Fails if the case committed, because that discards the savepoint.
        self.execute("ROLLBACK TO SAVEPOINT mta_case")
        self.rollback()

    def error_code(self, exc: Exception) -> str:
        detail = exc.args[0] if exc.args else None
        return getattr(detail, "full_code", None) or type(exc).__name__

    def objects(self, kind: str | None = None) -> list[tuple[str, str]]:
        kinds = (kind,) if kind else ORACLE_OBJECTS
        listed = ", ".join(f"'{k}'" for k in kinds)
        return self.rows(f"SELECT object_type, object_name FROM user_objects WHERE object_type "
                         f"IN ({listed}) AND object_name NOT LIKE 'ISEQ$$%' "
                         "AND object_name NOT LIKE 'BIN$%'")

    def reset(self) -> None:
        """Drop the tables, views, sequences, synonyms, types and code in the schema."""
        suffixes = {"TABLE": " CASCADE CONSTRAINTS PURGE", "TYPE": " FORCE"}
        for kind in ORACLE_OBJECTS:
            for _, name in self.objects(kind):
                self.execute(f'DROP {kind} "{name}"{suffixes.get(kind, "")}')

    @staticmethod
    def statements(path: Path) -> list[str]:
        """The statements of a script in which each one ends with a line holding only "/"."""
        found, statement = [], []
        for line in path.read_text().splitlines():
            if line.strip() == "/":
                found.append("\n".join(statement))
                statement = []
            else:
                statement.append(line)
        if "".join(statement).strip():
            raise MtaError(f"{path}: the last statement is not ended by a '/' line")
        return found

    def load(self, path: Path) -> None:
        for statement in self.statements(path):
            self.execute(statement)

    def recompile(self) -> None:
        """Compile again what was created before the objects it calls."""
        invalid = ("SELECT object_type, object_name FROM user_objects WHERE status = 'INVALID' "
                   "ORDER BY object_type, object_name")
        left = self.rows(invalid)
        while left:
            for kind, name in left:
                base, _, body = kind.partition(" BODY")
                suffix = " BODY" if kind.endswith(" BODY") else ""
                try:
                    self.execute(f'ALTER {base} "{name}" COMPILE{suffix}')
                except self.error:
                    pass  # reported by check_valid
            now = self.rows(invalid)
            if len(now) >= len(left):
                break
            left = now

    def check_valid(self) -> None:
        self.recompile()
        bad = self.rows("SELECT name, line, text FROM user_errors ORDER BY name, line")
        if bad:
            raise MtaError("Oracle compile errors:\n" + "\n".join(map(str, bad)))


# Everything dropping the schema would take with it, by PostgreSQL's own dependency
# records, with the schema each object belongs to. Some kinds have none of their own and
# belong to a table, an extension or an operator family. Default privileges and
# publication entries for the schema belong to it. Anything else without a home, such as
# an event trigger, counts as outside.
_DEPENDANTS = """
WITH RECURSIVE found(classid, objid, objsubid) AS (
    SELECT 'pg_namespace'::regclass::oid, to_regnamespace('__SCHEMA__')::oid, 0
  UNION
    SELECT d.classid, d.objid, d.objsubid FROM pg_depend d
    JOIN found f ON d.refclassid = f.classid AND d.refobjid = f.objid
     AND (f.objsubid = 0 OR d.refobjsubid = f.objsubid)
), relation(classid, objid, relid) AS (
    SELECT 'pg_policy'::regclass::oid, oid, polrelid FROM pg_policy
    UNION ALL SELECT 'pg_rewrite'::regclass::oid, oid, ev_class FROM pg_rewrite
    UNION ALL SELECT 'pg_trigger'::regclass::oid, oid, tgrelid FROM pg_trigger
    UNION ALL SELECT 'pg_attrdef'::regclass::oid, oid, adrelid FROM pg_attrdef
    UNION ALL SELECT 'pg_publication_rel'::regclass::oid, oid, prrelid FROM pg_publication_rel
), owned(classid, objid, namespace) AS (
    SELECT r.classid, r.objid, c.relnamespace FROM relation r JOIN pg_class c ON c.oid = r.relid
    UNION ALL SELECT 'pg_namespace'::regclass::oid, oid, oid FROM pg_namespace
    UNION ALL SELECT 'pg_extension'::regclass::oid, oid, extnamespace FROM pg_extension
    UNION ALL SELECT 'pg_default_acl'::regclass::oid, oid, defaclnamespace FROM pg_default_acl
    UNION ALL SELECT 'pg_publication_namespace'::regclass::oid, oid, pnnspid
      FROM pg_publication_namespace
    UNION ALL SELECT 'pg_amop'::regclass::oid, a.oid, o.opfnamespace
      FROM pg_amop a JOIN pg_opfamily o ON o.oid = a.amopfamily
    UNION ALL SELECT 'pg_amproc'::regclass::oid, a.oid, o.opfnamespace
      FROM pg_amproc a JOIN pg_opfamily o ON o.oid = a.amprocfamily
    -- A cast is the schema's own if it involves its types and nothing from elsewhere.
    UNION ALL SELECT 'pg_cast'::regclass::oid, c.oid, to_regnamespace('__SCHEMA__')::oid
      FROM pg_cast c JOIN pg_type s ON s.oid = c.castsource JOIN pg_type t ON t.oid = c.casttarget
      LEFT JOIN pg_proc p ON p.oid = c.castfunc
      WHERE to_regnamespace('__SCHEMA__') IN (s.typnamespace, t.typnamespace)
        AND s.typnamespace IN (to_regnamespace('__SCHEMA__'), 'pg_catalog'::regnamespace)
        AND t.typnamespace IN (to_regnamespace('__SCHEMA__'), 'pg_catalog'::regnamespace)
        AND (p.oid IS NULL
             OR p.pronamespace IN (to_regnamespace('__SCHEMA__'), 'pg_catalog'::regnamespace))
)
SELECT DISTINCT i.type || ' ' || i.identity
FROM found f
CROSS JOIN LATERAL pg_identify_object(f.classid, f.objid, f.objsubid) i
LEFT JOIN owned o ON o.classid = f.classid AND o.objid = f.objid
LEFT JOIN pg_namespace n ON n.oid = o.namespace
WHERE f.objid IS NOT NULL
  AND coalesce(i.schema, n.nspname, '') NOT IN ('__SCHEMA__', 'pg_toast')
"""


def source_database(env: dict[str, str]) -> str:
    return env.get("MTA_DATABASE") or LOGIN


class Postgres(Engine):
    name = "postgres"

    def __init__(self, env: dict[str, str], session_tz: str, schema: str | None = None,
                 database: str | None = None):
        import psycopg

        self.schema = schema or schema_of(env)
        if not re.fullmatch(r"\w+", self.schema):
            raise MtaError(f"not a schema name: {self.schema!r}")

        conn = psycopg.connect(
            host="127.0.0.1", port=env.get("POSTGRES_PORT", "55432"), user=LOGIN,
            dbname=database or source_database(env),
            password=require(env, "POSTGRES_PASSWORD"), connect_timeout=10)
        super().__init__(conn)
        self.error = psycopg.Error
        self.execute(f"SET TIME ZONE '{session_tz}'")
        self.execute(f'SET search_path TO "{self.schema}"')
        self.execute("SET statement_timeout = '10s'")  # a planted bug may never finish
        self.commit()

    def version(self) -> str:
        return self.scalar("SHOW server_version")

    def error_code(self, exc: Exception) -> str:
        return getattr(exc, "sqlstate", None) or type(exc).__name__

    def begin_case(self) -> None:
        self.execute("SAVEPOINT mta_case")

    def end_case(self) -> None:
        # Roll back to the savepoint only: a planted routine stays for the next case.
        self.execute("ROLLBACK TO SAVEPOINT mta_case")
        self.execute("RELEASE SAVEPOINT mta_case")

    def objects(self) -> list[tuple]:
        return self.rows(
            "SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE n.nspname = '{self.schema}' UNION ALL SELECT proname FROM pg_proc p "
            f"JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = '{self.schema}' "
            "UNION ALL SELECT typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
            f"WHERE n.nspname = '{self.schema}' AND t.typtype IN ('e', 'd', 'r')")

    def outside_dependants(self) -> list[str]:
        """Objects dropped with the schema that belong somewhere else."""
        return sorted(r[0] for r in self.rows(_DEPENDANTS.replace("__SCHEMA__", self.schema)))

    def reset(self) -> None:
        lost = self.outside_dependants()
        if lost:
            self.rollback()
            raise MtaError(
                f"dropping schema {self.schema} would also remove objects outside it; nothing was "
                "changed. Remove these first:\n  " + "\n  ".join(lost[:20]))
        self.execute(f"DROP SCHEMA IF EXISTS {self.schema} CASCADE")
        self.execute(f"CREATE SCHEMA {self.schema}")
        # Routines may call ones that are loaded later; they are validated afterwards.
        self.execute("SET check_function_bodies = off")

    def load(self, path: Path) -> None:
        self.execute(path.read_text())

    def check_valid(self) -> None:
        self.execute("SET check_function_bodies = on")
        for (definition,) in self.rows(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                f"WHERE n.nspname = '{self.schema}' AND p.prokind IN ('f', 'p')"):
            self.execute(definition)


class Copies:
    """Throwaway copies of the database, so that an audit never changes the original.

    `base` is copied once from the source; `work` is made afresh from it whenever clean
    state is needed. An advisory lock marks a run's copies as in use, so that the next
    run can drop those left behind by a run that was killed.
    """

    PREFIX = "mta_audit_"

    def __init__(self, env: dict[str, str]):
        self.env, self.source = env, source_database(env)
        self.token = secrets.token_hex(4)
        self.work = self.PREFIX + self.token
        self.base = self.work + "_base"
        self._admin = None

    def _sql(self, statement: str, *params) -> list[tuple]:
        import psycopg

        if self._admin is None or self._admin.closed or self._admin.broken:
            self._admin = psycopg.connect(
                host="127.0.0.1", port=self.env.get("POSTGRES_PORT", "55432"), user=LOGIN,
                dbname="postgres", password=require(self.env, "POSTGRES_PASSWORD"),
                connect_timeout=10, autocommit=True)
            self._admin.execute("SELECT pg_advisory_lock(hashtext(%s))", (self.token,))
        cursor = self._admin.execute(statement, params or None)
        return cursor.fetchall() if cursor.description else []

    def _drop(self, name: str) -> None:
        self._sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')

    def _create(self, name: str, template: str) -> None:
        try:
            self._sql(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
        except Exception as exc:
            raise MtaError(
                f"cannot copy database {template}: {str(exc).strip()}\n"
                "Close every other session connected to it and try again.") from exc

    def remove_abandoned(self) -> None:
        names = [r[0] for r in self._sql(
            "SELECT datname FROM pg_database WHERE datname ~ '^mta_audit_[0-9a-f]{8}(_base)?$'")]
        for name in names:
            token = name[len(self.PREFIX):][:8]
            if token != self.token and \
                    self._sql("SELECT pg_try_advisory_lock(hashtext(%s))", token)[0][0]:
                self._drop(name)
                self._sql("SELECT pg_advisory_unlock(hashtext(%s))", token)

    def __enter__(self) -> "Copies":
        self.remove_abandoned()
        self._create(self.base, self.source)
        return self

    def fresh(self) -> str:
        self._drop(self.work)
        self._create(self.work, self.base)
        return self.work

    def __exit__(self, *exc) -> None:
        try:
            self._drop(self.work)
            self._drop(self.base)
        except Exception as failure:  # noqa: BLE001 - the next run removes them
            print(f"mta: could not drop the audit copies ({failure}); the next run will")
        finally:
            if self._admin is not None:
                self._admin.close()


def connect(name: str, env: dict[str, str], session_tz: str = DEFAULT_SESSION_TZ,
            **options) -> Engine:
    if not re.fullmatch(r"[A-Za-z0-9_+\-/:]+", session_tz):
        raise MtaError(f"not a time zone name: {session_tz!r}")
    engine = {"oracle": Oracle, "postgres": Postgres}[name]
    try:
        return engine(env, session_tz, **options)
    except MtaError:
        raise
    except Exception as exc:
        raise MtaError(f"cannot open a {name} session: {str(exc).strip()}\n"
                       "Are the databases up (`docker compose up -d --wait`)?") from exc
