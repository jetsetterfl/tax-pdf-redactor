"""The local window's server: who it answers, and the full flow."""
import http.client
import json
import os
import sys
import threading
import time
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import redactor  # noqa: E402
from test_draft import SECRETS, make  # noqa: E402
from test_redactor import assert_clean, ocr_text  # noqa: E402


@pytest.fixture
def server():
    srv, url = app.make_server()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    token = url.split("#")[1]

    def call(method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=60)
        c.request(method, path, body, {"X-Redactor-Key": token, **{k.replace("_", "-"): v for k, v in headers.items()}})
        r = c.getresponse()
        return r.status, r.read(), dict(r.getheaders())

    def settle():
        while (s := json.loads(call("GET", "/api/state")[1]))["busy"]:
            time.sleep(0.1)
        return s

    call.settle, call.srv = settle, srv
    yield call
    srv.shutdown()
    srv.server_close()


def test_only_answers_this_machine_and_this_window(server):
    assert server.srv.server_address[0] == "127.0.0.1"
    assert server("GET", "/api/state", X_Redactor_Key="wrong")[0] == 403
    assert server("POST", "/api/clear", "", X_Redactor_Key="")[0] == 403
    assert server("GET", "/api/state", Host="evil.example")[0] == 403
    assert server("GET", "/", Host="evil.example")[0] == 403
    code, html, headers = server("GET", "/")
    assert code == 200 and "default-src 'none'" in headers["Content-Security-Policy"]
    assert b"http://" not in html and b"https://" not in html  # nothing loaded from outside


def test_full_flow_writes_nothing_to_disk(server, tmp_path, monkeypatch):
    data = make(tmp_path / "Marisol_Okonkwo-Reyes_2025.pdf").read_bytes()
    monkeypatch.chdir(tmp_path)
    before = sorted(tmp_path.rglob("*"))
    assert server("POST", "/api/open", data, X_Name="Marisol_Okonkwo-Reyes_2025.pdf")[0] == 200
    s = server.settle()
    assert s["phase"] == "list" and not s["error"] and len(s["draft"]["people"]) == 5
    body = {"people": s["draft"]["people"], "literals": s["draft"]["streets"], "keep": [], "ssn": "full",
            "boxes": {"0": [[470 / 612, 250 / 792, 540 / 612, 264 / 792]]}}
    assert server("POST", "/api/redact", json.dumps(body))[0] == 200
    s = server.settle()
    assert s["phase"] == "result", s["error"]
    assert_clean(json.dumps(s["result"]), SECRETS)
    assert s["last"] == body  # a refreshed page gets its edits and boxes back
    assert s["result"]["saveName"] == "Redacted_Ma_Ok_2025.pdf"
    pdf = server("GET", "/api/pdf")[1]
    (tmp_path / "check.pdf").write_bytes(pdf)
    text = ocr_text(tmp_path / "check.pdf") + "".join(p.get_text() for p in pymupdf.open(stream=pdf))
    assert_clean(text, SECRETS)
    assert "85,250" not in pymupdf.open(stream=pdf)[0].get_text()
    assert server("GET", "/api/page/0")[1][:2] == b"\xff\xd8" and server("GET", "/api/page/9")[0] == 404
    (tmp_path / "check.pdf").unlink()
    assert sorted(tmp_path.rglob("*")) == before
    server("POST", "/api/clear", "")
    assert server("GET", "/api/pdf")[0] == 404 and "draft" not in server.settle()


def test_bad_input_is_explained(server):
    server("POST", "/api/open", b"not a pdf", X_Name="x.pdf")
    assert "not a readable PDF" in server.settle()["error"]
    assert server("POST", "/api/redact", "{}")[0] == 409


def test_locked_pdf_asks_then_opens(server, tmp_path):
    make(tmp_path / "r.pdf")
    pymupdf.open(tmp_path / "r.pdf").save(tmp_path / "l.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256,
                                          user_pw="opensesame", owner_pw="opensesame")
    data = (tmp_path / "l.pdf").read_bytes()
    server("POST", "/api/open", data, X_Name="l.pdf")
    assert server.settle()["locked"]
    server("POST", "/api/unlock", "", X_Password="opensesame")
    s = server.settle()
    assert s["phase"] == "list" and not s["locked"]
    assert server("POST", "/api/redact", json.dumps({"people": [], "ssn": "full"}))[0] == 400


