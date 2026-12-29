"""Command line entry point. A difference is exit 1, a failed check is exit 2."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .demo import demo
from .model import Case, CaseError
from .output import fixture_sql, render_html, replay_sql, save_database, summary, to_dict
from .search import check


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="counterrow", description="Find data that breaks a SQL rewrite."
    )
    commands = root.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("demo", help="verify the installation with a built-in SQL example")
    sample.add_argument("--report", type=Path, help="write a new offline HTML file")
    run = commands.add_parser("check", help="compare two SELECT queries")
    run.add_argument(
        "--engine", choices=["sqlite", "postgres", "postgresql", "mysql"], default="sqlite"
    )
    run.add_argument("case", type=Path, help="directory with schema.sql, before.sql and after.sql")
    run.add_argument("--before", type=Path, help="override before.sql with this file")
    run.add_argument("--after", type=Path, help="override after.sql with this file")
    run.add_argument(
        "--mode",
        choices=["bag", "set", "ordered"],
        default="bag",
        help="compare duplicates (default), distinct rows, or a sequence",
    )
    run.add_argument(
        "--domains",
        type=Path,
        help="table.column value arrays (default: case/domains.json if present)",
    )
    strategy = run.add_mutually_exclusive_group()
    strategy.add_argument("--trials", type=int, help="number of inputs to sample (default: 400)")
    strategy.add_argument(
        "--exhaustive",
        type=int,
        metavar="N",
        help="enumerate row multisets with at most N total rows",
    )
    strategy.add_argument(
        "--data", type=Path, help="test and reduce an existing SQL fixture of INSERT statements"
    )
    run.add_argument("--seed", type=int, help="sampling seed (default: 0)")
    run.add_argument("--json", action="store_true", help="emit versioned JSON on stdout")
    run.add_argument("--report", type=Path, help="write a self-contained HTML report")
    run.add_argument("--sql", type=Path, help="write standalone SQL on a difference")
    run.add_argument("--save-data", type=Path, help="write reduced INSERTs on a difference")
    run.add_argument(
        "--save-db",
        type=Path,
        help="create a new SQLite file with the reduced input on a difference",
    )
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "demo":
            return demo(args.report)
        if args.save_db and args.engine != "sqlite":
            raise CaseError("--save-db requires SQLite. Use --sql for a native reproduction.")
        if args.seed is not None and (args.exhaustive is not None or args.data):
            raise CaseError("--seed applies only to sampling")
        if args.data and args.domains:
            raise CaseError("--domains cannot be used with --data")
        inputs: set[Path] = set()

        def read(path: Path) -> str:
            inputs.add(path.resolve())
            return path.read_text(encoding="utf-8-sig")

        directory = args.case
        case = Case(
            read(directory / "schema.sql"),
            read(args.before or directory / "before.sql"),
            read(args.after or directory / "after.sql"),
            directory.resolve().name,
        )
        domains = None
        default = directory / "domains.json"
        if not args.data and (args.domains or default.is_file()):
            domains = json.loads(read(args.domains or default))
            if not isinstance(domains, dict):
                raise CaseError("Domains must be a JSON object")
        report = check(
            case,
            mode=args.mode,
            engine=args.engine,
            seed=args.seed or 0,
            trials=400 if args.trials is None else args.trials,
            domains=domains,
            exhaustive=args.exhaustive,
            data=read(args.data) if args.data else None,
        )
        outputs = [(args.report, render_html)]
        if report.different:
            outputs.extend([(args.sql, replay_sql), (args.save_data, fixture_sql)])
        paths = [path.resolve() for path, _ in outputs if path]
        database = args.save_db if report.different else None
        if database:
            paths.append(database.resolve())
        if len(paths) != len(set(paths)) or set(paths) & inputs:
            raise CaseError("Inputs and outputs must use separate paths")
        if database:
            save_database(report, database)
        for path, render in outputs:
            if path:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(render(report), encoding="utf-8")
        print(json.dumps(to_dict(report), allow_nan=False) if args.json else summary(report))
        return int(report.different)
    except (CaseError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"counterrow: {exc}", file=sys.stderr)
        return 2
