"""Public API and counterexample reduction."""

from __future__ import annotations

from contextlib import closing
from itertools import combinations

from .generate import exhaustive_cases, samples, validate
from .model import (
    Case,
    CaseError,
    Comparison,
    Domains,
    Fixture,
    Mode,
    Removal,
    Report,
    Stats,
    key,
    size,
    subset,
)
from .runner import Runner
from .server import ServerRunner

EXACT_LIMIT = 10
MAX_SHRINK_CHECKS = 512
MAX_REMOVALS = 16


def _reduce(runner: Runner | ServerRunner, fixture: Fixture) -> tuple[Fixture, int, str]:
    """Delete chunks for large witnesses, then search the remaining power set by size."""
    checks = 0
    original = size(fixture)

    def fails(candidate: Fixture) -> bool:
        nonlocal checks
        checks += 1
        outcome = runner.probe(candidate)
        return outcome is not None and outcome.reason is not None

    granularity = 2
    while (n := size(fixture)) > EXACT_LIMIT:
        chunk = (n + granularity - 1) // granularity
        for start in range(0, n, chunk):
            if checks >= MAX_SHRINK_CHECKS:
                return fixture, checks, "budget limited"
            keep = set(range(n)).difference(range(start, start + chunk))
            smaller = subset(fixture, keep)
            if fails(smaller):
                fixture = smaller
                granularity = max(2, granularity - 1)
                break
        else:
            if chunk == 1:
                return fixture, checks, "single-row minimal"
            granularity = min(n, granularity * 2)

    label = "minimum subset" if original <= EXACT_LIMIT else "minimum within remainder"
    for count in range(n):
        for keep_indices in combinations(range(n), count):
            candidate = subset(fixture, set(keep_indices))
            if fails(candidate):
                return candidate, checks, label
    return fixture, checks, label


def _removals(runner: Runner | ServerRunner, fixture: Fixture) -> tuple[Removal, ...]:
    if size(fixture) > MAX_REMOVALS:
        return ()
    result: list[Removal] = []
    keep = set(range(size(fixture)))
    for i, group in enumerate(fixture):
        for j in range(len(group)):
            candidate = subset(fixture, keep - {len(result)})
            result.append(Removal(i, j, runner.probe(candidate)))
    return tuple(result)


def _signature(outcome: Comparison) -> tuple:
    return tuple((r.columns, tuple(map(key, r.rows))) for r in (outcome.before, outcome.after))


def check(
    case: Case,
    *,
    mode: Mode = "bag",
    engine: str = "sqlite",
    seed: int = 0,
    trials: int = 400,
    domains: Domains | None = None,
    exhaustive: int | None = None,
    data: str | None = None,
) -> Report:
    """Find the first discrepancy and return an independently replayable fixture.

    Pass data (INSERT statements) to reduce a known example, or exhaustive (a
    total row bound) with complete domains to enumerate small databases.
    """
    if mode not in {"bag", "set", "ordered"}:
        raise CaseError(f"Unknown mode {mode!r}")
    if trials < 1:
        raise CaseError("Trials must be positive")
    if data is not None and (domains is not None or exhaustive is not None):
        raise CaseError("Use data alone, without domains or exhaustive search")

    if engine == "postgresql":
        engine = "postgres"
    if engine not in {"sqlite", "postgres", "mysql"}:
        raise CaseError(f"Unknown engine {engine!r}")
    backend = Runner(case, mode) if engine == "sqlite" else ServerRunner(case, mode, engine)
    with closing(backend) as runner:
        tables = runner.tables
        if domains is None:
            domains = {}
        validate(tables, domains, exhaustive is not None)
        if data is not None:
            strategy = "fixture"
            candidates = iter([runner.load(data)])
        elif exhaustive is not None:
            strategy = "exhaustive"
            candidates = exhaustive_cases(tables, domains, exhaustive)
        else:
            strategy = "sample"
            candidates = samples(case, tables, domains, seed, trials)

        attempted = checked = repeated = shrink_checks = 0
        seen: set[tuple] = set()
        max_rows = [0] * len(tables)
        initial_size = reduction = fixture = comparison = None
        removals: tuple[Removal, ...] = ()
        for candidate in candidates:
            attempted += 1
            if strategy == "sample":
                signature = tuple(tuple(map(key, group)) for group in candidate)
                if signature in seen:
                    repeated += 1
                    continue
                seen.add(signature)
            outcome = runner.probe(candidate)
            if outcome is None:
                continue
            checked += 1
            for i, group in enumerate(candidate):
                max_rows[i] = max(max_rows[i], len(group))
            if outcome.reason is None:
                continue
            initial_size = size(candidate)
            if strategy == "exhaustive":
                fixture, reduction = candidate, "minimum in domain"
            else:
                fixture, shrink_checks, reduction = _reduce(runner, candidate)

            comparison = runner.probe(fixture)
            again = runner.probe(fixture)
            if (
                not comparison
                or not comparison.reason
                or not again
                or _signature(comparison) != _signature(again)
            ):
                raise CaseError(
                    "The discrepancy did not replay reliably. Use deterministic queries."
                )
            removals = _removals(runner, fixture)
            break

        if checked == 0:
            raise CaseError("No valid inputs. Check the schema and fixture.")
        if strategy == "sample" and tables and not any(max_rows) and comparison is None:
            raise CaseError(
                "Only empty databases were checked. Supply domains or increase --trials."
            )
        stats = Stats(
            strategy=strategy,
            attempted=attempted,
            checked=checked,
            repeated=repeated,
            max_rows=tuple(max_rows),
            seed=seed if strategy == "sample" else None,
            bound=exhaustive,
            initial_size=initial_size,
            shrink_checks=shrink_checks,
            reduction=reduction,
        )
        return Report(
            case=case,
            engine=engine,
            engine_version=runner.version,
            mode=mode,
            tables=tables,
            stats=stats,
            fixture=fixture,
            comparison=comparison,
            removals=removals,
            domains={k: tuple(v) for k, v in domains.items()},
        )
