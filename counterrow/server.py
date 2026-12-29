"""Optional drivers for isolated runs on dedicated PostgreSQL and MySQL test servers."""

from __future__ import annotations

import math
import os
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, time, timedelta
from decimal import Decimal
from importlib import import_module
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

from .model import (
    Case,
    CaseError,
    Column,
    Comparison,
    Fixture,
    ForeignKey,
    Mode,
    QueryResult,
    Table,
)
from .runner import MAX_DATA_ROWS, MAX_RESULT_ROWS


def _statements(source: str, engine: str, kind: str) -> list[str]:
    """Validate the supported subset, then send the original SQL to the server."""
    parser = import_module("sqlglot")
    exp = parser.exp
    statements = []
    for sql in import_module("sqlparse").split(source):
        try:
            trees = [
                t for t in parser.parse(sql, read=engine) if t and not isinstance(t, exp.Semicolon)
            ]
        except parser.errors.SqlglotError as exc:
            raise CaseError(f"Cannot parse {kind} SQL: {exc}") from exc
        if not trees:
            continue
        if len(trees) != 1:
            raise CaseError("Expected one statement at a time")
        tree = trees[0]
        if engine == "mysql" and "/*!" in sql:
            raise CaseError("MySQL executable comments are unsupported")
        if any(t.db or t.catalog for t in tree.find_all(exp.Table)):
            raise CaseError("Use unqualified tables in a dedicated test database")
        if kind == "schema":
            if not isinstance(tree, exp.Create) or tree.kind not in {"TABLE", "VIEW", "INDEX"}:
                raise CaseError("Only CREATE TABLE, VIEW and INDEX are supported in server schemas")
            if tree.find(exp.TemporaryProperty):
                raise CaseError(
                    "Server mode creates its own temporary namespace. Use ordinary tables"
                )
            if tree.kind == "TABLE" and tree.expression:
                raise CaseError("Use --data for input rows")
            if engine == "mysql" and any(
                isinstance(ref.parent, exp.ColumnConstraint) for ref in tree.find_all(exp.Reference)
            ):
                raise CaseError(
                    "MySQL requires explicit FOREIGN KEY constraints instead of inline REFERENCES"
                )
        elif kind == "data":
            if not isinstance(tree, exp.Insert) or not isinstance(tree.expression, exp.Values):
                raise CaseError("Server fixtures require INSERT ... VALUES statements")
        elif not isinstance(tree, exp.Query) or tree.find(exp.DML, exp.DDL, exp.Into, exp.Lock):
            raise CaseError("Expected a read-only SELECT query")
        statements.append(sql)
    if kind == "query" and len(statements) != 1:
        raise CaseError("Expected one SELECT query")
    return statements


def _connect(engine: str) -> Any:
    key = f"COUNTERROW_{engine.upper()}_DSN"
    dsn = os.getenv(key)
    if not dsn:
        raise CaseError(f"Set {key} for a dedicated test server")
    try:
        if engine == "postgres":
            return import_module("psycopg").connect(dsn, connect_timeout=8)
        url = urlsplit(dsn)
        if (
            url.scheme != "mysql"
            or not url.hostname
            or not url.username
            or url.query
            or url.path not in ("", "/")
        ):
            raise CaseError(f"Use mysql://user:password@host:port with {key}")
        return import_module("pymysql").connect(
            host=url.hostname,
            port=url.port or 3306,
            user=unquote(url.username),
            password=unquote(url.password or ""),
            charset="utf8mb4",
            binary_prefix=True,
            connect_timeout=8,
            read_timeout=15,
            write_timeout=15,
        )
    except (ImportError, CaseError):
        raise
    except Exception:
        raise CaseError(
            f"Could not connect to {engine}. Check {key} and test server permissions."
        ) from None


def _affinity(data_type: str) -> str:
    if data_type == "boolean":
        return "boolean"
    if data_type in {"bytea", "binary", "varbinary", "blob", "longblob", "mediumblob", "tinyblob"}:
        return "blob"
    if "int" in data_type or data_type == "year":
        return "integer"
    if data_type in {"decimal", "numeric", "float", "double", "real", "double precision"}:
        return "numeric"
    return "text"


