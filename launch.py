"""Start and stop Tax PDF Redactor in the background. Used by the scripts for each system."""
from __future__ import annotations

import hmac
import http.client
import json
import os
import secrets
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
RUN = Path(os.environ.get("TAX_PDF_REDACTOR_RUN_DIR") or HERE / ".run")
RECORD, LOG = RUN / "server", RUN / "log"
# Not in a hidden folder: some Linux browsers may not read those.
PAGE = Path(os.environ.get("TAX_PDF_REDACTOR_RUN_DIR") or HERE) / "open-tax-pdf-redactor.html"


def record() -> tuple[int, str] | None:
    """The process number and address the running server wrote down."""
    try:
        pid, url, *_ = RECORD.read_text(encoding="utf-8").split("\n")
        return int(pid), url
    except (OSError, ValueError):
        return None


def ask(url: str, method: str, path: str, with_key: bool = True) -> tuple[int, dict] | None:
    """Talk to the server. None if nothing that knows our secret is there."""
    where = urlsplit(url)
    try:
        c = http.client.HTTPConnection(where.hostname, where.port, timeout=3)
        c.request(method, path, b"" if method == "POST" else None, {"X-Redactor-Key": where.fragment} if with_key else {})
        r = c.getresponse()
        body = r.read()
        found = json.loads(body or b"{}")
        return (r.status, found) if r.status != 403 and isinstance(found, dict) else None
    except (OSError, ValueError, http.client.HTTPException):
        return None


def genuine(url: str) -> bool:
    """Is it our own server, and not another program that got its old port? It has to prove that
    it knows the secret before we send the secret or open the page."""
    nonce = secrets.token_hex(16)
    answer = ask(url, "GET", f"/api/hello/{nonce}", with_key=False)
    proof = hmac.new(urlsplit(url).fragment.encode(), nonce.encode(), "sha256").hexdigest()
    return bool(answer) and hmac.compare_digest(str(answer[1].get("proof", "")).encode(), proof.encode())


def running() -> tuple[int, str, dict] | None:
    known = record()
    if not known or not genuine(known[1]):
        return None
    answer = ask(known[1], "GET", "/api/state")
    return (*known, answer[1]) if answer and "phase" in answer[1] else None


def spawn() -> subprocess.Popen:
    RUN.mkdir(mode=0o700, exist_ok=True)
    RECORD.unlink(missing_ok=True)
    command = [sys.executable, str(HERE / "app.py"), "--no-browser", "--run-file", str(RECORD)]
    with open(LOG, "wb") as log:
        common = dict(cwd=HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log)
        if os.name != "nt":
            return subprocess.Popen(command, start_new_session=True, **common)
        hidden = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:  # outlive the window that started us
            return subprocess.Popen(command, creationflags=hidden | subprocess.CREATE_BREAKAWAY_FROM_JOB, **common)
        except OSError:
            return subprocess.Popen(command, creationflags=hidden, **common)


def show(url: str) -> bool:
    """Open the address in the browser. On Linux a program's arguments are visible to other
    people using the computer, so there the secret goes through a private file instead."""
    if sys.platform in {"darwin", "win32"} and not os.environ.get("BROWSER"):
        return webbrowser.open(url)
    from redactor import write_private
    page = f'<!doctype html><meta charset="utf-8"><title>Tax PDF Redactor</title><script>location.replace({json.dumps(url)})</script>'
    write_private(PAGE, page.encode())
    return webbrowser.open(PAGE.as_uri())


def start() -> int:
    from redactor import __version__
    live = running()
    if live and live[2].get("version") != __version__:
        print("An older version of Tax PDF Redactor is still running. Run the stop script, then start again.", file=sys.stderr)
        return 1
    if live:
        print("Tax PDF Redactor is already running. Opening its window.")
    else:
        child = spawn()
        for _ in range(300):
            if (live := running()) or child.poll() is not None:
                break
            time.sleep(0.2)
        if not live:
            print("Tax PDF Redactor did not start.", LOG.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
            return 1
        print("Tax PDF Redactor is running on this computer only. Use the stop script when you are finished.")
    if os.environ.get("TAX_PDF_REDACTOR_NO_BROWSER") or not show(live[1]):
        print(f"Open this address: {live[1]}")
    return 0


def remove(path: Path) -> None:
    """Delete a file. Windows refuses while the closing server still has it open, so try for a while."""
    for _ in range(50):
        try:
            return path.unlink(missing_ok=True)
        except PermissionError:
            time.sleep(0.1)


def stop() -> int:
    live = running()
    if not live:
        RECORD.unlink(missing_ok=True)
        print("Tax PDF Redactor is not running.")
        return 0
    pid, url, _ = live
    ask(url, "POST", "/api/quit")
    for _ in range(50):
        if not running():
            for path in (RECORD, LOG, PAGE):
                remove(path)
            print("Tax PDF Redactor stopped. The return was cleared from memory.")
            return 0
        time.sleep(0.2)
    print(f"Tax PDF Redactor did not stop. End process {pid} yourself.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    if sys.argv[1:] not in (["start"], ["stop"]):
        sys.exit("usage: launch.py start|stop")
    sys.exit(start() if sys.argv[1] == "start" else stop())
