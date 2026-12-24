"""Fail if a document, private list or report is about to be shared through Git."""
import re
import subprocess
import sys

BLOCKED = re.compile(r"(^|/)(data|redacted)/|\.pdf$|(^|\.|/)private\.toml$|(^|/)redacted_|_report\.txt$|"
                     r"\.(?:tiff?|heic|jpe?g|docx?|xlsx?)$", re.I)


def blocked(paths: list[str]) -> list[str]:
    return [p for p in paths if BLOCKED.search(p)]


if __name__ == "__main__":
    tracked = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout.decode().split("\0")
    if found := blocked(tracked):
        # Say how many, not which: a file name can itself be private, and build logs are public.
        sys.exit(f"{len(found)} file(s) look like real documents, private lists or reports. "
                 "Remove them from Git, including its history, before pushing.")
    print("No private files are tracked.")
