import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from counterrow.cli import main

from .test_output import embedded, run_cli


class DemoTests(unittest.TestCase):
    def test_no_arguments_needed(self):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["demo"]), 0)
        self.assertIn("35 valid inputs", output.getvalue())

    def test_demo_report_and_existing_file(self):
        with (
            TemporaryDirectory() as folder,
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            path = Path(folder) / "report folder" / "test.html"
            cmd = ["demo", "--report", str(path)]
            self.assertEqual(main(cmd), 0)
            data = embedded(path.read_text(encoding="utf-8"))
            self.assertEqual(data["comparison"]["before"]["rows"], [["1"]])
            self.assertEqual(data["comparison"]["after"]["rows"], [])
            path.write_bytes(b"keep")
            self.assertEqual(main(cmd), 2)
            self.assertEqual(path.read_bytes(), b"keep")

    def test_windows_style_files(self):
        with TemporaryDirectory() as folder:
            for name, contents in {
                "schema.sql": "CREATE TABLE t (n INT);",
                "before.sql": "SELECT n FROM t;",
                "after.sql": "SELECT n FROM t WHERE n > 1;",
                "domains.json": json.dumps({"t.n": [1, 2]}),
            }.items():
                (Path(folder) / name).write_bytes((contents + "\r\n").encode("utf-8-sig"))
            status, _, error = run_cli(folder, "--exhaustive", "1")
            self.assertEqual((status, error), (1, ""))
