"""Two complementary searches. The target database decides whether a generated input is legal."""

from __future__ import annotations

import math
import random
import re
from collections.abc import Iterator, Mapping, Sequence
from itertools import combinations_with_replacement, product

from .model import Case, CaseError, Column, Domains, Fixture, Row, Table, Value

# The scanner only suggests values. It is deliberately not a SQL parser.
_TOKEN = re.compile(
    r"""--[^\n]*|/\*.*?\*/|'(?:''|[^'])*'|"(?:""|[^"])*"|"""
    r"""\[[^]]*\]|\x60[^\x60]*\x60|[a-z_]\w*|(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?|"""
    r"""<=|>=|<>|!=|==|\S""",
    re.IGNORECASE | re.DOTALL,
)
_COMPARISONS = {"=", "==", "<", ">", "<=", ">=", "!=", "<>", "is", "like", "glob"}
_LIMIT = 2**63
MAX_LAYOUTS = 100_000
MAX_BOUND = 32


def _unique(values: list[Value]) -> tuple[Value, ...]:
    return tuple({(type(v), v): v for v in values}.values())


def _valid(value: Value) -> bool:
    if type(value) is int:
        return -_LIMIT <= value < _LIMIT
    if type(value) is float:
        return math.isfinite(value)
    return value is None or isinstance(value, (str, bytes))


def _hints(case: Case) -> dict[str, list[Value]]:
    """Associate common predicate literals with the column on their left."""
    hints: dict[str, list[Value]] = {}
    for source in (case.before, case.after, case.schema):
        tokens = [
            m[0] if m[0].startswith("'") else m[0].lower()
            for m in _TOKEN.finditer(source)
            if not m[0].startswith(("--", "/*"))
        ]
        for i, token in enumerate(tokens):
            if token.startswith("'"):
                value: Value = token[1:-1].replace("''", "'")
            elif token[0].isdigit() or token.startswith(".") and len(token) > 1:
                try:
                    value = float(token) if "." in token or "e" in token else int(token)
                except ValueError:
                    continue
            else:
                continue

            pos = i - 1
            if pos >= 0 and tokens[pos] == "-" and isinstance(value, (int, float)):
                value = -value
                pos -= 1
            if pos < 1 or not _valid(value):
                continue
            if tokens[pos] == "and":
                # Skip the lower endpoint, including a possible unary minus.
                shift = 3 if pos >= 3 and tokens[pos - 2] == "-" else 2
                if pos <= shift or tokens[pos - shift] != "between":
                    continue
                pos -= shift
            elif tokens[pos] in {",", "("}:
                while pos >= 0 and tokens[pos] not in {"(", ")"}:
                    pos -= 1
                if pos < 2 or tokens[pos - 1] != "in":
                    continue
                pos -= 1
            elif tokens[pos] not in _COMPARISONS and tokens[pos] != "between":
                continue
            col_pos = pos - 1
            if tokens[col_pos] == "not":
                col_pos -= 1
            if col_pos < 0:
                continue
            column = tokens[col_pos].strip('"[]\x60').replace('""', '"')
            dest = hints.setdefault(column, [])
            if tokens[pos] in {"like", "glob"} and isinstance(value, str):
                dest.append(re.sub(r"[%_*?]", "a", value))
            # A strict CHECK boundary would invalidate the initial shape.
            # Try its nearest integer on the permitted side first.
            if (
                source == case.schema
                and isinstance(value, (int, float))
                and tokens[pos] in {">", "<"}
            ):
                inside = value + (1 if tokens[pos] == ">" else -1)
                if _valid(inside):
                    dest.append(inside)
            dest.append(value)
            if isinstance(value, (int, float)):
                dest.extend(x for x in (value + 1, value - 1) if _valid(x))
    return hints


def _pool(column: Column, hints: list[Value]) -> tuple[Value, ...]:
    values: list[Value]
    if column.affinity == "boolean":
        values = [True, False]
    elif column.affinity == "text":
        values = [str(v) for v in hints]
        values.extend(["a", "b", "", "A", "0", " ", "c", "d"])
    elif column.affinity == "blob":
        values = [*hints, b"a", b"b", b"", b"c", b"d"]
    else:
        values = [v for v in hints if isinstance(v, (int, float))]
        values.extend([1, 2, 0, -1, 3, 10, 100])
        if column.affinity != "integer":
            values.extend([0.5, -0.5])
    if column.nullable:
        values.append(None)
    return _unique(values)


def validate(tables: tuple[Table, ...], domains: Domains, exhaustive: bool) -> None:
    if not isinstance(domains, Mapping):
        raise CaseError("Domains must be a JSON object keyed by table.column")
    names = {f"{t.name}.{c.name}" for t in tables for c in t.columns}
    for name, values in domains.items():
        if name not in names:
            raise CaseError(f"Unknown domain {name!r}. Use exact table.column names.")
        if (
            not isinstance(values, Sequence)
            or isinstance(values, (bytes, str))
            or not values
            or not all(map(_valid, values))
        ):
            raise CaseError(f"{name} needs a nonempty array of supported input values")
    if exhaustive and (missing := names - domains.keys()):
        raise CaseError("Exhaustive search needs domains for " + ", ".join(sorted(missing)))


