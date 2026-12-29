"""Run both sides on one in-memory SQLite snapshot, rolling back after each probe."""

from __future__ import annotations

import sqlite3 as sql
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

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

MAX_RESULT_ROWS = 2_000
MAX_DATA_ROWS = 10_000
MAX_VM_STEPS = 5_000_000


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _statements(source: str) -> Iterator[str]:
    start = 0
    for i, char in enumerate(source):
        if char == ";" and sql.complete_statement(source[start : i + 1]):
            yield source[start : i + 1]
            start = i + 1
    if source[start:].strip():
        yield source[start:]


def _affinity(declaration: str) -> str:
    # The order is significant per SQLite's type affinity rules.
    name = declaration.upper()
    if "INT" in name:
        return "integer"
    if any(t in name for t in ("CHAR", "CLOB", "TEXT")):
        return "text"
    if not name or "BLOB" in name:
        return "blob"
    if any(t in name for t in ("REAL", "FLOA", "DOUB")):
        return "real"
    return "numeric"


def _inspect(db: sql.Connection) -> tuple[Table, ...]:
    tables = []
    for (name,) in db.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' "
        "AND name NOT GLOB 'sqlite_*' ORDER BY name"
    ):
        info = list(db.execute(f"PRAGMA table_xinfo({quote(name)})"))
        fields = [col for col in info if col[6] == 0]
        primary = tuple(i for _, i in sorted((col[5], i) for i, col in enumerate(fields) if col[5]))
        unique = set()
        for _, index_name, is_unique, _, partial in db.execute(f"PRAGMA index_list({quote(name)})"):
            if is_unique and not partial:
                parts = list(db.execute(f"PRAGMA index_info({quote(index_name)})"))
                if len(parts) == 1:
                    unique.add(parts[0][2])
        columns = tuple(
            Column(
                col[1],
                _affinity(col[2]),
                not col[3] and not (col[5] and col[2].upper() == "INTEGER" and len(primary) == 1),
                (len(primary) == 1 and bool(col[5])) or col[1] in unique,
            )
            for col in fields
        )
        tables.append(Table(name, columns, primary))

    lookup = {t.name.lower(): i for i, t in enumerate(tables)}

    def index(table: Table, name: str) -> int:
        for i, col in enumerate(table.columns):
            if col.name.lower() == name.lower():
                return i
        raise CaseError(f"Unsupported or missing foreign key column {table.name}.{name}")

    for i, table in enumerate(tables):
        groups: dict[int, list[tuple]] = {}
        for link in db.execute(f"PRAGMA foreign_key_list({quote(table.name)})"):
            groups.setdefault(link[0], []).append(link)
        links = []
        for group in groups.values():
            group.sort(key=lambda part: part[1])
            name = group[0][2]
            if name.lower() not in lookup:
                raise CaseError(f"Missing parent table {name} referenced by {table.name}")
            parent = lookup[name.lower()]
            child_columns = tuple(index(table, part[3]) for part in group)
            targets = (
                tables[parent].primary
                if group[0][4] is None
                else tuple(index(tables[parent], part[4]) for part in group)
            )
            if len(child_columns) != len(targets):
                raise CaseError(f"Invalid foreign key from {table.name} to {name}")
            links.append(ForeignKey(child_columns, parent, targets))
        tables[i] = replace(table, foreign=tuple(links))
    return tuple(tables)


_READ = {sql.SQLITE_SELECT, sql.SQLITE_READ, sql.SQLITE_RECURSIVE}
_DDL = {
    sql.SQLITE_CREATE_TABLE,
    sql.SQLITE_CREATE_INDEX,
    sql.SQLITE_CREATE_VIEW,
    sql.SQLITE_REINDEX,
}
_UNSTABLE = {
    "random",
    "randomblob",
    "changes",
    "total_changes",
    "last_insert_rowid",
    "current_date",
    "current_time",
    "current_timestamp",
    "load_extension",
}


