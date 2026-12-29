"""Portable SQL, machine-readable results, terminal summary and offline report."""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import date, time, timedelta
from decimal import Decimal
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

from .model import CaseError, Comparison, QueryResult, Report, Value, size
from .runner import Runner, quote


def literal(value: Value, engine: str = "sqlite") -> str:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, timedelta):
        if engine == "mysql":
            seconds, micros = divmod(abs(value) // timedelta(microseconds=1), 1000000)
            hours, rest = divmod(seconds, 3600)
            sign = "-" if value < timedelta(0) else ""
            return f"'{sign}{hours:02}:{rest // 60:02}:{rest % 60:02}.{micros:06}'"
        return f"INTERVAL '{value // timedelta(microseconds=1)} microseconds'"
    if isinstance(value, (date, time, UUID)):
        return literal(str(value), engine)
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if engine == "postgres" and isinstance(value, bytes):
        return f"decode('{value.hex()}', 'hex')"
    if engine == "mysql" and isinstance(value, str) and ("\\" in value or "\x00" in value):
        return f"CONVERT(X'{value.encode().hex()}' USING utf8mb4)"
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        return f"X'{value.hex().upper()}'"
    if isinstance(value, str):
        if "\x00" in value:
            return f"CAST({literal(value.encode())} AS TEXT)"
        return "'" + value.replace("'", "''") + "'"
    if isinstance(value, float) and not math.isfinite(value):
        if math.isnan(value):
            raise CaseError("NaN is not a SQLite storage value")
        return "-1e999" if value < 0 else "1e999"
    return repr(value)


def fixture_sql(report: Report) -> str:
    """Return only INSERTs so this output can be fed straight back to --data."""
    if report.fixture is None:
        raise CaseError("No discrepancy to export")

    def identifier(name: str) -> str:
        if report.engine == "mysql":
            return chr(96) + name.replace(chr(96), chr(96) * 2) + chr(96)
        return quote(name)

    lines = ["-- Counterrow input rows"]
    for table, rows in zip(report.tables, report.fixture, strict=True):
        names = ", ".join(identifier(c.name) for c in table.columns)
        for row in rows:
            values = ", ".join(literal(v, report.engine) for v in row)
            lines.append(f"INSERT INTO {identifier(table.name)} ({names}) VALUES ({values});")
    return "\n".join(lines) + "\n"


def save_database(report: Report, destination: Path) -> None:
    """Create a new SQLite file containing only the schema and reduced input."""
    if report.fixture is None:
        raise CaseError("No discrepancy to export")
    if report.engine != "sqlite":
        raise CaseError("Use replay_sql for server cases")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # A fresh runner avoids retaining deleted rows from earlier, larger probes.
    # Publish only a closed, complete database. A hard link also fails safely
    # if another process creates the destination during export.
    try:
        with TemporaryDirectory(dir=destination.parent) as folder:
            staged = Path(folder) / "fixture.sqlite"
            with closing(Runner(report.case, report.mode)) as runner:
                runner.db.execute("BEGIN")
                runner.db.execute("PRAGMA defer_foreign_keys = ON")
                if not runner.populate(report.fixture):
                    raise CaseError("Reduced input failed constraint checks during export")
                runner.db.commit()
                with closing(sqlite3.connect(staged)) as db:
                    runner.db.backup(db)
                    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                        raise CaseError("Exported database failed SQLite integrity checks")
            destination.hardlink_to(staged)
    except FileExistsError as exc:
        raise CaseError(f"Refusing to overwrite {destination}") from exc
    except sqlite3.Error as exc:
        raise CaseError(f"Database export failed: {exc}") from exc


def _terminated(sql: str) -> str:
    source = sql.strip()
    return source + ("\n" if sqlite3.complete_statement(source) else "\n;\n")


def replay_sql(report: Report) -> str:
    """Recreate the reduced input in an empty database of the same engine."""
    if report.engine != "sqlite":
        return (
            f"-- Counterrow reproduction for {report.engine}. Use a fresh test database.\n"
            + _terminated(report.case.schema)
            + "\n"
            + fixture_sql(report)
            + "\n-- Before\n"
            + _terminated(report.case.before)
            + "\n-- After\n"
            + _terminated(report.case.after)
        )
    return (
        "-- Counterrow reproduction. Run in an empty SQLite database.\n"
        "PRAGMA foreign_keys = ON;\nBEGIN;\n"
        + _terminated(report.case.schema)
        + "\nPRAGMA defer_foreign_keys = ON;\n"
        + fixture_sql(report)
        + "COMMIT;\n\n-- Before\n"
        + _terminated(report.case.before)
        + "\n-- After\n"
        + _terminated(report.case.after)
    )


def _value(value: Value, display: bool, engine: str) -> Any:
    if display:
        return literal(value, engine)
    if isinstance(value, (Decimal, date, time, timedelta, UUID)):
        return {type(value).__name__.lower(): str(value)}
    if isinstance(value, bytes):
        return {"blob_hex": value.hex()}
    if isinstance(value, float) and not math.isfinite(value):
        return {"real": literal(value)}
    return value


def _outcome(comparison: Comparison | None, display: bool, engine: str) -> dict | None:
    if comparison is None:
        return None

    def result(r: QueryResult, changed: list[int]) -> dict:
        return {
            "columns": r.columns,
            "rows": [[_value(v, display, engine) for v in row] for row in r.rows],
            "changed": changed,
        }

    old, new = comparison.changed()
    return {
        "reason": comparison.reason,
        "before": result(comparison.before, old),
        "after": result(comparison.after, new),
    }


def to_dict(report: Report, *, display: bool = False) -> dict:
    engine = report.engine
    tables = []
    for i, table in enumerate(report.tables):
        tables.append(
            {
                "name": table.name,
                "columns": [c.name for c in table.columns],
                "rows": None
                if report.fixture is None
                else [[_value(v, display, engine) for v in row] for row in report.fixture[i]],
            }
        )
    return {
        "version": 1,
        "status": "different" if report.different else "no_difference_found",
        "sqlite_version": report.engine_version if report.engine == "sqlite" else None,
        "engine": report.engine,
        "engine_version": report.engine_version,
        "case": asdict(report.case),
        "mode": report.mode,
        "domains": {
            k: [_value(v, display, engine) for v in values] for k, values in report.domains.items()
        },
        "stats": {**asdict(report.stats), "invalid": report.stats.invalid},
        "tables": tables,
        "comparison": _outcome(report.comparison, display, engine),
        "removals": [
            {"table": r.table, "row": r.row, "outcome": _outcome(r.outcome, display, engine)}
            for r in report.removals
        ],
    }


def render_html(report: Report) -> str:
    """Serialize values as SQL literals to preserve 64-bit integers in JavaScript."""
    payload = to_dict(report, display=True)
    payload["sql"] = replay_sql(report) if report.different else None
    encoded = json.dumps(payload, allow_nan=False).replace("<", r"\u003c")
    template = files("counterrow").joinpath("report.html").read_text(encoding="utf-8")
    return template.replace("<!--DATA-->", encoded)


def _short(text: str) -> str:
    clean = text.encode("unicode_escape").decode("ascii")
    return clean if len(clean) <= 140 else clean[:137] + "..."


def summary(report: Report) -> str:
    s = report.stats
    result = "DIFFERENT" if report.different else "NO DIFFERENCE FOUND"
    lines = [
        f"{result}  {_short(report.case.name)}  [{report.mode}]  {report.engine} {report.engine_version}",
        f"  {s.strategy}  |  {s.checked} checked  |  {s.invalid} invalid",
    ]
    if s.strategy == "sample":
        lines[-1] += f"  |  {s.repeated} repeated  |  seed {s.seed}"
    elif s.strategy == "exhaustive":
        lines[-1] += f"  |  up to {s.bound} rows"
    if report.fixture is None or report.comparison is None:
        if report.tables:
            lines.append("  Maximum rows tested per table")
        for table, count in zip(report.tables, s.max_rows, strict=True):
            lines.append(f"    {_short(table.name)}  {count}")
        if s.strategy == "sample":
            lines.append("  Sampling cannot prove equivalence.")
        if s.strategy == "exhaustive":
            lines.append("  Complete only for the supplied domains and row bound.")
        return "\n".join(lines)
    lines.append(
        f"  {s.initial_size} -> {size(report.fixture)} input rows  |  {s.reduction}"
        f"  |  {report.comparison.reason}\n"
    )
    for table, rows in zip(report.tables, report.fixture, strict=True):
        header = f"{table.name}({', '.join(c.name for c in table.columns)})"
        if rows:
            lines.append("  " + _short(header))
            for row in rows[:6]:
                lines.append("    " + _short(", ".join(map(literal, row))))
            if len(rows) > 6:
                lines.append(f"    ... {len(rows) - 6} more")
    lines.append("")
    old, new = report.comparison.changed()
    for name, result_set, changed in (
        ("Before", report.comparison.before, old),
        ("After", report.comparison.after, new),
    ):
        count = len(result_set.rows)
        label = "row" if count == 1 else "rows"
        lines.append(f"  {name}  {_short(' | '.join(result_set.columns))}  ({count} {label})")
        for index in changed[:6]:
            lines.append(
                f"    #{index + 1}  " + _short(" | ".join(map(literal, result_set.rows[index])))
            )
        if len(changed) > 6:
            lines.append(f"    ... {len(changed) - 6} more changed")
    return "\n".join(lines)