def exhaustive_cases(tables: tuple[Table, ...], domains: Domains, bound: int) -> Iterator[Fixture]:
    """Enumerate row multisets by increasing total cardinality, including duplicates."""
    if not 0 <= bound <= MAX_BOUND:
        raise CaseError(f"--exhaustive must be between 0 and {MAX_BOUND}")
    pools = [[_unique(list(domains[f"{t.name}.{c.name}"])) for c in t.columns] for t in tables]
    count = sum(math.prod(map(len, pool)) for pool in pools)
    # Stars and bars with an extra "unused row" slot.
    if math.comb(count + bound, bound) > MAX_LAYOUTS:
        raise CaseError(
            f"Search space exceeds {MAX_LAYOUTS:,} layouts. Reduce the row bound or domains."
        )
    yield tuple(() for _ in tables)
    if not bound:
        return
    rows = [(i, row) for i, pool in enumerate(pools) for row in product(*pool)]
    for length in range(1, bound + 1):
        for choice in combinations_with_replacement(rows, length):
            grouped: list[list[Row]] = [[] for _ in tables]
            for index, row in choice:
                grouped[index].append(row)
            yield tuple(tuple(group) for group in grouped)


def samples(
    case: Case, tables: tuple[Table, ...], domains: Domains, seed: int, trials: int
) -> Iterator[Fixture]:
    """Favor shared parents, missing children, boundary values and repeated rows."""
    rng = random.Random(seed)
    hints = _hints(case)
    pools = [
        [
            tuple(domains[f"{t.name}.{c.name}"])
            if f"{t.name}.{c.name}" in domains
            else _pool(c, hints.get(c.name.lower(), []))
            for c in t.columns
        ]
        for t in tables
    ]
    required = [
        (i, fk.parent)
        for i, table in enumerate(tables)
        for fk in table.foreign
        if all(not table.columns[c].nullable for c in fk.columns)
    ]
    yield tuple(() for _ in tables)
    n = len(tables)
    for attempt in range(trials - 1):
        # Start with five deterministic shapes to cover common join bugs
        # before mixing in seeded random choices.
        step = attempt % (6 + 2 * n)
        sweep = attempt // (6 + 2 * n)
        noisy = sweep > 0 or step == 5
        if step < 5:
            counts = [[1, 2, 2, 1, 3][step]] * n
        elif step == 5:
            counts = [rng.randrange(5) for _ in tables]
        elif step < 6 + n:
            counts = [int(i != step - 6) for i in range(n)]
        else:
            counts = [int(i == step - 6 - n) for i in range(n)]

        # Complete parent chains when focusing on one child table. When a
        # table is intentionally absent, omit its required children as well.
        for _ in range(n):
            changed = False
            for child, parent_index in required:
                if counts[child] and not counts[parent_index]:
                    if 6 <= step < 6 + n:
                        counts[child] = 0
                    else:
                        counts[parent_index] = 1
                    changed = True
            if not changed:
                break

        data: list[list[list[Value]]] = []
        for i, table in enumerate(tables):
            group = []
            for j in range(counts[i]):
                row = []
                for k, column in enumerate(table.columns):
                    values = pools[i][k]
                    if step == 3 and None in values and k not in table.primary:
                        value = None
                    elif column.unique or k in table.primary:
                        value = values[(j + sweep) % len(values)]
                    elif noisy:
                        # Predicates and CHECK constraints often use a small
                        # vocabulary. Favor it without excluding other values.
                        preferred = len(hints.get(column.name.lower(), ()))
                        if preferred and rng.random() < 0.65:
                            value = rng.choice(values[:preferred])
                        else:
                            value = rng.choice(values)
                    else:
                        value = values[(j if step == 2 else 0) % len(values)]
                    row.append(value)
                group.append(row)
            data.append(group)

        # Choose one parent for the whole composite key. Propagate inherited
        # keys through chains, independent of declaration order. The database will
        # reject incompatible cycles and domain overrides.
        links = []
        for i, table in enumerate(tables):
            for fk in table.foreign:
                parents = data[fk.parent]
                for j, row in enumerate(data[i]):
                    parent = None
                    if parents:
                        parent = (
                            rng.choice(parents)
                            if noisy
                            else parents[(j if step == 2 else 0) % len(parents)]
                        )
                    for col, target in zip(fk.columns, fk.targets, strict=True):
                        if f"{table.name}.{table.columns[col].name}" in domains:
                            continue
                        if table.columns[col].nullable and (
                            parent is None or step == 3 or (noisy and rng.randrange(8) == 0)
                        ):
                            row[col] = None
                        elif parent is not None:
                            links.append((row, col, parent, target))
        for _ in range(n):
            changed = False
            for row, col, parent_row, target in links:
                if row[col] != parent_row[target] or type(row[col]) is not type(parent_row[target]):
                    row[col] = parent_row[target]
                    changed = True
            if not changed:
                break
        yield tuple(tuple(tuple(row) for row in group) for group in data)