def open_with_picker(server, monkeypatch, answer):
    monkeypatch.setattr(app, "NATIVE", True)
    monkeypatch.setattr(app.dialogs, "ask", lambda *_: answer)
    assert server("POST", "/api/pick", "")[0] == 200
    return server.settle()


def redact(server, s):
    body = {"people": s["draft"]["people"], "literals": s["draft"]["streets"], "keep": [], "ssn": "last4"}
    server("POST", "/api/redact", json.dumps(body))
    s = server.settle()
    assert s["phase"] == "result", s["error"]
    return s


def test_picked_file_is_saved_beside_the_original(server, tmp_path, monkeypatch):
    src = make(tmp_path / "2025 return.pdf")
    before = src.read_bytes()
    redact(server, open_with_picker(server, monkeypatch, src))
    server("POST", "/api/save/pdf", "")
    s = server.settle()
    out = tmp_path / "Redacted_2025 return.pdf"
    assert str(out) in s["saved"] and (os.name == "nt" or out.stat().st_mode & 0o077 == 0)
    assert "Ma***" in pymupdf.open(out)[0].get_text() and src.read_bytes() == before
    server("POST", "/api/save/report", "")
    server.settle()
    report = (tmp_path / "Redacted_2025 return_report.txt").read_text()
    assert "Page 1: Name, shown as Ma***" in report
    assert_clean(report.replace("Needs your eyes", ""), SECRETS)


def test_dropped_file_asks_which_folder(server, tmp_path, monkeypatch):
    data = make(tmp_path / "r.pdf").read_bytes()
    server("POST", "/api/open", data, X_Name="r.pdf")
    redact(server, server.settle())
    (tmp_path / "chosen").mkdir()
    monkeypatch.setattr(app, "NATIVE", True)
    monkeypatch.setattr(app.dialogs, "ask", lambda kind: {"folder": tmp_path / "chosen"}[kind])
    server("POST", "/api/save/pdf", "")
    server.settle()
    assert (tmp_path / "chosen" / "Redacted_r.pdf").exists()


def test_cancelling_the_file_window_changes_nothing(server, tmp_path, monkeypatch):
    s = open_with_picker(server, monkeypatch, make(tmp_path / "r.pdf"))
    assert s["phase"] == "list"
    s = open_with_picker(server, monkeypatch, None)
    assert s["phase"] == "list" and s["cancelled"] and not s["error"]


def test_folder_that_cannot_be_written_is_explained(server, tmp_path, monkeypatch):
    def refuse(*_):  # simulated, because administrators and Windows ignore the folder's own mode
        raise PermissionError(13, "Permission denied")
    folder = tmp_path / "locked"
    folder.mkdir()
    redact(server, open_with_picker(server, monkeypatch, make(folder / "r.pdf")))
    monkeypatch.setattr(app.redactor, "write_new", refuse)
    server("POST", "/api/save/pdf", "")
    s = server.settle()
    assert app.dialogs.BLOCKED in s["error"] and not s["saved"]


def test_closing_during_the_work_really_closes(server, tmp_path):
    data = make(tmp_path / "r.pdf").read_bytes()
    server("POST", "/api/open", data, X_Name="r.pdf")
    s = server.settle()
    body = {"people": s["draft"]["people"], "literals": [], "keep": [], "ssn": "last4"}
    server("POST", "/api/redact", json.dumps(body))
    assert server("POST", "/api/clear", "")[0] == 200
    s = server.settle()
    assert "draft" not in s and "result" not in s and s["last"] is None and not s["name"] and not s["error"]
    assert server("GET", "/api/pdf")[0] == 404


def test_stopping_keeps_the_last_result(server, tmp_path):
    data = make(tmp_path / "r.pdf").read_bytes()
    server("POST", "/api/open", data, X_Name="r.pdf")
    first = redact(server, server.settle())
    pdf = server("GET", "/api/pdf")[1]
    changed = {**first["last"], "boxes": {"0": [[.1, .1, .2, .2]]}}
    job = json.loads(server("POST", "/api/redact", json.dumps(changed))[1])["job"]
    assert server("POST", "/api/stop", "")[0] == 409 and server("POST", "/api/stop", "", X_Job="other")[0] == 409
    assert not json.loads(server("GET", "/api/state")[1])["message"].startswith("Stopping")
    assert server("POST", "/api/stop", "", X_Job=job)[0] == 200
    s = server.settle()
    assert s["cancelled"] and s["applied"] == first["last"] and s["last"] == changed
    assert server("GET", "/api/pdf")[1] == pdf
    server("POST", "/api/redact", json.dumps(changed))
    s = server.settle()
    assert s["applied"] == changed and s["result"]["marks"][0] != first["result"]["marks"][0]
    assert s["result"]["marks"][1:] == first["result"]["marks"][1:]


