"""Download blank IRS forms for tests/test_irs_forms.py. They are public, and stay out of Git."""
import sys
import urllib.request
from pathlib import Path

FORMS = ["f1040", "f1040sb", "f1040sc", "f1040se", "f8879", "f1065", "f1065sk1", "f1120s", "f1120ssk", "f1120", "f1041", "f1041sk1", "fw2"]
FOLDER = Path(__file__).resolve().parent.parent / "tests" / "irs_forms"

if __name__ == "__main__":
    FOLDER.mkdir(exist_ok=True)
    for name in FORMS:
        address = f"https://www.irs.gov/pub/irs-pdf/{name}.pdf"
        request = urllib.request.Request(address, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=60) as r:
            data = r.read()
        if not data.startswith(b"%PDF"):
            sys.exit(f"{address} did not return a PDF")
        (FOLDER / f"{name}.pdf").write_bytes(data)
        print(f"{name}.pdf  {len(data) // 1024} KB")
