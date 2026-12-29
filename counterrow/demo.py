"""An offline installation check with a known counterexample and a corrected query."""

import sqlite3
import sys
from dataclasses import replace
from pathlib import Path

from .model import Case, CaseError, Domains
from .output import render_html
from .search import check

CASE = Case(
    name="refunds",
    schema="""CREATE TABLE sales (id INTEGER PRIMARY KEY);
CREATE TABLE refunds (sale_id INTEGER REFERENCES sales(id));""",
    before="""SELECT id FROM sales AS s
WHERE NOT EXISTS (
  SELECT 1 FROM refunds AS r WHERE r.sale_id = s.id
);""",
    after="""SELECT id FROM sales
WHERE id NOT IN (SELECT sale_id FROM refunds);""",
)
FIX = """SELECT id FROM sales
WHERE id NOT IN (
  SELECT sale_id FROM refunds WHERE sale_id IS NOT NULL
);"""


def demo(path: Path | None) -> int:
    domains: Domains = {"sales.id": [1, 2], "refunds.sale_id": [1, 2, None]}
    failure = check(CASE, domains=domains, exhaustive=4)
    fixed = check(replace(CASE, after=FIX), domains=domains, exhaustive=4)
    if (
        failure.comparison is None
        or failure.comparison.before.rows != ((1,),)
        or failure.comparison.after.rows != ()
        or fixed.different
        or fixed.stats.checked != 35
    ):
        raise CaseError("The refunds demo did not reproduce the expected results")
    html = render_html(failure)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(html)
    print(f"Demo passed on Python {sys.version.split()[0]} and SQLite {sqlite3.sqlite_version}.")
    print("A NULL refund hides sale 1 with NOT IN. NOT EXISTS keeps it.")
    print("Filtering out NULLs restored agreement on all 35 valid inputs up to four rows.")
    if path is not None:
        print(f"Open {path} in a browser to explore the failure.")
    return 0