class Runner:
    version = sql.sqlite_version

    def __init__(self, case: Case, mode: Mode):
        self.case = case
        self.mode = mode
        self.db = sql.connect(":memory:", isolation_level=None, cached_statements=0)
        try:
            self.db.setlimit(sql.SQLITE_LIMIT_ATTACHED, 0)
            self.db.setlimit(sql.SQLITE_LIMIT_LENGTH, 4_000_000)
            self.db.setlimit(sql.SQLITE_LIMIT_SQL_LENGTH, 1_000_000)
            self.db.execute("PRAGMA foreign_keys = ON")
            self.db.execute("PRAGMA trusted_schema = OFF")
            with self._user_sql("schema"):
                for statement in _statements(case.schema):
                    self.db.execute(statement)
            self.tables = _inspect(self.db)
            self.inserts = tuple(
                f"INSERT OR ABORT INTO {quote(t.name)} "
                f"({', '.join(quote(c.name) for c in t.columns)}) "
                f"VALUES ({', '.join('?' for _ in t.columns)})"
                for t in self.tables
            )
            for t in self.tables:
                if self.db.execute(f"SELECT 1 FROM {quote(t.name)} LIMIT 1").fetchone():
                    raise CaseError(
                        "schema.sql must contain definitions only. Use --data for rows."
                    )
            self.db.execute("PRAGMA foreign_key_check").fetchall()
            # Compile the queries even if every proposed fixture will be invalid.
            for label, query in (("before", case.before), ("after", case.after)):
                with self._user_sql(label):
                    if not self.db.execute("EXPLAIN " + query).fetchone():
                        raise CaseError(f"Missing {label} query")
        except BaseException as exc:
            self.db.close()
            if isinstance(exc, sql.Error):
                raise CaseError(f"schema: {exc}") from exc
            raise

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def _user_sql(self, phase: str) -> Iterator[None]:
        ticks = MAX_VM_STEPS // 1_000

        def budget() -> int:
            nonlocal ticks
            ticks -= 1
            return int(ticks < 0)

        def authorize(action: int, arg: str | None, name: str | None, *_: str | None) -> int:
            if action in _READ:
                return sql.SQLITE_OK
            if action == sql.SQLITE_FUNCTION and (name or "").lower() not in _UNSTABLE:
                return sql.SQLITE_OK
            if phase == "schema" and (
                action in _DDL
                or (arg == "sqlite_master" and action in {sql.SQLITE_INSERT, sql.SQLITE_UPDATE})
            ):
                return sql.SQLITE_OK
            if phase == "data" and action == sql.SQLITE_INSERT:
                return sql.SQLITE_OK
            return sql.SQLITE_DENY

        self.db.set_authorizer(authorize)
        self.db.set_progress_handler(budget, 1_000)
        try:
            yield
        except sql.Error as exc:
            detail = "SQLite execution budget exceeded" if ticks < 0 else str(exc)
            raise CaseError(f"{phase}: {detail}") from exc
        finally:
            self.db.set_progress_handler(None, 0)
            self.db.set_authorizer(None)

    @contextmanager
    def _snapshot(self) -> Iterator[None]:
        self.db.execute("SAVEPOINT candidate")
        try:
            self.db.execute("PRAGMA defer_foreign_keys = ON")
            yield
        finally:
            # An interrupted write can already have rolled back the transaction.
            if self.db.in_transaction:
                self.db.execute("ROLLBACK TO candidate")
                self.db.execute("RELEASE candidate")

    def load(self, source: str) -> Fixture:
        """Materialize an existing SQL fixture with all default values resolved."""
        with self._snapshot():
            with self._user_sql("data"):
                for statement in _statements(source):
                    self.db.execute(statement)
            violation = self.db.execute("PRAGMA foreign_key_check").fetchone()
            if violation:
                raise CaseError(f"data: foreign key violation in {violation[0]}")
            remaining = MAX_DATA_ROWS
            fixture = []
            for table in self.tables:
                names = ", ".join(quote(c.name) for c in table.columns)
                rows = tuple(
                    self.db.execute(
                        f"SELECT {names} FROM {quote(table.name)} NOT INDEXED LIMIT ?",
                        (remaining + 1,),
                    )
                )
                remaining -= len(rows)
                if remaining < 0:
                    raise CaseError(f"data: use a fixture with at most {MAX_DATA_ROWS} rows")
                fixture.append(rows)
            return tuple(fixture)

    def _query(self, label: str, source: str) -> QueryResult:
        with self._user_sql(label):
            cursor = self.db.execute(source)
            if not cursor.description:
                raise CaseError(f"{label}: expected a SELECT query")
            rows = tuple(cursor.fetchmany(MAX_RESULT_ROWS + 1))
            if len(rows) > MAX_RESULT_ROWS:
                raise CaseError(f"{label}: result exceeds {MAX_RESULT_ROWS} rows")
            return QueryResult(tuple(col[0] for col in cursor.description), rows)

    def populate(self, fixture: Fixture) -> bool:
        """Load a candidate inside the caller's transaction, checking deferred keys."""
        try:
            for insert, rows in zip(self.inserts, fixture, strict=True):
                if rows:
                    self.db.executemany(insert, rows)
            return self.db.execute("PRAGMA foreign_key_check").fetchone() is None
        except sql.IntegrityError:
            return False
        except sql.Error as exc:
            raise CaseError(f"fixture: {exc}") from exc

    def probe(self, fixture: Fixture) -> Comparison | None:
        """None denotes a rejected input, never an agreement."""
        with self._snapshot():
            if not self.populate(fixture):
                return None
            return Comparison(
                self._query("before", self.case.before),
                self._query("after", self.case.after),
                self.mode,
            )