class ServerRunner:
    def __init__(self, case: Case, mode: Mode, engine: str):
        self.case = case
        self.mode = mode
        self.engine = engine
        self.mysql = engine == "mysql"
        self.namespace = "counterrow_" + uuid4().hex
        self.created = False
        try:
            schema = _statements(case.schema, engine, "schema")
            for query in (case.before, case.after):
                _statements(query, engine, "query")
            self.db = _connect(engine)
        except ImportError as exc:
            raise CaseError(f"Install the {engine} extra with pip install '.[{engine}]'") from exc
        try:
            self.cur = self.db.cursor()
            self.cur.execute("SELECT VERSION()")
            self.version = self.cur.fetchone()[0].split()[0 if self.mysql else 1]
            if self.mysql:
                if "mariadb" in self.version.lower():
                    raise CaseError("Use MySQL 8.4 or newer")
                self.cur.execute("SET SESSION max_execution_time=5000")
                self.cur.execute("SET SESSION foreign_key_checks=1")
                self.cur.execute(
                    "SET SESSION sql_mode='STRICT_ALL_TABLES,ONLY_FULL_GROUP_BY,NO_ENGINE_SUBSTITUTION'"
                )
                self.cur.execute(f"CREATE DATABASE {self.namespace} CHARACTER SET utf8mb4")
                self.created = True
                self.cur.execute(f"USE {self.namespace}")
            else:
                self.cur.execute("SET LOCAL statement_timeout='5s'")
                self.cur.execute(f"CREATE SCHEMA {self.namespace}")
                self.cur.execute(f"SET LOCAL search_path TO {self.namespace}")
            for sql in schema:
                self.cur.execute(sql)
            self.tables = self._inspect()
            self.inserts = []
            for t in self.tables:
                names = ", ".join(self.quote(c.name) for c in t.columns)
                target = f"{self.quote(t.name)} ({names})".replace("%", "%%")
                self.inserts.append(
                    f"INSERT INTO {target} VALUES ({','.join(['%s'] * len(t.columns))})"
                )
            if self.mysql:
                self.db.begin()
        except BaseException as exc:
            self.close()
            if isinstance(exc, CaseError) or not isinstance(exc, Exception):
                raise
            raise CaseError(f"{engine} schema setup failed: {exc}") from exc

    def close(self) -> None:
        try:
            self.db.rollback()
            if self.created:
                self.db.cursor().execute(f"DROP DATABASE {self.namespace}")
        except Exception as exc:
            raise CaseError(f"Check cleanup of test namespace {self.namespace}") from exc
        finally:
            self.db.close()

    def quote(self, name: str) -> str:
        q = chr(96) if self.mysql else '"'
        return q + name.replace(q, q + q) + q

    def _metadata(self, query: str) -> list[tuple]:
        self.cur.execute(query, (self.namespace,))
        return list(self.cur.fetchall())

    def _inspect(self) -> tuple[Table, ...]:
        """Read native catalogs and order tables so parents are inserted first."""
        if self.mysql and self._metadata("""SELECT table_name FROM information_schema.tables
          WHERE table_schema=%s AND table_type='BASE TABLE' AND engine <> 'InnoDB'"""):
            raise CaseError("MySQL requires transactional InnoDB tables")
        if not self.mysql and self._metadata("""SELECT table_name FROM information_schema.columns
            WHERE table_schema=%s AND identity_generation='ALWAYS'"""):
            raise CaseError("Use explicit keys or GENERATED BY DEFAULT for reproducible inputs")
        writable = (
            "c.extra NOT LIKE '%%VIRTUAL GENERATED%%' AND c.extra NOT LIKE '%%STORED GENERATED%%'"
            if self.mysql
            else "c.is_generated='NEVER'"
        )
        columns = self._metadata(f"""SELECT c.table_name,c.column_name,c.data_type,c.is_nullable
          FROM information_schema.columns c JOIN information_schema.tables t
          ON t.table_schema=c.table_schema AND t.table_name=c.table_name
          WHERE c.table_schema=%s AND t.table_type='BASE TABLE' AND {writable}
          ORDER BY c.table_name,c.ordinal_position""")
        keys = self._metadata("""SELECT k.table_name,k.constraint_name,t.constraint_type,k.column_name
          FROM information_schema.key_column_usage k JOIN information_schema.table_constraints t
          ON k.table_schema=t.table_schema AND k.table_name=t.table_name AND k.constraint_name=t.constraint_name
          WHERE k.table_schema=%s AND t.constraint_type IN ('PRIMARY KEY','UNIQUE')
          ORDER BY k.ordinal_position""")
        if self.mysql:
            foreign = self._metadata("""SELECT table_name,constraint_name,column_name,
             referenced_table_name,referenced_column_name FROM information_schema.key_column_usage
             WHERE table_schema=%s AND referenced_table_name IS NOT NULL ORDER BY ordinal_position""")
        else:
            foreign = self._metadata("""SELECT child.relname,k.conname,a.attname,parent.relname,b.attname
              FROM pg_constraint k JOIN pg_class child ON k.conrelid=child.oid
              JOIN pg_class parent ON k.confrelid=parent.oid
              JOIN pg_namespace n ON child.relnamespace=n.oid
              CROSS JOIN LATERAL generate_subscripts(k.conkey,1) AS s(i)
              JOIN pg_attribute a ON a.attrelid=child.oid AND a.attnum=k.conkey[s.i]
              JOIN pg_attribute b ON b.attrelid=parent.oid AND b.attnum=k.confkey[s.i]
              WHERE n.nspname=%s AND k.contype='f' ORDER BY s.i""")
        groups: dict[tuple, list[str]] = defaultdict(list)
        for table, constraint, kind, col in keys:
            groups[table, constraint, kind].append(col)
        fields: dict[str, list[Column]] = defaultdict(list)
        for table, col, dtype, nullable in columns:
            unique = any(t == table and cols == [col] for (t, _, _), cols in groups.items())
            fields[table].append(Column(col, _affinity(dtype), nullable == "YES", unique))
        links: dict[tuple, list[tuple[str, str]]] = defaultdict(list)
        for table, constraint, col, parent, target in foreign:
            links[table, constraint, parent].append((col, target))
        names: list[str] = []
        while len(names) < len(fields):
            ready = sorted(
                t
                for t in fields
                if t not in names and all(p in names for c, _, p in links if c == t)
            )
            if not ready:
                raise CaseError("Server mode needs acyclic foreign keys between writable tables")
            names.extend(ready)

        def index(t: str, col: str) -> int:
            return [c.name for c in fields[t]].index(col)

        tables = []
        for t in names:
            primary = tuple(
                index(t, c)
                for (name, _, kind), cols in groups.items()
                if t == name and kind == "PRIMARY KEY"
                for c in cols
            )
            fks = tuple(
                ForeignKey(
                    tuple(index(t, c) for c, _ in pairs),
                    names.index(p),
                    tuple(index(p, c) for _, c in pairs),
                )
                for (child, _, p), pairs in links.items()
                if child == t
            )
            tables.append(Table(t, tuple(fields[t]), primary, fks))
        return tuple(tables)

    @contextmanager
    def _snapshot(self) -> Iterator[None]:
        try:
            self.cur.execute("SAVEPOINT candidate")
            try:
                yield
            finally:
                self.cur.execute("ROLLBACK TO SAVEPOINT candidate")
                self.cur.execute("RELEASE SAVEPOINT candidate")
        except CaseError:
            raise
        except Exception as exc:
            raise CaseError(f"{self.engine} execution failed: {exc}") from exc

    def load(self, source: str) -> Fixture:
        with self._snapshot():
            for stmt in _statements(source, self.engine, "data"):
                self.cur.execute(stmt)
            result = []
            remaining = MAX_DATA_ROWS
            for table in self.tables:
                cols = ", ".join(self.quote(c.name) for c in table.columns)
                self.cur.execute(
                    f"SELECT {cols} FROM {self.quote(table.name)} LIMIT {remaining + 1}"
                )
                rows = tuple(self.cur.fetchall())
                self._validate_rows(rows)
                remaining -= len(rows)
                if remaining < 0:
                    raise CaseError(f"Fixtures are limited to {MAX_DATA_ROWS} rows")
                result.append(rows)
            return tuple(result)

    @staticmethod
    def _validate_rows(rows: tuple) -> None:
        for row in rows:
            for value in row:
                if value is not None and not isinstance(
                    value, (str, int, float, bytes, Decimal, date, time, timedelta, UUID)
                ):
                    raise CaseError(f"Cast {type(value).__name__} results to a scalar SQL type")
                if (isinstance(value, float) and not math.isfinite(value)) or (
                    isinstance(value, Decimal) and not value.is_finite()
                ):
                    raise CaseError("Nonfinite server numbers are unsupported")

    def _query(self, source: str) -> QueryResult:
        self.cur.execute(source)
        rows = tuple(self.cur.fetchmany(MAX_RESULT_ROWS + 1))
        self._validate_rows(rows)
        if len(rows) > MAX_RESULT_ROWS:
            raise CaseError(f"Result exceeds {MAX_RESULT_ROWS} rows")
        return QueryResult(tuple(col[0] for col in self.cur.description), rows)

    def probe(self, fixture: Fixture) -> Comparison | None:
        with self._snapshot():
            try:
                for sql, rows in zip(self.inserts, fixture, strict=True):
                    # Expected constraint rejections should not abort a psycopg pipeline.
                    if self.mysql and rows:
                        self.cur.executemany(sql, rows)
                    else:
                        for row in rows:
                            self.cur.execute(sql, row)
                if not self.mysql:
                    self.cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            except Exception as exc:
                code = getattr(exc, "sqlstate", "") or ""
                if code.startswith(("23", "22")) or (
                    self.mysql
                    and exc.args
                    and exc.args[0] in {1048, 1062, 1264, 1292, 1366, 1406, 1452, 3819}
                ):
                    return None
                raise
            return Comparison(
                self._query(self.case.before), self._query(self.case.after), self.mode
            )
