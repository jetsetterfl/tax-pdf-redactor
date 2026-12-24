"""Download blank IRS forms for tests/test_irs_forms.py. They are public, and stay out of Git."""
import hashlib
import os
import sys
import urllib.request
from pathlib import Path

FORMS = {  # name: SHA-256 of the version the tests were written for
    "f1040": "b9c7d6f6027374fdd5dc4688bd9c8b1098084fabe719910aa2607c8e897ee2ef",
    "f1040sb": "f4b1827b12113dcdc2b5e14181b3c658fa5553a277dea02e5106000b592815af",
    "f1040sc": "cc44e7d1150e54d991835814c1191f60a32617730ca9e50e6f532b51293a86b4",
    "f1040se": "e42733cb9e7e8de228a0d8d98a0194600d62d344db5e41c77fe3f8b66e64dafa",
    "f8879": "37eef83ab02392f24de8ceaa7a572349a34036393476e0dc65e9a130a290af58",
    "f1065": "8cdecda303779fcb1fba87596b8d91bef3d875661f114e8d3ce41babecac59e6",
    "f1065sk1": "a58d19ac9f6833957a1b76bf405578a6b72bed6f9f4f8542ece1cf2ed4da56b5",
    "f1120s": "1a421bec88ddc9abe4a9b3435d5e8189c2298b2e51b5abb648b799c3094bc1b8",
    "f1120ssk": "ced863e62c277207571694290b7295c2ba0f758fdb9b1324379938043e1c8a3b",
    "f1120": "016c7fb4042a565c23a98014b17019af7ddc89e3260dd3f926b84d6688b7be6e",
    "f1041": "cbedfd3a6e761d0df36e05a7ba8f7acc9048d6b4fceb37572d10737ca9db63ba",
    "f1041sk1": "1fff3be843556c396f41374c4da81786ffeb9f2d9ccaf55676bbac95224c040e",
    "fw2": "55084dd96f9f368ca54bcbcb38c4f1c4aeb521ccd61bcc58d413bdfb18017a8a",
}
FOLDER = Path(__file__).resolve().parent.parent / "tests" / "irs_forms"

if __name__ == "__main__":
    FOLDER.mkdir(exist_ok=True)
    problems = []
    for name, known in FORMS.items():  # one that fails must not stop the others
        address = f"https://www.irs.gov/pub/irs-pdf/{name}.pdf"
        request = urllib.request.Request(address, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                data = r.read()
        except OSError as e:
            problems.append(f"{address} could not be downloaded ({e}). Its tests will be skipped.")
            continue
        if hashlib.sha256(data).hexdigest() != known:
            problems.append(f"The IRS has changed {address}. Its tests will be skipped. Check the box numbers in "
                            "tests/test_irs_forms.py, then update the SHA-256 here.")
            continue
        (FOLDER / f"{name}.pdf").write_bytes(data)
        print(f"{name}.pdf  {len(data) // 1024} KB")
    if problems:
        for p in problems:
            print(f"::warning::{p}" if os.environ.get("GITHUB_ACTIONS") else p)
        sys.exit(1)
