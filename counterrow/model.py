"""Data shared by the search, SQLite runner, and output formats."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Literal, TypeAlias
from uuid import UUID

Value: TypeAlias = int | float | str | bytes | Decimal | date | time | timedelta | UUID | None
Row: TypeAlias = tuple[Value, ...]
Rows: TypeAlias = tuple[Row, ...]
# A fixture is ordered by table, then by insertion order within each table.
Fixture: TypeAlias = tuple[Rows, ...]
Mode: TypeAlias = Literal["bag", "set", "ordered"]
Domains: TypeAlias = Mapping[str, Sequence[Value]]


class CaseError(ValueError):
    """A case cannot be tested reliably."""


@dataclass(frozen=True)
class Column:
    name: str
    affinity: str
    nullable: bool
    unique: bool


@dataclass(frozen=True)
class ForeignKey:
    columns: tuple[int, ...]
    parent: int
    targets: tuple[int, ...]


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Column, ...]
    primary: tuple[int, ...]
    foreign: tuple[ForeignKey, ...] = ()


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: Rows


def key(row: Row) -> tuple[tuple[type, Value], ...]:
    """Python equates 1 and 1.0. SQLite clients can see the type change."""
    return tuple((type(value), value) for value in row)


@dataclass(frozen=True)
class Comparison:
    before: QueryResult
    after: QueryResult
    mode: Mode

    @property
    def reason(self) -> str | None:
        if len(self.before.columns) != len(self.after.columns):
            return "column count"
        left = [key(row) for row in self.before.rows]
        right = [key(row) for row in self.after.rows]
        if self.mode == "ordered" and left != right:
            return "row order" if Counter(left) == Counter(right) else "ordered rows"
        if self.mode == "set":
            return None if set(left) == set(right) else "distinct rows"
        if Counter(left) != Counter(right):
            return "multiplicity" if set(left) == set(right) else "row values"
        return None

    def changed(self) -> tuple[list[int], list[int]]:
        """Indices of unmatched rows on each side, pairing duplicates once."""

        def unmatched(this: Rows, other: Rows) -> list[int]:
            if self.mode == "ordered":
                return [i for i, r in enumerate(this) if i >= len(other) or key(r) != key(other[i])]
            remaining = Counter(map(key, other))
            indices = []
            for i, row in enumerate(this):
                k = key(row)
                if not remaining[k]:
                    indices.append(i)
                elif self.mode == "bag":
                    remaining[k] -= 1
            return indices

        left, right = self.before.rows, self.after.rows
        return unmatched(left, right), unmatched(right, left)


@dataclass(frozen=True)
class Case:
    schema: str
    before: str
    after: str
    name: str = "Query comparison"


@dataclass(frozen=True)
class Stats:
    strategy: str
    attempted: int
    checked: int
    repeated: int
    max_rows: tuple[int, ...]
    seed: int | None
    bound: int | None
    initial_size: int | None
    shrink_checks: int
    reduction: str | None

    @property
    def invalid(self) -> int:
        return self.attempted - self.checked - self.repeated


@dataclass(frozen=True)
class Removal:
    table: int
    row: int
    outcome: Comparison | None  # None means that removing this row violates a constraint.


@dataclass(frozen=True)
class Report:
    case: Case
    mode: Mode
    tables: tuple[Table, ...]
    stats: Stats
    fixture: Fixture | None
    comparison: Comparison | None
    removals: tuple[Removal, ...]
    domains: Domains
    engine: str
    engine_version: str

    @property
    def different(self) -> bool:
        return self.comparison is not None


def size(fixture: Fixture) -> int:
    return sum(map(len, fixture))


def subset(fixture: Fixture, indices: set[int]) -> Fixture:
    cursor = 0
    result = []
    for rows in fixture:
        result.append(tuple(row for i, row in enumerate(rows, cursor) if i in indices))
        cursor += len(rows)
    return tuple(result)
