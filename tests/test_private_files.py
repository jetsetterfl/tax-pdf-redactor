import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from check_private_files import blocked  # noqa: E402


def test_documents_lists_and_reports_are_blocked():
    bad = ["a.pdf", "x/B.PDF", "data/notes.md", "r.private.toml", "f/private.toml", "Redacted_a.pdf",
           "Redacted_a_report.txt", "scan.jpg", "w2.tif", "k1.xlsx"]
    good = ["README.md", "redactor.py", "docs/images/before-after.png", "pyproject.toml", "tests/test_private_files.py"]
    assert blocked(bad + good) == bad
