"""Exercise the installed CLI and zipapp from outside the source tree on every OS."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str], folder: Path) -> None:
    subprocess.run([*command, "demo", "--report", "demo.html"], cwd=folder, check=True)
    assert "Counterrow" in (folder / "demo.html").read_text(encoding="utf-8")
    result = subprocess.run(
        [*command, "check", str(ROOT / "examples/billing"), "--json", "--save-db", "case.sqlite"],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stderr
    assert json.loads(result.stdout)["comparison"]["after"]["rows"] == [[101, 9800]]
    with closing(sqlite3.connect(folder / "case.sqlite")) as db:
        for query, expected in [("before", 4900), ("after", 9800)]:
            sql = (ROOT / f"examples/billing/{query}.sql").read_text(encoding="utf-8")
            assert db.execute(sql).fetchall() == [(101, expected)]


if __name__ == "__main__":
    for command in [["counterrow"], [sys.executable, "-I", str(ROOT / "dist/counterrow.pyz")]]:
        with TemporaryDirectory(prefix="counterrow check ") as tmp:
            run(command, Path(tmp))