def test_stopping_the_first_reading_closes_the_file(server, tmp_path):
    job = json.loads(server("POST", "/api/open", make(tmp_path / "r.pdf").read_bytes(), X_Name="r.pdf")[1])["job"]
    assert json.loads(server("GET", "/api/state")[1])["job"] == job
    server("POST", "/api/stop", "", X_Job=job)
    s = server.settle()
    assert s["cancelled"] and "draft" not in s and not s["name"]


def test_name_that_is_still_visible_is_named_on_screen_only(server, tmp_path):
    server("POST", "/api/open", make(tmp_path / "r.pdf").read_bytes(), X_Name="r.pdf")
    s = server.settle()
    people = s["draft"]["people"]
    right = people[0]["name"]
    people[0]["name"] = "Maria Okonkow"
    result = redact(server, s)["result"]
    [found] = result["unlisted"]
    assert found["name"] == right and 1 in found["pages"] and found["instead"] == "Maria Okonkow"
    assert not any("not on your list" in q["text"] for q in result["questions"])
    report = server("GET", "/api/report")[1].decode()
    assert "not on your list" in report and "Marisol" not in report


def test_missing_name_without_a_page_is_still_mentioned():
    s = app.Session()
    s.result = redactor.Result(b"", [], [(None, redactor.unlisted_note(2))], [], [("Person", "A B", [1]), ("Person", "C D", [])])
    s.images, s.sizes = [], []
    assert [q["text"] for q in s.state()["result"]["questions"]] == [redactor.unlisted_note(1)]


def test_list_shows_where_each_entry_is_printed(server, tmp_path):
    path = make(tmp_path / "r.pdf")
    server("POST", "/api/open", path.read_bytes(), X_Name="r.pdf")
    s = server.settle()
    draft = s["draft"]
    assert server("GET", "/api/original/0")[1][:2] == b"\xff\xd8" and len(draft["sizes"]) == draft["pages"]
    assert draft["counts"]["ssn"] >= 2 and {f["kind"] for f in draft["found"]} >= {"ssn"}
    asked = [{"name": draft["people"][0]["name"]}, {"text": draft["streets"][0]}, {"name": "Zebulon Quist"}, {"text": ""}]
    code, body, _ = server("POST", "/api/places", json.dumps(asked))
    person, street, nobody, empty = json.loads(body)["places"]
    assert code == 200 and person and street and not nobody and not empty
    page = pymupdf.open(path)[person[0][0] - 1]
    x0, y0, x1, y1 = person[0][1:]
    here = page.get_text(clip=pymupdf.Rect(x0 * page.rect.width, y0 * page.rect.height, x1 * page.rect.width, y1 * page.rect.height))
    assert any(part in here.lower() for part in draft["people"][0]["name"].lower().split())
    assert server("POST", "/api/places", "{")[0] == 400
    server("POST", "/api/clear", "")
    assert server("GET", "/api/original/0")[0] == 404 and server("POST", "/api/places", "[]")[0] == 409


def test_original_pages_need_the_secret(server, tmp_path):
    server("POST", "/api/open", make(tmp_path / "r.pdf").read_bytes(), X_Name="r.pdf")
    server.settle()
    assert server("GET", "/api/original/0", X_Redactor_Key="wrong")[0] == 403


def test_closing_while_a_file_is_being_opened_is_not_forgotten(monkeypatch):
    s = app.Session()
    s.start(lambda: time.sleep(2))
    calls, reset = [], s.reset

    def slow_reset():
        if not calls:  # the close arrives in the middle of opening
            calls.append(1)
            threading.Thread(target=s.stop, kwargs={"close": True}).start()
            time.sleep(.1)
        reset()
    s.reset = slow_reset
    monkeypatch.setattr(s, "read", lambda password: (time.sleep(.2), s.log("reading")))
    with pytest.raises(app.Stopped):
        s.open(b"x", "r.pdf")
