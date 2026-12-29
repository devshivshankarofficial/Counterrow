"""Build a portable Python zip application from the runtime files only."""

from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def build(target: Path) -> None:
    source = ROOT / "counterrow"
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(target, "w") as archive:
        archive.writestr(
            "__main__.py", "from counterrow.cli import main\nraise SystemExit(main())\n"
        )
        for path in sorted(source.glob("*.py")) + [source / "report.html", ROOT / "LICENSE"]:
            archive.write(path, path.relative_to(ROOT))


if __name__ == "__main__":
    build(ROOT / "dist/counterrow.pyz")
