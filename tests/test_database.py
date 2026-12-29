import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from counterrow import Case, CaseError, check
from counterrow.output import save_database

from .test_output import run_cli
from .test_search import EXAMPLES, example


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "review" / "case.sqlite"
        self.folder = EXAMPLES / "billing"

    def test_reopen_reduced_incident(self):
        status, _, error = run_cli(
            self.folder, "--data", self.folder / "incident.sql", "--save-db", self.path
        )
        self.assertEqual((status, error), (1, ""))
        case = example("billing")
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM items").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT * FROM orders").fetchall(), [(4003,)])
            self.assertEqual(db.execute(case.before).fetchall(), [(4003, 3800)])
            self.assertEqual(db.execute(case.after).fetchall(), [(4003, 7600)])

    def test_keeps_blob_text_view_and_generated_column(self):
        case = Case(
            """
          CREATE TABLE t(b BLOB, s TEXT, n INT GENERATED ALWAYS AS (length(b)) STORED);
          CREATE VIEW v AS SELECT * FROM t;
        """,
            "SELECT * FROM v",
            "SELECT * FROM v WHERE 0",
        )
        report = check(case, data="INSERT INTO t VALUES(X'00ff', 'a'||char(0)||'b')")
        save_database(report, self.path)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(
                db.execute(case.before).fetchone(), (bytes([0, 255]), "a" + chr(0) + "b", 2)
            )

    def test_no_clobber_or_output_collisions(self):
        status, _, error = run_cli(self.folder, "--report", self.path, "--save-db", self.path)
        self.assertEqual(status, 2)
        self.assertIn("separate paths", error)
        self.assertFalse(self.path.exists())
        self.path.parent.mkdir()
        self.path.write_bytes(b"keep")
        status, _, error = run_cli(self.folder, "--save-db", self.path)
        self.assertEqual(status, 2)
        self.assertIn("Refusing to overwrite", error)
        self.assertEqual(self.path.read_bytes(), b"keep")

    def test_clean_run_writes_nothing(self):
        code, _, _ = run_cli(
            self.folder, "--after", self.folder / "fixed.sql", "--save-db", self.path
        )
        self.assertEqual(code, 0)
        with self.assertRaises(CaseError):
            save_database(check(Case("", "SELECT 1", "SELECT 1"), trials=1), self.path)
        self.assertFalse(self.path.exists())

    def test_empty_witness_is_a_database(self):
        save_database(check(Case("", "SELECT 1", "SELECT 2")), self.path)
        self.assertTrue(self.path.read_bytes().startswith(b"SQLite format 3"))
