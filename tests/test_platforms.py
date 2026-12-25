"""Starting, stopping, and the file window on each system."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import dialogs  # noqa: E402
import redactor  # noqa: E402


@pytest.fixture
def scripts(tmp_path):
    folder, ending = {"darwin": ("mac", "sh"), "win32": ("windows", "bat")}.get(sys.platform, ("linux", "sh"))
    env = {**os.environ, "TAX_PDF_REDACTOR_RUN_DIR": str(tmp_path / "run"), "TAX_PDF_REDACTOR_NO_BROWSER": "1"}

    def run(verb):
        path = str(ROOT / "scripts" / folder / f"{verb}.{ending}")
        # Output goes to a file: a pipe would stay open for as long as the server runs.
        with open(tmp_path / "out.txt", "w+b") as out:
            code = subprocess.run([path], env=env, cwd=tmp_path, stdin=subprocess.DEVNULL, stdout=out,
                                  stderr=subprocess.STDOUT, timeout=120).returncode
            out.seek(0)
            return code, out.read().decode("utf-8", "replace")

    yield run
    run("stop")


def test_start_reopen_and_stop(scripts, tmp_path):
    code, said = scripts("start")
    assert code == 0 and "is running" in said, said
    address = re.search(r"http://127\.0\.0\.1:\d+/#\S+", said)[0]
    code, said = scripts("start")
    assert code == 0 and "already running" in said and address in said, said
    code, said = scripts("stop")
    assert code == 0 and "stopped" in said, said
    assert not (tmp_path / "run" / "server").exists()
    code, said = scripts("stop")
    assert code == 0 and "not running" in said, said


def test_stale_record_never_touches_another_program(scripts, tmp_path):
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (tmp_path / "run").mkdir()
        (tmp_path / "run" / "server").write_text(f"{other.pid}\nhttp://127.0.0.1:9/#x\n")
        code, said = scripts("stop")
        assert code == 0 and "not running" in said and other.poll() is None
    finally:
        other.kill()


class Answer:
    def __init__(self, code, out=b"", err=b""):
        self.returncode, self.stdout, self.stderr = code, out, err


@pytest.mark.parametrize("system,answer,expected", [
    ("darwin", Answer(0, "/Users/x/Étude 2025.pdf\n".encode()), "/Users/x/Étude 2025.pdf"),
    ("darwin", Answer(1, b"", b"User canceled. (-128)"), None),
    ("win32", Answer(0, "C:\\Users\\x\\Étude 2025.pdf".encode()), "C:\\Users\\x\\Étude 2025.pdf"),
    ("win32", Answer(0, b""), None),
    ("linux", Answer(0, b"/home/x/a b.pdf\n"), "/home/x/a b.pdf"),
    ("linux", Answer(1), None),
])
def test_file_window_answers(monkeypatch, system, answer, expected):
    monkeypatch.setattr(dialogs.sys, "platform", system)
    monkeypatch.setattr(dialogs.subprocess, "run", lambda *a, **k: answer)
    got = dialogs.ask("file")
    assert got == (Path(expected) if expected else None)


@pytest.mark.parametrize("system", ["darwin", "win32"])
def test_broken_file_window_is_explained(monkeypatch, system):
    monkeypatch.setattr(dialogs.sys, "platform", system)
    monkeypatch.setattr(dialogs.subprocess, "run", lambda *a, **k: Answer(1, b"", b"boom"))
    with pytest.raises(redactor.RedactionError, match="Drop the PDF"):
        dialogs.ask("folder")


def test_private_files_are_written_byte_for_byte(tmp_path):
    redactor.write_private(tmp_path / "x", b"a\nb\r\n\x1a")
    assert (tmp_path / "x").read_bytes() == b"a\nb\r\n\x1a"


def test_list_with_accents_reads_back(tmp_path):
    d = redactor.Draft(people=[("Taxpayer", "Zoë Núñez"), ("Business", "Café Société LLC")])
    redactor.write_private(tmp_path / "l.toml", redactor.draft_text(d, "").encode())
    people = redactor.load_profile(tmp_path / "l.toml").people
    assert [(p.name, p.entity) for p in people] == [("Zoë Núñez", False), ("Café Société LLC", True)]


def test_stopping_waits_for_windows_to_let_go_of_the_log(tmp_path, monkeypatch):
    import launch
    log, tries = tmp_path / "log", []
    log.write_text("x")
    real = Path.unlink

    def held(self, missing_ok=False):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError(13, "in use")
        real(self, missing_ok)
    monkeypatch.setattr(Path, "unlink", held)
    launch.remove(log)
    assert not log.exists()
