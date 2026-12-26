"""Long returns are shared between helper processes. The result must be exactly the same."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pymupdf
import pytest

import redactor

PROFILE = redactor.Profile([redactor.Person("Marisol Okonkwo", "Taxpayer", True),
                            redactor.Person("Harborview Lantern LLC", "Business", False, True)], ["4821 Broadway"])


def mixed_return() -> bytes:
    """Typed, scanned, sideways, blank and boxed pages. The account number is only labelled on the
    last page, so the first pages depend on what is learned there."""
    doc = pymupdf.open()
    lines = ["Marisol Okonkwo 222-33-4444", "4821 Broadway", "Harborview Lantern LLC partnership income",
             "Total wages salaries tips interest dividends before other income", "Reference 5512 3498 107",
             "Repairs insurance taxes utilities depreciation supplies travel management cleaning advertising"]
    for kind in ("typed", "scan", "sideways", "blank", "picture", "typed"):
        page = doc.new_page()
        if kind == "blank":
            continue
        for i, line in enumerate(lines * 3):
            page.insert_text((60, 90 + 24 * i), line, fontsize=11)
        page.draw_rect((55, 600, 400, 640))
        page.insert_text((60, 625), "Account number 55123498107", fontsize=11) if len(doc) == 6 else None
        if kind in {"scan", "sideways"}:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2) * pymupdf.Matrix(90 if kind == "sideways" else 0))
            doc.delete_page(-1)
            page = doc.new_page(width=pix.width / 2, height=pix.height / 2)
            page.insert_image(page.rect, pixmap=pix)
        if kind == "picture":
            page.insert_image((420, 60, 560, 120), pixmap=doc[0].get_pixmap(clip=(55, 75, 300, 100), dpi=150))
    return doc.tobytes()


def work(data: bytes, boxes=None):
    quiet = lambda *_: None
    src, pages = redactor.read_document(data, log=quiet)
    done = redactor.redact_document(src, pages, PROFILE, set(), "last4", boxes, log=quiet)
    out = pymupdf.open(stream=done.data)
    seen = [(p.get_text("words"), p.get_pixmap(dpi=100).samples) for p in out]
    return ([(p.native, p.ocr, p.withheld, p.pictures, [(o.words, tuple(o.back)) for o in p.others]) for p in pages],
            seen, [(i.page, i.kind, i.label) for i in done.items], done.questions, done.unused, done.unlisted,
            redactor.pictures(src, 100, 75), redactor.pictures(redactor.Document(done.data), 100, 75))


@pytest.fixture
def always(monkeypatch):
    """Use helpers however short the return is and however small the computer."""
    monkeypatch.setattr(redactor, "helper_count", lambda pages, size: 2)


def children() -> set[int]:
    if os.name == "nt":
        # Only Python, because PowerShell itself is a child of ours while it looks.
        ask = (f"Get-CimInstance Win32_Process | Where-Object {{ $_.ParentProcessId -eq {os.getpid()} "
               "-and $_.Name -like 'python*' } | ForEach-Object { $_.ProcessId }")
        run = subprocess.run(["powershell", "-NoProfile", "-Command", ask], capture_output=True, text=True, check=True)
        return {int(x) for x in run.stdout.split()}
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    rows = [line.split(None, 2) for line in out.splitlines()]
    return {int(r[0]) for r in rows if int(r[1]) == os.getpid() and len(r) > 2 and "spawn_main" in r[2]}


def test_helpers_change_nothing_in_the_result(monkeypatch):
    data, boxes = mixed_return(), {0: [pymupdf.Rect(300, 300, 360, 330)]}
    monkeypatch.setattr(redactor, "helper_count", lambda pages, size: 0)
    alone = work(data, boxes)
    used, real = [], redactor.ProcessPoolExecutor
    monkeypatch.setattr(redactor, "helper_count", lambda pages, size: 2)
    monkeypatch.setattr(redactor, "ProcessPoolExecutor", lambda *a, **k: used.append(1) or real(*a, **k))
    shared = work(data, boxes)
    assert used
    for before, after in zip(alone, shared, strict=True):
        assert before == after


def test_short_returns_and_small_computers_do_without_helpers(monkeypatch):
    monkeypatch.setattr(redactor.os, "cpu_count", lambda: 16)
    assert redactor.helper_count(3, 10**6) == 0
    assert 2 <= redactor.helper_count(300, 10**6) <= 6
    assert redactor.helper_count(300, 250 * 10**6) == 2, "each helper holds a copy of the file"
    monkeypatch.setattr(redactor.os, "cpu_count", lambda: 2)
    assert redactor.helper_count(300, 10**6) == 0


def test_locked_return_opens_in_the_helpers_too(always):
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page().insert_text((60, 90), "Wages salaries tips interest dividends income")
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="opensesame", owner_pw="other")
    _, pages = redactor.read_document(data, "opensesame", log=lambda *_: None)
    assert all("Wages" in [w.text for w in p.ocr] for p in pages)


class Halt(Exception):
    pass


def test_stop_ends_the_helpers_soon(always):
    before = children()

    def step(done, total):
        assert children() - before
        raise Halt

    started = []
    with pytest.raises(Halt):
        redactor.read_document(mixed_return(), log=lambda *_: started.append(time.monotonic()), step=step)
    assert time.monotonic() - started[0] < 60
    assert not children() - before


def test_a_helper_that_dies_stops_the_work_with_an_error(always):
    before, killed = children(), []

    def step(done, total):
        if not killed:
            for pid in children() - before:
                killed.append(pid)
                os.kill(pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)

    with pytest.raises(redactor.RedactionError, match="helper"):
        redactor.read_document(mixed_return() , log=lambda *_: None, step=step)
    assert killed


def test_work_goes_on_without_helpers_when_they_cannot_start(always, monkeypatch):
    def refuse(*_, **__):
        raise PermissionError("blocked")
    monkeypatch.setattr(redactor, "ProcessPoolExecutor", refuse)
    _, pages = redactor.read_document(mixed_return(), log=lambda *_: None)
    assert len(pages) == 6


def test_helpers_do_not_outlive_a_program_that_is_killed(tmp_path):
    """They hold a copy of the return, so they must go when the app goes, however it ends."""
    script = tmp_path / "work.py"
    script.write_text(f"""import sys; sys.path.insert(0, {str(Path(redactor.__file__).parent)!r})
import redactor, pymupdf, time
redactor.helper_count = lambda pages, size: 2
if __name__ == "__main__":
    doc = pymupdf.open(); doc.new_page(); src = redactor.Document(doc.tobytes())
    with src.helped():
        print(*src.helpers._processes, flush=True); time.sleep(60)
""")
    run = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    helpers = [int(x) for x in run.stdout.readline().split()]
    assert helpers
    run.kill()
    run.wait()

    def alive(pid):
        if os.name == "nt":
            listed = subprocess.run(["tasklist", "/NH", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
            return str(pid) in listed.split()
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(state) and not state.startswith("Z")
    for _ in range(50):
        if not any(map(alive, helpers)):
            return
        time.sleep(0.2)
    pytest.fail("a helper is still running")
