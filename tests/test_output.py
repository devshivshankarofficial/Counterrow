import io
import json
import re
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from counterrow import Case, CaseError, check
from counterrow.cli import main
from counterrow.output import fixture_sql, render_html, replay_sql, to_dict

from .test_search import EXAMPLES, example


def run_cli(*args):
    output, error = io.StringIO(), io.StringIO()
    with redirect_stdout(output), redirect_stderr(error):
        status = main(["check", *map(str, args)])
    return status, output.getvalue(), error.getvalue()


def embedded(html):
    match = re.search(r'<script type="application/json" id="payload">(.*?)</script>', html)
    return json.loads(match[1])


class ExportTests(unittest.TestCase):
    def test_replay_stands_alone(self):
        c = example("billing")
        r = check(c)
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(replay_sql(r))
            self.assertFalse(db.in_transaction)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            for query, expected in [(c.before, r.comparison.before), (c.after, r.comparison.after)]:
                self.assertEqual(tuple(db.execute(query)), expected.rows)

    def test_delimiters_defaults_blob_null_and_real(self):
        c = Case(
            """CREATE TABLE "odd""name" (
                    "a;b" TEXT DEFAULT 'a; b', b BLOB, c TEXT, d REAL, e INTEGER, f INTEGER
                ) -- trailing comment""",
            'SELECT * FROM "odd""name" -- trailing comment',
            'SELECT * FROM "odd""name" WHERE 0',
        )
        r = check(
            c,
            data="""-- A tricky ; comment
            INSERT INTO "odd""name" (b,c,d,e,f)
            VALUES (X'00ff', 'O''Malley' || char(0), -3.125, NULL, 9223372036854775807);""",
        )
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(replay_sql(r))
            self.assertEqual(
                db.execute(c.before).fetchone(),
                ("a; b", b"\x00\xff", "O'Malley\x00", -3.125, None, 2**63 - 1),
            )
        self.assertEqual(check(c, data=fixture_sql(r)).comparison, r.comparison)
        self.assertEqual(to_dict(r)["tables"][0]["rows"][0][1], {"blob_hex": "00ff"})
        data = embedded(render_html(r))
        self.assertEqual(data["tables"][0]["rows"][0][-1], "9223372036854775807")

    def test_embedded_html_remains_inert(self):
        name = "</script><script>unexpected()</script>"
        r = check(Case("", f"SELECT '{name}'", "SELECT 0", name))
        html = render_html(r)
        self.assertNotIn(name, html)
        self.assertEqual(embedded(html)["case"]["name"], name)
        self.assertEqual(embedded(html)["sql"], replay_sql(r))

    def test_empty_failure_and_agreement_are_distinct(self):
        empty = check(Case("", "SELECT 1", "SELECT 2"))
        self.assertEqual(check(empty.case, data=fixture_sql(empty)).comparison, empty.comparison)
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(replay_sql(empty))
        matched = check(Case("", "SELECT 1", "SELECT 1"), trials=1)
        self.assertIsNone(embedded(render_html(matched))["sql"])
        with self.assertRaises(CaseError):
            replay_sql(matched)


class CommandLineTests(unittest.TestCase):
    def test_module_entry_point(self):
        result = subprocess.run(
            [sys.executable, "-m", "counterrow", "check", str(EXAMPLES / "outer-join")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("DIFFERENT", result.stdout)
        self.assertIn("open_tickets", result.stdout)
        self.assertFalse(result.stderr)

    def test_json_and_artifacts_then_verify_fix(self):
        folder = EXAMPLES / "billing"
        with TemporaryDirectory() as tmp:
            sql = Path(tmp) / "replay.sql"
            data = Path(tmp) / "saved" / "rows.sql"
            html = Path(tmp) / "report.html"
            code, stdout, stderr = run_cli(
                folder, "--json", "--report", html, "--sql", sql, "--save-data", data
            )
            self.assertEqual((code, stderr), (1, ""))
            obj = json.loads(stdout)
            self.assertEqual(obj["version"], 1)
            self.assertEqual(obj["status"], "different")
            self.assertEqual(obj["comparison"]["after"]["rows"], [[101, 9800]])
            self.assertEqual(embedded(html.read_text(encoding="utf-8"))["sql"], sql.read_text())
            code, stdout, stderr = run_cli(
                folder, "--after", folder / "fixed.sql", "--data", data, "--report", html
            )
            self.assertEqual((code, stderr), (0, ""))
            self.assertIn("NO DIFFERENCE FOUND", stdout)
            self.assertEqual(
                embedded(html.read_text(encoding="utf-8"))["status"], "no_difference_found"
            )

    def test_exit_status_for_invalid_case(self):
        folder = EXAMPLES / "refunds"
        for option in [
            ["--after", folder / "missing.sql"],
            ["--domains", folder / "schema.sql"],
            ["--trials", "0"],
            ["--seed", "1", "--exhaustive", "2"],
            ["--domains", folder / "domains.json", "--data", folder / "schema.sql"],
            ["--report", folder / "before.sql"],
            ["--sql", "result.sql", "--report", "result.sql"],
        ]:
            with self.subTest(option=option):
                code, stdout, stderr = run_cli(folder, *option)
                self.assertEqual((code, stdout), (2, ""))
                self.assertIn("counterrow:", stderr)

    def test_clean_exhaustive_does_not_create_a_reproduction(self):
        folder = EXAMPLES / "refunds"
        with TemporaryDirectory() as tmp:
            sql = Path(tmp) / "replay.sql"
            code, stdout, stderr = run_cli(
                folder, "--after", folder / "fixed.sql", "--exhaustive", "4", "--sql", sql
            )
            self.assertEqual((code, stderr), (0, ""))
            self.assertIn("35 checked", stdout)
            self.assertFalse(sql.exists())
