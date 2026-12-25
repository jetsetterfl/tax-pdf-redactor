"""Regression tests for the security review before the first public release."""
import json
import os
import sys
import time
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import redactor  # noqa: E402
from test_app import open_with_picker, redact, server  # noqa: E402,F401
from test_draft import cell, make, page_1040  # noqa: E402

ME = redactor.Person("Marisol Okonkwo", "Taxpayer", True)
FILLER = ("Ordinary interest and dividends are reported on this statement for the calendar year shown above "
          "together with federal income withheld").split()


def filler(p, y=60):
    for i in range(0, len(FILLER), 6):
        p.insert_text((40, y + 14 * (i // 6)), " ".join(FILLER[i:i + 6]), fontsize=10)


def result(doc, tmp_path, people=(ME,), literals=(), boxes=None):
    doc.save(tmp_path / "in.pdf")
    src, pages = redactor.read_document((tmp_path / "in.pdf").read_bytes(), log=lambda *_: None)
    return redactor.redact_document(src, pages, redactor.Profile(list(people), list(literals)), set(), "last4", boxes,
                                log=lambda *_: None)


def text_of(res):
    return "".join(p.get_text() for p in pymupdf.open(stream=res.data))


def dark(res, rect, page=0):
    """Share of nearly black pixels in an area of the result."""
    pix = pymupdf.open(stream=res.data)[page].get_pixmap(dpi=72, clip=rect, colorspace=pymupdf.csGRAY)
    return sum(v < 60 for v in pix.samples) / len(pix.samples)


@pytest.mark.parametrize("how", ["bar", "white cover", "white text", "invisible"])
def test_1_text_nobody_can_see_is_not_carried_over(tmp_path, how):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Case note: divorce settlement pending Sunshine42", fontsize=10,
                  color=(1, 1, 1) if how == "white text" else (0, 0, 0), render_mode=3 if how == "invisible" else 0)
    if how in {"bar", "white cover"}:
        c = 0 if how == "bar" else 1
        p.draw_rect(pymupdf.Rect(35, 188, 300, 205), color=(c,) * 3, fill=(c,) * 3)
    text = text_of(result(doc, tmp_path))
    assert "Sunshine" not in text and "divorce" not in text and "dividends" in text


def test_2_word_touched_by_a_drawn_box_is_not_selectable(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Reference-ID:Sunshine42", fontsize=10)
    assert "Sunshine42" not in text_of(result(doc, tmp_path, boxes={0: [pymupdf.Rect(97, 193, 150, 199)]}))


def picture(text, **kw):
    q = pymupdf.open()
    p = q.new_page(width=260, height=24)
    p.insert_text((6, 16), text, fontsize=11, **kw)
    return p.get_pixmap(dpi=200)


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_3a_sideways_picture_on_a_typed_page(tmp_path, turn):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    area = pymupdf.Rect(300, 300, 324, 560) if turn != 180 else pymupdf.Rect(200, 300, 460, 324)
    p.insert_image(area, pixmap=picture("SSN 123-45-6789 Marisol Okonkwo"), rotate=turn)
    res = result(doc, tmp_path)
    assert {"ssn", "name"} <= {i.kind for i in res.items}
    assert any("picture" in t or "scan" in t for _, t in res.questions)


def test_3b_pale_text_in_a_picture(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_image(pymupdf.Rect(200, 300, 460, 324), pixmap=picture("SSN 123-45-6789 Marisol Okonkwo", color=(.75,) * 3))
    assert {"ssn", "name"} <= {i.kind for i in result(doc, tmp_path).items}


@pytest.mark.parametrize("angle", [30, 90, 270])
def test_3c_typed_text_at_an_angle(tmp_path, angle):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    at = pymupdf.Point(300, 500)
    p.insert_text(at, "SSN 123 45 6789 Marisol", fontsize=11, morph=(at, pymupdf.Matrix(angle)))
    assert {"ssn", "name"} <= {i.kind for i in result(doc, tmp_path).items}


@pytest.mark.parametrize("link", ["symlink", "hardlink"])
def test_4_saving_never_writes_through_a_link(server, tmp_path, monkeypatch, link):  # noqa: F811
    src = make(tmp_path / "ret.pdf")
    before = src.read_bytes()
    out = tmp_path / "Redacted_ret.pdf"
    try:
        os.symlink(src, out) if link == "symlink" else os.link(src, out)
    except OSError:
        pytest.skip("links need extra rights here")
    redact(server, open_with_picker(server, monkeypatch, src))
    server("POST", "/api/save/pdf", "")
    server.settle()
    assert src.read_bytes() == before
    out2 = tmp_path / "out"
    out2.mkdir()
    os.symlink(src, out2 / "Redacted_ret.pdf")
    assert redactor.main([str(src), "--no-review", "-o", str(out2)]) == 0
    assert src.read_bytes() == before


def test_5_one_result_never_replaces_another(tmp_path):
    for name in ("Marisol 1040.pdf", "Martin 1040.pdf"):
        doc = pymupdf.open()
        p = doc.new_page()
        filler(p, 200)
        cell(p, 40, 50, 180, 24, "Your first name and middle initial", name.split()[0])
        cell(p, 220, 50, 180, 24, "Last name", "Okonkwo")
        doc.save(tmp_path / name)
        assert redactor.main([str(tmp_path / name), "--no-review"]) == 0
    assert len(list(tmp_path.glob("Redacted_*.pdf"))) == 2


def test_6_every_name_line_in_a_k1_box():
    doc = pymupdf.open()
    p = doc.new_page(width=612, height=792)
    p.insert_text((40, 40), "Schedule K-1 (Form 1065) 2025", fontsize=11)
    cell(p, 40, 84, 270, 70, "B Partnership's name, address, city, state, and ZIP code", "Blue Harbor Dental",
         "Associates of Ohio LLC", "900 INDUSTRIAL PARK", "DAYTON OH 45402")
    cell(p, 40, 184, 270, 70, "F Name, address, city, state, and ZIP code for partner entered in E",
         "TAMSIN R ABERNATHY &", "OSRIC PENHALIGON", "77 LAKEVIEW TER", "SPRINGFIELD IL 62704")
    cell(p, 320, 92, 240, 26, "", "1 Ordinary business income")
    page = redactor.PageState([redactor.Word(*w[:5]) for w in p.get_text("words")], [])
    d = redactor.make_draft([[page]])
    assert d.people == [("Person", "TAMSIN R ABERNATHY"), ("Person", "OSRIC PENHALIGON"),
                        ("Business", "Blue Harbor Dental Associates of Ohio LLC")]
    prof = redactor.Profile(redactor.draft_people(d), d.streets)
    hidden = " ".join(f.text for f in redactor.detect(page.native, prof))
    for x in ("Blue Harbor Dental", "Associates of Ohio LLC", "OSRIC PENHALIGON", "TAMSIN"):
        assert x in hidden
    assert "Ordinary" not in hidden


def lay(*lines, size=10):
    """Words set out as printed: one space apart, or a column apart for each '|'."""
    out = []
    for n, line in enumerate(lines):
        x = 0
        for t in line.split():
            if t == "|":
                x += 40
                continue
            out.append(redactor.Word(x, 14 * n, x + 6 * len(t), 14 * n + size, t))
            x += 6 * len(t) + 3
    return out


def hidden(*lines, people=(ME,), literals=(), **kw):
    found = redactor.detect(lay(*lines), redactor.Profile(list(people), list(literals)), **kw)
    return " ".join(f.text for f in found)


@pytest.mark.parametrize("lines,name", [
    (["marisol okonkwo"], "Marisol Okonkwo"), (["OKONKWO2025"], "Marisol Okonkwo"),
    (["www.okonkwodental.com"], "Marisol Okonkwo"), (["JOSE NUNEZ"], "José Núñez"),
    (["Muller"], "Eva Müller"), (["WEISS"], "Eva Weiß"), (["O K O N K W O"], "Marisol Okonkwo"),
    (["paid to Okon-", "kwo today"], "Marisol Okonkwo"), (["will penhaligon"], "Will Penhaligon"),
    (["JSmith"], "John Smith"), (["王小明"], "王小明"),
])
def test_7_names_in_other_spellings(lines, name):
    got = redactor.norm(hidden(*lines, people=[redactor.Person(name, "x")]))
    printed = redactor.norm("".join(lines))
    parts = [redactor.norm(p) for p in name.split() if redactor.norm(p) in printed]
    assert parts and all(p in got for p in parts)


def test_7_ordinary_words_that_are_also_names_stay():
    people = [redactor.Person("Will Grant", "x"), redactor.Person("Mark May", "y")]
    assert hidden("you will mark the box and may claim a grant", people=people) == ""


@pytest.mark.parametrize("lines,digits", [
    (["123.45.6789"], "123456789"), (["123/45/6789"], "123456789"), (["123-45-6789-A"], "123456789"),
    (["SSN 123-45-", "6789 on file"], "123456789"), (["Checking acct 4478 2210 93"], "4478221093"),
    (["card 4111 1111 1111 1111"], "4111111111111111"), (["GB29 NWBK 6016 1331 9268 19"], "2960161331926819"),
    (["loan 12345678901234567890"], "12345678901234567890"), (["DOB 1971-03-14"], "19710314"),
    (["DOB 03.14.1971"], "03141971"), (["+44 20 7946 0958"], "442079460958"), (["555/867-5309"], "5558675309"),
    (["Passport number C0123456"], "0123456"), (["Date of birth 03 14 1971"], "03141971"),
    (["Date of birth March 14, 1971"], "141971"), (["Account number 4478 2210 93"], "4478221093"),
    (["Routing number 0210 0002 1"], "021000021"), (["Account number", "4478 2210 93"], "4478221093"),
])
def test_8_common_number_layouts(lines, digits):
    got = "".join(c for c in hidden(*lines, people=[]) if c.isdigit())
    assert digits in got


@pytest.mark.parametrize("line", [
    "15 | 1250000", "22 | 4375000", "500 | 20 | 1500", "Bank account fees | 12500", "Bank account fees 12500",
    "2025 | 2024 | 12500 | 13750", "15 1250000",
])
def test_9_separate_amounts_are_not_joined(line):
    assert hidden(line, people=[]) == ""


def test_10_short_account_number_is_hidden_everywhere(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Account number 5550199", fontsize=10)
    p.insert_text((40, 240), "Transfer from 5550199 to savings", fontsize=10)
    p.insert_text((40, 280), "Identity Protection PIN 918273", fontsize=10)
    p.insert_text((40, 320), "Entered 918273 online", fontsize=10)
    p.insert_text((40, 360), "Total 5,550,199", fontsize=10)
    text = text_of(result(doc, tmp_path))
    assert "5550199" not in text and "918273" not in text and "5,550,199" in text


@pytest.mark.parametrize("stem", ["okonkwo2025", "MOkonkwo 1040", "okonkwotax2025", "ssn 123.45.6789",
                                  "DOB 1971-03-14", "Okónkwo 2025", "OKONKWO-1040"])
def test_11_file_names(stem):
    got = redactor.norm(redactor.safe_stem(stem, redactor.Profile([ME], [])))
    assert "okonkwo" not in got and "123456789" not in got and "19710314" not in got


def test_12_a_window_showing_another_return_is_refused(server, tmp_path):  # noqa: F811
    a = make(tmp_path / "a.pdf").read_bytes()
    server("POST", "/api/open", a, X_Name="a.pdf")
    first = server.settle()
    server("POST", "/api/open", a, X_Name="b.pdf")
    second = server.settle()
    assert first["doc"] != second["doc"]
    body = json.dumps({"people": first["draft"]["people"], "literals": [], "keep": [], "ssn": "full"})
    code, said, _ = server("POST", "/api/redact", body, X_Doc=first["doc"])
    assert code == 409 and b"another" in said
    assert server("POST", "/api/redact", body, X_Doc=second["doc"])[0] == 200
    server.settle()
    assert server("POST", "/api/save/pdf", "", X_Doc=first["doc"])[0] == 409


def test_13_the_secret_is_not_put_on_a_command_line(monkeypatch, tmp_path):
    import launch
    opened = []
    monkeypatch.setattr(launch, "PAGE", tmp_path / "open.html")
    monkeypatch.setattr(launch.webbrowser, "open", lambda u: opened.append(u) or True)
    monkeypatch.setattr(launch.sys, "platform", "linux")
    assert launch.show("http://127.0.0.1:5/#topsecret")
    assert "topsecret" not in opened[0] and "topsecret" in (tmp_path / "open.html").read_text()
    if os.name != "nt":
        assert (os.name == "nt" or (tmp_path / "open.html").stat().st_mode & 0o077 == 0)


@pytest.mark.parametrize("line", ["4821 maple grove st", "N4821 Maple Rd", "RR 2 Box 1417", "PSC 1234 Box 5678"])
def test_14_more_streets(line):
    assert hidden(line, people=[]) == line


@pytest.mark.parametrize("line", ["5 Tax Court settlement", "31 Taxes Paid To Point", "2 enter the total in the row"])
def test_14_form_text_is_not_a_street(line):
    assert hidden(line, people=[]) == ""


def test_15_very_long_word_is_quick():
    start = time.monotonic()
    redactor.detect([redactor.Word(0, 0, 500, 10, "a" * 80_000)], redactor.Profile([ME], []))
    assert time.monotonic() - start < 3


def test_15_huge_page_does_not_crash(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page(width=14400, height=14400)
    p.insert_text((400, 900), "Marisol Okonkwo ordinary dividends interest statement income", fontsize=300)
    res = result(doc, tmp_path)
    assert "Okonkwo" not in text_of(res)


def test_15_library_messages_do_not_reach_the_console(tmp_path, capfd):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "x", fontsize=10)
    doc.update_stream(p.get_contents()[-1], b"q OKONKWO_SECRET Q")
    doc.save(tmp_path / "bad.pdf")
    redactor.main([str(tmp_path / "bad.pdf")])
    out = capfd.readouterr()
    assert "OKONKWO_SECRET" not in out.out + out.err


def test_reading_a_scan_sideways_does_not_hide_ordinary_text(tmp_path):
    """Upside down, ordinary words and amounts can look like numbers."""
    from test_redactor import make_pdf, ocr_text, scan
    lines = [(40, 60 + 22 * i, t) for i, t in enumerate(
        ["Statement of ordinary income and deductions", "Gross receipts or sales 912,400.", "Cost of goods sold 388,611.",
         "Salaries and wages 145,300.", "Repairs and maintenance 8,816.", "Taxes and licenses 19,668.",
         "Depreciation 61,199.", "Total deductions 598,601.", "Ordinary business income 118,869."])]
    src = scan(make_pdf(tmp_path / "a.pdf", lines), tmp_path / "s.pdf")
    src_doc, pages = redactor.read_document(src.read_bytes(), log=lambda *_: None)
    res = redactor.redact_document(src_doc, pages, redactor.Profile([ME], []), set(), "last4", log=lambda *_: None)
    assert [i.label for i in res.items] == []
    (tmp_path / "o.pdf").write_bytes(res.data)
    for amount in ("912,400", "388,611", "598,601", "118,869"):
        assert amount in ocr_text(tmp_path / "o.pdf")


@pytest.mark.parametrize("text", ["555 867 5309", "222 33 4444", "Account number 4478 2210 93"])
def test_typewriter_spacing_on_a_scan(text):
    """OCR boxes are low and tight, so an ordinary space looks wide beside them."""
    words, x = [], 0
    for t in text.split():
        words.append(redactor.Word(x, 0, x + 5.4 * len(t), 6, t, ocr=True))
        x += 5.4 * len(t) + 7.5
    assert redactor.detect(words, redactor.Profile([], []))


# ---- second look at the fixes

@pytest.mark.parametrize("scanned", [False, True])
@pytest.mark.parametrize("gap", [8, 11, 13, 15, 22])
def test_every_ssn_in_a_column_however_many_rows(tmp_path, gap, scanned):
    from test_redactor import make_pdf, ocr_text, scan
    lines = [(40, 40, "Form 1040 Dependents and ordinary income statement for the year")]
    doc = pymupdf.open(make_pdf(tmp_path / "a.pdf", lines))
    p = doc[0]
    p.insert_text((290, 170), "(2) Social security number", fontsize=7)
    numbers = ["444 51 8881", "444 52 8882", "444 53 8883", "444 54 8884", "444 56 8886"]
    for i, n in enumerate(numbers):
        x = 292
        for g in n.split():
            p.insert_text((x, 184 + 13 * i), g, fontsize=10)
            x += pymupdf.get_text_length(g, fontsize=10) + gap
    doc.save(tmp_path / "b.pdf")
    src = scan(tmp_path / "b.pdf", tmp_path / "s.pdf") if scanned else tmp_path / "b.pdf"
    d, pages = redactor.read_document(src.read_bytes(), log=lambda *_: None)
    res = redactor.redact_document(d, pages, redactor.Profile([ME], []), set(), "full", log=lambda *_: None)
    (tmp_path / "o.pdf").write_bytes(res.data)
    left = redactor.norm(ocr_text(tmp_path / "o.pdf") + text_of(res))
    assert not [n for n in numbers if n[-4:] in left]


def test_whole_column_below_a_heading():
    dates = ["03/14/2011", "05/22/2013", "07/09/2016", "01/02/2018"]
    assert hidden("Date of birth", *dates, people=[]) == " ".join(dates)
    accounts = ["1234-5678", "8765-4321", "X12-345678", "5550199"]
    assert sorted(hidden("Account number", *accounts, people=[]).split()) == sorted(accounts)


@pytest.mark.parametrize("label", ["Employer's state ID number", "d Control number"])
def test_wages_beside_an_id_are_not_taken_for_one(tmp_path, label):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    cell(p, 40, 200, 150, 24, label, "1234-5678")
    cell(p, 190, 200, 120, 24, "16 State wages, tips, etc.", "85250")
    p.insert_text((40, 300), "1a Wages from Form W-2", fontsize=10)
    p.insert_text((400, 300), "85250", fontsize=10)
    text = text_of(result(doc, tmp_path))
    assert "1234-5678" not in text and text.count("85250") == 2


@pytest.mark.parametrize("line", ["Balance of account | 125000", "Account fees 12500", "Account fees | 12500",
                                  "Tax years 2021 2022 2023 2024", "1250 2000 3000 4500"])
def test_amounts_and_years_stay(line):
    assert hidden(line, people=[]) == ""


@pytest.mark.parametrize("line", ["101 Isle of Palms Dr", "22 Top of the Hill Rd", "15 By The Sea Ln"])
def test_streets_with_small_words(line):
    assert hidden(line, people=[]) == line


def test_short_names_only_count_beside_the_rest_of_the_name():
    people = [redactor.Person("An Do", "x"), redactor.Person("Thi To Le", "y")]
    assert hidden("If you do not have an account, go to the line below. Do not use it. To add one, write.", people=people) == ""
    assert hidden("paid to AN DO and Thi To Le", people=people) == "AN DO Thi To Le"
    assert hidden("An | Do | 222-33-4444", people=people).startswith("222-33-4444") is False or \
        {"An", "Do"} <= set(hidden("An | Do | 222-33-4444", people=people).split())


@pytest.mark.parametrize("name,line", [("Will Price", "will price"), ("Grace Young", "grace young")])
def test_lower_case_names_made_of_everyday_words(name, line):
    assert hidden(f"paid to {line} today", people=[redactor.Person(name, "x")]) == line


def test_ssn_with_a_suffix():
    assert "123-45-6789-01" in hidden("123-45-6789-01", people=[])


def test_refused_window_does_not_adopt_the_other_document():
    page = (Path(redactor.__file__).parent / "ui.html").read_text(encoding="utf-8")
    assert '"X-Doc": state.doc' not in page and '"X-Doc": showing' in page


# Second review, before the first upload to GitHub

def test_hidden_text_that_nearly_matches_what_is_printed_is_not_carried_over(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Client was divorces in spring", fontsize=12)
    p.insert_text((40, 200), "Client was divorced in spring", fontsize=12, render_mode=3)
    assert "divorced" not in text_of(result(doc, tmp_path))


def test_short_name_in_a_sentence(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Amount paid to An today, on an even day", fontsize=12)
    p.insert_text((40, 240), "An amount was carried forward", fontsize=12)
    res = result(doc, tmp_path, [redactor.Person("An Do", "Taxpayer", False)])
    text = text_of(res)
    assert "to An" not in text and "on an even day" in text
    assert any("everyday word" in q for _, q in res.questions)  # "An amount" is still there: a person decides


@pytest.mark.parametrize("scan", [False, True])
def test_listed_text_that_wraps_onto_the_next_line(tmp_path, scan):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Transfer sent from the account called Rainy Meadow", fontsize=12)
    p.insert_text((40, 215), "Savings in March of this year", fontsize=12)
    p.insert_text((40, 260), "Interest received by Juniper Holdings and", fontsize=12)
    p.insert_text((40, 300), "Savings bonds stay readable", fontsize=12)
    if scan:
        pix = p.get_pixmap(dpi=200)
        doc = pymupdf.open()
        p = doc.new_page()
        p.insert_image(p.rect, pixmap=pix)
    text = text_of(result(doc, tmp_path, literals=["Rainy Meadow Savings"]))
    assert "Rainy" not in text and "Meadow" not in text and "Savings in" not in text
    assert "March" in text and "Savings bonds" in text


def test_two_saves_at_once_never_replace_each_other(tmp_path, monkeypatch):
    real, raced = redactor.free_name, []

    def slow(path):
        dest = real(path)
        if not raced:  # another run takes the name just after we looked
            raced.append(dest)
            dest.write_bytes(b"theirs")
        return dest
    monkeypatch.setattr(redactor, "free_name", slow)
    mine = redactor.write_new(tmp_path / "Redacted_a.pdf", b"mine")
    assert (tmp_path / "Redacted_a.pdf").read_bytes() == b"theirs" and mine.read_bytes() == b"mine"


def test_pale_words_in_a_small_picture(tmp_path):
    stamp = pymupdf.open()
    s = stamp.new_page(width=70, height=16)
    s.insert_text((3, 12), "222-33-4444", fontsize=11, color=(0.72, 0.72, 0.72))
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    at = pymupdf.Rect(40, 200, 110, 216)
    p.insert_image(at, pixmap=s.get_pixmap(dpi=300))
    assert dark(result(doc, tmp_path), at) > 0.4


def test_program_on_the_old_port_is_not_taken_for_ours(tmp_path, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import launch
    seen = []

    class Imposter(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            seen.append(str(self.headers))
            body = json.dumps({"phase": "choose", "version": redactor.__version__, "proof": "x"}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    fake = HTTPServer(("127.0.0.1", 0), Imposter)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    monkeypatch.setattr(launch, "RECORD", tmp_path / "server")
    (tmp_path / "server").write_text(f"1\nhttp://127.0.0.1:{fake.server_port}/#our-secret\n")
    assert launch.running() is None
    fake.shutdown()
    assert seen and "our-secret" not in "".join(seen)


@pytest.mark.parametrize("printed,behind", [("divorces", "divorce"), ("508", "SOB"), ("SOB", "508")])
def test_hidden_text_that_is_part_of_or_looks_like_what_is_printed(tmp_path, printed, behind):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), printed, fontsize=12)
    p.insert_text((40, 200), behind, fontsize=12, render_mode=3)
    assert behind not in text_of(result(doc, tmp_path)).replace(printed, "")


def test_hidden_amount_under_a_visible_one_offers_neither_as_text(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Refund 41,250", fontsize=12)
    p.insert_text((40, 230), "Balance", fontsize=12)
    p.insert_text((100, 230), "12,345", fontsize=12)
    p.insert_text((100, 230), "12,845", fontsize=12, render_mode=3)
    text = text_of(result(doc, tmp_path))
    assert "41,250" in text and "12,845" not in text


@pytest.mark.parametrize("line,value", [("Acct ab12345", "ab12345"), ("State ID number wx-9911", "wx-9911")])
def test_lower_case_account_and_id(line, value):
    assert value in hidden(line, people=[])


def test_small_unreadable_mark_on_an_empty_page_is_withheld(tmp_path):
    doc = pymupdf.open()
    filler(doc.new_page())
    p = doc.new_page()
    for k in range(9):  # a short scribble
        p.draw_line((300 + 6 * k, 400), (303 + 6 * k, 409 - k % 3 * 4), width=1.2)
    doc.new_page()  # really empty
    q = doc.new_page()
    q.insert_text((280, 400), "Continued", fontsize=14)
    res = result(doc, tmp_path)
    withheld = {n for n, text in res.questions if "whole page is blacked out" in text}
    assert withheld == {2}


def test_pale_words_in_a_picture_cut_into_strips(tmp_path):
    big = pymupdf.open()
    s = big.new_page(width=70, height=16)
    s.insert_text((3, 12), "222-33-4444", fontsize=11, color=(0.72, 0.72, 0.72))
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    for k in range(4):
        p.insert_image(pymupdf.Rect(40, 200 + 4 * k, 110, 204 + 4 * k),
                       pixmap=s.get_pixmap(dpi=288, clip=pymupdf.Rect(0, 4 * k, 70, 4 * k + 4)))
    assert dark(result(doc, tmp_path), pymupdf.Rect(40, 200, 110, 216)) > 0.4


def test_ssn_only_in_a_picture_counts_beside_a_typed_one(tmp_path):
    card = pymupdf.open()
    c = card.new_page(width=300, height=60)
    c.insert_text((10, 35), "SSN 123-45-6789", fontsize=16)
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "SSN 222-33-4444", fontsize=12)
    p.insert_image(pymupdf.Rect(40, 300, 340, 360), pixmap=c.get_pixmap(dpi=300))
    doc.save(tmp_path / "in.pdf")
    _, pages = redactor.read_document((tmp_path / "in.pdf").read_bytes(), log=lambda *_: None)
    assert {"222334444", "123456789"} <= set(redactor.make_draft([pages]).numbers)


def test_everyday_word_that_is_a_name_is_mentioned(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Paid to Will Grant, and later the grant was closed", fontsize=12)
    res = result(doc, tmp_path, [redactor.Person("Will Grant", "Taxpayer", False)])
    assert "Will" not in text_of(res)
    assert any("everyday word" in q for _, q in res.questions)


def test_ticked_employer_is_also_hidden_in_its_short_form():
    found = hidden("Wages from Acme Widgets and widgets sold", people=[], literals=["ACME WIDGETS INC"])
    assert found == "Acme Widgets"


def test_large_marks_misread_as_a_letter_do_not_make_a_page_readable(tmp_path):
    doc = pymupdf.open()
    filler(doc.new_page())
    p = doc.new_page()
    p.draw_line((200, 200), (200, 500), width=8)  # OCR may call this "l" or "|"
    p.draw_circle((350, 350), 80, width=6)
    withheld = {n for n, text in result(doc, tmp_path).questions if "whole page is blacked out" in text}
    assert withheld == {2}


def test_long_returns_are_read_a_few_pages_at_a_time():
    from concurrent.futures import ThreadPoolExecutor
    made, done = [], []

    def items():
        for n in range(200):
            made.append(n)
            assert len(made) - len(done) <= redactor.workers() + 3
            yield n
    with ThreadPoolExecutor(2) as pool:
        for x in redactor.in_turn(pool, lambda n: n * 2, items()):
            done.append(x)
    assert done == [2 * n for n in range(200)]


def kinds(*lines, **kw):
    return {f.text: (f.kind, f.label) for f in redactor.detect(lay(*lines), redactor.Profile([ME], []), **kw)}


def test_account_number_written_like_a_zip_code():
    assert kinds("Account number 12345-6789")["12345-6789"] == ("account", "[ACCOUNT]")
    assert kinds("Springfield, IL 62704-1234")["62704-1234"][1] == "62704"
    assert kinds("Account number 5551234567", "Springfield, IL 62704-1234")["62704-1234"][1] == "62704"


def test_routing_number_below_an_ssn_is_not_shown_as_one():
    found = kinds("Social security number", "222334444", "", "Routing number", "021000021")
    assert found["021000021"] == ("account", "[ACCOUNT]") and found["222334444"][0] == "ssn"
    found = kinds("Routing number", "021000021", "", "Social security number", "222334444")
    assert found["021000021"][0] == "account" and found["222334444"][0] == "ssn"


def test_dashed_account_number_is_found_again_elsewhere(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Account number AB-12345", fontsize=12)
    q = doc.new_page()
    filler(q)
    q.insert_text((40, 200), "Moved out of AB-12345 in March, leaving 12,345 and 123.45", fontsize=12)
    text = text_of(result(doc, tmp_path))
    assert "AB-12345" not in text and "12,345" in text and "123.45" in text


def test_account_number_written_like_an_ssn():
    assert kinds("Account number 123-45-6789")["123-45-6789"] == ("account", "[ACCOUNT]")
    assert kinds("Your SSN 123-45-6789")["123-45-6789"][1] == "XXX-XX-6789"
    assert kinds("Account number 5551234567 | SSN 123-45-6789")["123-45-6789"][0] == "ssn"


def test_closing_a_return_forgets_its_words():
    import app
    redactor.norm("Okonkwo")
    app.Session().reset()
    assert redactor.norm.cache_info().currsize == 0 and redactor.cleaned.cache_info().currsize == 0


def test_leaving_account_numbers_visible_does_not_show_other_numbers():
    keep = {"account"}
    assert kinds("SSN of account holder 222334444", keep=keep)["222334444"][0] == "ssn"
    assert kinds("Account number 123-45-6789", keep=keep)["123-45-6789"][0] == "ssn"
    found = kinds("Account address 62704-1234 and 45402-9876", keep=keep)
    assert {found["62704-1234"][0], found["45402-9876"][0]} == {"zip4"}


@pytest.mark.parametrize("label", ["B_Corporation\u2019s", "|Corporation\u2019s", "B1_Corporation\u2019s"])
def test_box_letter_or_line_stuck_to_a_label(label):
    words = lay(f"{label} name, address, city, state, and ZIP code", "Juniper & Vale Holdings, LLC", "4821 Broadway")
    for w in words:
        w.conf, w.ocr = 90, True
    people, _ = redactor.find_people(redactor.make_rows(words))
    assert ("Business", "Juniper & Vale Holdings, LLC") in people


@pytest.mark.parametrize("line", ["your pin 918273", "Personal Identification Number 918273", "PIN 918273"])
def test_pin_labels_in_any_case(line):
    assert "918273" in hidden(line, people=[])


def test_ssn_written_like_a_zip_code_shows_nothing():
    for line in ("SSN 12345-6789", "Social security number 12345-6789", "Employer identification number 12345-6789"):
        assert "12345" not in kinds(line, ssn="full")["12345-6789"][1]


@pytest.mark.parametrize("name,line", [("Dev Okonkwo", "payment to dev in May"), ("Bo Li", "sent by bo and li")])
def test_short_names_in_small_letters(name, line):
    assert set(hidden(line, people=[redactor.Person(name, "x")]).split()) == {norm for norm in line.split()
                                                                            if norm in name.lower().split()}


@pytest.mark.parametrize("value", ["|AB12345", "_AB12345", "A_BC12345"])
def test_line_stuck_to_an_account_number(value):
    words = lay(f"Account number {value}")
    for w in words:
        w.conf, w.ocr = 90, True
    found = redactor.detect(words, redactor.Profile([], []))
    assert any(f.kind == "account" and value.strip("|_") in f.text for f in found)


def test_ssn_column_wins_over_a_kept_account_label_on_the_line():
    found = kinds("Social security number", "", "", "", "222334444 | account", keep={"account"})
    assert found["222334444"][0] == "ssn"
    found = kinds("| | | Social security number", "", "", "", "account | | 222334444", keep={"account"})
    assert found["222334444"][0] == "ssn"


@pytest.mark.parametrize("labelled,elsewhere", [("|AB12345", "AB12345"), ("AB12345", "|AB12345"),
                                                ("|5551234", "5551234"), ("5551234", "|5551234"),
                                                ("AB12345|", "AB12345"), ("5551234|", "5551234"),
                                                ("|5551234|", "5551234")])
def test_line_beside_an_account_number_does_not_hide_it_from_the_other_pages(tmp_path, monkeypatch, labelled, elsewhere):
    doc = pymupdf.open()
    for t in ("Account number AB12345", "Moved from AB12345"):
        p = doc.new_page()
        filler(p)
        p.insert_text((40, 200), t.replace("AB12345", labelled.strip("|")), fontsize=12)
    real, wanted = redactor.ocr, labelled.strip("|")

    def with_line(*a):  # OCR that sees the box's edge as "|"
        words = real(*a)
        first = any(w.text == "Account" for w in words)
        for w in words:
            if norm(w.text) == norm(wanted):
                w.text = labelled if first else elsewhere
        return words
    norm = redactor.norm
    monkeypatch.setattr(redactor, "ocr", with_line)
    monkeypatch.setattr(redactor.Document, "native_words", lambda self, n: [])
    monkeypatch.setattr(redactor.Document, "other_views", lambda self, n, rects=(): [])
    res = result(doc, tmp_path)
    out = pymupdf.open(stream=res.data)
    assert [i.page for i in res.items if i.kind == "account"] == [1, 2] and wanted not in "".join(p.get_text() for p in out)


@pytest.mark.parametrize("keep", [set(), {"number"}, {"number", "zip4"}, {"zip4"}])
def test_ssn_written_like_a_zip_code_whatever_stays_visible(keep):
    assert kinds("SSN 12345-6789", ssn="full", keep=keep)["12345-6789"] == ("ssn", "[SSN]")


@pytest.mark.parametrize("line,value", [
    # the line is a 1
    *[(f"It is {v} here", v) for v in ("123-45-678|", "|23-45-6789", "12-345678|", "|2-3456789", "555-867-530|",
                                       "|23-45-6789|", "|123-45-678|", "123-45-678||",
                                       "123-45-67ll", "123-45-67||", "ll3-45-6789", "|123-45-67ll", "555-867-53ll")],
    # the line is the edge of a box
    *[(f"It is {v} here", v) for v in ("123-45-6789|", "|123-45-6789", "|123-45-6789|", "123-45-6789||", "123-45-6789l",
                                       "12-3456789|", "555-867-5309|", "|P01234567", "me@example.com|", "|Okonkwo")],
    ("PIN 918273|", "918273|"), ("Date of birth 01/02/1980|", "01/02/1980|"), ("Account number |5551234", "|5551234"),
])
def test_line_of_the_form_beside_a_number(line, value):
    words = lay(line)
    for w in words:
        w.conf, w.ocr = 90, True
    found = redactor.detect(words, redactor.Profile([ME], []))
    assert any(redactor.norm(value).strip("l") in redactor.norm(f.text) for f in found)


@pytest.mark.parametrize("dpi", [150, 200, 300])
@pytest.mark.parametrize("font,gap,width", [("helv", 0.3, 1.5), ("cour", 1, 0.5), ("helv", 2, 0.5)])
def test_scan_of_numbers_in_tight_boxes(tmp_path, dpi, font, gap, width):
    """Tesseract alone skips most of these."""
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    places = []
    for k, (label, value) in enumerate([("SSN", "123-45-6781"), ("SSN", "222-33-4444"), ("EIN", "12-3456781"),
                                        ("Phone", "555-867-5301"), ("Routing number", "021000021"),
                                        ("Account number", "4417990821"), ("Employee's name", "Marisol Okonkwo"),
                                        ("1 Wages", "85,250.00")]):
        y = 200 + 40 * k
        p.insert_text((40, y), label, fontsize=9)
        p.insert_text((150, y), value, fontsize=10, fontname=font)
        end = 150 + pymupdf.get_text_length(value, font, 10)
        p.draw_rect(pymupdf.Rect(150 - gap, y - 10, end + gap, y + 4), width=width)
        places.append((value, pymupdf.Rect(152, y - 7, end - 2, y - 1)))
    scan = pymupdf.open()
    q = scan.new_page()
    q.insert_image(q.rect, pixmap=p.get_pixmap(dpi=dpi))
    res = result(scan, tmp_path)
    shares = {value: dark(res, at) for value, at in places}
    assert all(share > 0.5 for value, share in shares.items() if value != "85,250.00"), shares
    assert shares["85,250.00"] < 0.5


def test_listed_street_whose_1_was_read_as_a_letter():
    words = lay("Lives at l2 Oakhollow today")
    for w in words:
        w.conf, w.ocr = 90, True
    found = redactor.detect(words, redactor.Profile([ME], ["12 Oakhollow"]))
    assert "l2 Oakhollow" in " ".join(f.text for f in found) or "2 Oakhollow" in " ".join(f.text for f in found)


def test_every_way_an_edge_and_a_1_can_be_confused():
    """Each number is printed with or without a box edge on each side, and its own first and
    last 1s are read as lines or letters."""
    missed = []
    for number in ("123-45-6781", "123-45-6711", "113-45-6789", "223-45-6789", "11-3456711", "12-3456781",
                   "111-867-5311", "555-867-5301", "123 45 6781"):
        head, tail = len(number) - len(number.lstrip("1")), len(number) - len(number.rstrip("1"))
        middle = number[head:len(number) - tail]
        starts = {edge + one * head for edge in ("", "|", "||", "l") for one in ("1", "|", "l", "I")}
        ends = {one * tail + edge for edge in ("", "|", "||", "l") for one in ("1", "|", "l", "I")}
        for a in starts:
            for b in ends:
                printed = a + middle + b
                words = lay(f"It is {printed} here")
                for w in words:
                    w.conf, w.ocr = 90, True
                if not any(middle in f.text
                           for f in redactor.detect(words, redactor.Profile([ME], []))):
                    missed.append(printed)
    assert not missed, (len(missed), missed[:40])


def test_four_digit_pin():
    for line in ("Card PIN 4821 today", "PIN code: 4821", "PIN:4821", "PIN #4821", "PIN | 4821", "pin is 4821"):
        assert "4821" in hidden(line, people=[]), line
    assert "2026" in hidden("Card PIN 2026", people=[])  # better one year too many than a PIN
    assert hidden("PIN 5,250 and 1234.50", people=[]) == ""


def test_number_labelled_only_account_is_found_on_other_pages(tmp_path):
    doc = pymupdf.open()
    for line in ("Account 5550199", "Moved from 5550199, leaving 12500", "Account 12500"):
        p = doc.new_page()
        filler(p)
        p.insert_text((40, 200), line, fontsize=12)
    out = pymupdf.open(stream=result(doc, tmp_path).data)
    text = [p.get_text() for p in out]
    assert "5550199" not in "".join(text) and "12500" in text[1]


def test_reminder_is_not_silenced_by_something_else_hidden_nearby(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p)
    p.insert_text((40, 200), "Account number", fontsize=10)
    p.insert_text((140, 200), "Marisol Okonkwo", fontsize=10)
    p.insert_text((40, 300), "Routing number 021000021", fontsize=10)
    questions = [q for _, q in result(doc, tmp_path).questions]
    assert any('"Account number" is printed here' in q for q in questions)
    assert not any('"Routing number" is printed here' in q for q in questions)


def test_name_missing_from_an_older_list_is_mentioned(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    filler(p, 400)
    p.insert_text((40, 100), "Taxpayer's name", fontsize=9)
    p.insert_text((40, 114), "Zelda Okonkwo", fontsize=11)
    older = [redactor.Person("Marisol Okonkwo", "Taxpayer", True)]
    questions = [q for _, q in result(doc, tmp_path, older).questions]
    assert any("1 name found in this return is not on your list" in q for q in questions)
    assert not any("Zelda" in q for q in questions)
    both = [*older, redactor.Person("Zelda Okonkwo", "Person", True)]
    assert not any("not on your list" in q for _, q in result(doc, tmp_path, both).questions)


def test_official_1040_details():
    """Seen on the real Form 1040 while making the demo."""
    words = lay("[1 Single [] Married", "4 [2 PSO 3[]", "2C]pso 3 3[]")
    for w in words:
        w.conf, w.ocr = 90, True
    assert redactor.detect(words, redactor.Profile([ME], [])) == []
    for line in ("[4]4]1[7|", "(o[2]1 [oo Jofo[2]1", "Lo ]2[1Jolalole [2+]", "[4]4]1]7 Single []"):
        boxes = lay(line)
        for w in boxes:
            w.conf, w.ocr = 40, True
        assert redactor.detect(boxes, redactor.Profile([ME], [])), line
    assert hidden("You: Were born before January 2, 1962", people=[]) == ""
    assert "03/14/1971" in hidden("She was born 03/14/1971", people=[])
    side_by_side = "(3) SSN | " + " ".join("987654322" + "987654323")
    found = [(f.kind, f.secret, f.label) for f in redactor.detect(lay(side_by_side), redactor.Profile([ME], []))]
    assert found == [("ssn", "987654322", "XXX-XX-4322"), ("ssn", "987654323", "XXX-XX-4323")]
    names = redactor.detect(lay("Bram", "Okonkwo"), redactor.Profile([redactor.Person("Bram Okonkwo", "Child", True)], []))
    assert [(f.text, f.label) for f in names] == [("Bram", "Br***"), ("Okonkwo", "Ok***")]


def test_table_with_headings_and_people():
    page = lay("Name of partner | Passive Activity Type | Section A Increases", "Passive Activity TypeNot | 1,250",
               "Marisol Okonkwo | Rental | 3,400", "Section A Increases | 900", "Dev Price | Other | 1,100")
    people = [n for _, n in redactor.find_people(redactor.make_rows(page))[0]]
    assert people == ["Marisol Okonkwo", "Dev Price"], people


def test_many_headings_do_not_end_the_search_for_names():
    page = lay("Name of partner | Type", "Passive Activity Type | 1", "Section A Increases | 2", "Suspended Losses Allowed | 3",
               "Beginning Basis | 4", "Rental Real Estate | 5", "Royalty Jones | 6", "Dev Price | 7")
    people = [n for _, n in redactor.find_people(redactor.make_rows(page))[0]]
    assert people == ["Royalty Jones", "Dev Price"], people
    page = lay("Name of partner | Type", "Real Estate Investments LLC | 1", "Rental Income Total | 2",
               "Capital Investment Partners | 3", "Property Holding Trust | 4", "Dev Price | 5")
    found = redactor.find_people(redactor.make_rows(page))[0]
    # The column can be narrower than the name, so "LLC" is not always seen.
    assert found == [("Business", "Real Estate Investments"), ("Business", "Capital Investment Partners"),
                     ("Business", "Property Holding Trust"), ("Person", "Dev Price")], found


def table_of(*names):
    page = pymupdf.open().new_page()
    for n, name in enumerate(("Name of partner", *names)):
        page.insert_text((40, 100 + 14 * n), name, fontsize=9)
    return redactor.PageState([redactor.Word(*w[:5]) for w in page.get_text("words")], [])


def test_people_who_differ_only_in_the_middle_are_both_listed():
    def names(*lines):
        return [n for _, n in redactor.make_draft([[table_of(*lines)]]).people]
    assert names("John Alan Smith", "John Brian Smith") == ["John Alan Smith", "John Brian Smith"]
    assert names("John Smith", "John Alan Smith", "John A Smith") == ["John Alan Smith"]
    assert names("John Alan B Smith", "John A Brian Smith") == ["John Alan B Smith", "John A Brian Smith"]
    assert names("John A Smith", "John B Smith") == ["John A Smith", "John B Smith"]


def unlisted(page, *people, literals=()):
    return redactor.unlisted_names([page], redactor.Profile(list(people), list(literals)))


def test_a_phrase_on_the_list_does_not_cover_its_single_words():
    page = table_of("Zelda Smith")
    mary = redactor.Person("Mary Smith", "Taxpayer")
    assert [n for _, n, _ in unlisted(page, mary, literals=["Zelda Jones"])] == ["Zelda Smith"]
    acme = redactor.Person("Zelda Quist Holdings LLC", "Business", True, True)
    assert [n for _, n, _ in unlisted(page, mary, acme)] == ["Zelda Smith"]
    assert not unlisted(page, mary, literals=["Zelda Smith"])
    assert not unlisted(page, mary, literals=["Zelda"])
    assert not unlisted(page, redactor.Person("Zelda Smith", "Person"))


def test_page_of_a_missing_name_is_known_when_ocr_misspells_it():
    page = table_of("Zelda Quackenbush")
    page.visible = [redactor.Word(w.x0, w.y0, w.x1, w.y1, {"Zelda": "Ze1cla", "Quackenbush": "Quaclcenhush"}.get(w.text, w.text), True)
                    for w in page.native]
    assert unlisted(page, redactor.Person("Mary Smith", "Taxpayer"))[0][2] == [1]
    page.findings = [redactor.Finding("custom", "[REMOVED]", [pymupdf.Rect(0, 104, 600, 130)], by_hand=True)]
    page.visible = [w for w in page.visible if w.y1 < 104]
    assert unlisted(page, redactor.Person("Mary Smith", "Taxpayer"))[0][2] == []


def test_a_heading_that_may_be_a_name_is_mentioned():
    asked = lambda page, *people: [n for n, q in redactor.open_questions([page], redactor.Profile(list(people), []), set())
                                   if "reads like a heading" in q]
    mary = redactor.Person("Mary Smith", "Partner")
    assert asked(table_of("Mary Smith", "Royalty Holding"), mary) == [1]
    assert not asked(table_of("Mary Smith", "Royalty Holding"), mary, redactor.Person("Royalty Holding", "Partner 2"))
    assert asked(table_of("Royalty Holding", "Mary Smith"), mary) == [1]
    assert not asked(table_of("Passive Activity Type"), mary)
    alone = table_of("Royalty Holding")
    alone.native.append(redactor.Word(300, alone.native[-1].y0, 340, alone.native[-1].y1, "50.0000"))
    assert asked(alone, mary) == [1]


def test_a_name_of_one_chinese_character_is_hidden():
    li = redactor.Person("Li \u738b", "Taxpayer")
    assert not redactor.left_out("Li \u738b", redactor.Profile([li], []))
    found = redactor.detect([redactor.Word(0, 0, 12, 10, "\u738b")], redactor.Profile([li], []))
    assert [f.kind for f in found] == ["name"]
    shown = redactor.Profile([redactor.Person("Li \u738b", "Taxpayer", True), redactor.Person("\u738b\u4f1f", "Spouse", True)], [])
    for name in ("\u738b", "\u738b\u4f1f"):
        labels = [f.label for f in redactor.detect([redactor.Word(0, 0, 12, 10, name)], shown)]
        assert labels and not any("\u738b" in x for x in labels), labels
        assert "\u738b" not in redactor.redacted_name(name + "_2025", shown)
    assert redactor.left_out("Li \u738b", redactor.Profile([redactor.Person("Li Ng", "Taxpayer")], [])) == {"\u738b"}


def test_an_everyday_surname_beside_a_year_leaves_the_file_name():
    profile = redactor.Profile([redactor.Person("Will Grant", "Taxpayer")], [])
    assert "grant" not in redactor.redacted_name("grant2025", profile).lower()
    assert "2025" in redactor.redacted_name("return 2025", profile)


def test_a_surname_like_a_legal_form_is_not_dropped():
    page = table_of("Alice Co")
    assert [n for _, n, _ in unlisted(page, redactor.Person("Alice Jones", "Taxpayer"))] == ["Alice Co"]


def test_stopping_between_pages_that_need_turning(tmp_path):
    class Enough(Exception):
        pass
    doc = pymupdf.open()
    doc.new_page()
    src, calls = redactor.Document(doc.tobytes()), []

    def going():
        calls.append(1)
        if len(calls) == 3:
            raise Enough
    with pytest.raises(Enough):
        src.read_page(0, [], going)


def signing_places(text, x=40.0):
    """Which of these printed lines gets a signature area. "  " starts the next box."""
    out = []
    for line in text if isinstance(text, list) else [text]:
        words, at = [], x
        for cell in line.split("  "):
            for w in cell.split():
                words.append(redactor.Word(at, 100, at + 5 * len(w), 110, w))
                at += 5 * len(w) + 3
            at += 40
        if any(f.kind == "signature" for f in redactor.detect(words, redactor.Profile([], []))):
            out.append(line)
    return out


def test_a_mention_of_a_signature_is_not_blacked_out():
    assert not signing_places([
        "At any time during 2025, did you have a financial interest in or signature authority over a financial account",
        "Accounts (FBAR), to report that financial interest or signature authority? See FinCEN Form 114",
        "signature authority over a financial account located in a foreign country",
        "have an interest in or a signature or other authority over a bank account",
        "have an interest in or a Signature or authority over a bank account",  # as OCR reads it
        "have an interest in or a Signature or  authority over a bank account",
        "IRS e-file Signature Authorization",
        "identification number (PIN) as my signature for the electronic funds withdrawal",
        "to enter or generate my PIN as my",
        "signature on the income tax return (original or amended) I am now authorizing",
        "Taxpayers must sign Form 8879 by handwritten signature, or electronic signature if supported",
        "mechanical device (such as a signature pen), or computer software"])


def test_every_place_to_sign_is_still_blacked_out():
    places = ["Your signature", "Your signature  Date  Your occupation", "Spouse\u2019s signature. If a joint return, both must sign.",
              "Preparer's signature  Date", "ERO's signature", "Signature of officer  Date  Title", "Signature",
              "Signature of partner or limited liability company member", "SIGNATURE", "Signature:", "signature:", "signature",
              "Taxpayer signature", "Taxpayer or spouse signature (both must sign if this is a joint return)",
              "authorized signature", "taxpayer signature  date", "signature of taxpayer", "Electronic signature",
              "Name  Signature  Date", "Sign Here  Signature of fiduciary or officer representing fiduciary",
              "Enter the date beside your signature", "Signature (authorized officer)  Date",
              "Signature  Authorization number  Date", "signature of taxpayer or authorized representative",
              "signature if joint return both must sign",
              "a Signature of officer", "a Signature  Date", "a signature of officer", "X  signature"]
    assert signing_places(places) == places


def test_black_areas_are_painted_exactly():
    page = pymupdf.open().new_page(width=200, height=120)
    page.insert_text((10, 60), "Marisol Okonkwo", fontsize=18)
    for turn in (0, 90, 180, 270):  # a turned picture does not start at 0, 0
        ours, theirs = (page.get_pixmap(matrix=pymupdf.Matrix(1.37, 1.37) * pymupdf.Matrix(turn), colorspace=pymupdf.csGRAY)
                        for _ in range(2))
        x, y = ours.x, ours.y
        for box in ((x, y, x + 1, y + 1), (x + 13, y + 20, x + 77, y + 55), (x + 30, y + 40, x + ours.width, y + ours.height)):
            redactor.paint_black(ours, pymupdf.IRect(box))
            theirs.set_rect(pymupdf.IRect(box), (0,))
        assert ours.samples == theirs.samples and 0 < ours.samples.count(0) < len(ours.samples)


def test_only_changed_pages_are_read_again(tmp_path, monkeypatch):
    doc = pymupdf.open()
    for n in range(4):
        filler(doc.new_page())
    doc[1].insert_text((40, 500), "Marisol Okonkwo 222-33-4444", fontsize=12)
    src, pages = redactor.read_document(doc.tobytes(), log=lambda *_: None)
    profile = redactor.Profile([redactor.Person("Marisol Okonkwo", "Taxpayer")], [])
    read, real = [], redactor._ocr
    monkeypatch.setattr(redactor, "_ocr", lambda png, dpi: read.append(1) or real(png, dpi))

    def redact(boxes=None):
        read.clear()
        res = redactor.redact_document(src, pages, profile, set(), "last4", boxes, log=lambda *_: None)
        out = pymupdf.open(stream=res.data)
        return [p.get_text() for p in out], [p.get_pixmap(dpi=72).samples for p in out]
    first = redact()
    assert 0 < len(read) <= 4  # only page 2 changed
    assert redact() == first and not read
    boxed = redact({3: [pymupdf.Rect(30, 90, 400, 130)]})
    assert 0 < len(read) <= 4 and boxed[1][:3] == first[1][:3] and boxed[1][3] != first[1][3]
    fresh = redactor.read_document(doc.tobytes(), log=lambda *_: None)
    res = redactor.redact_document(*fresh, profile, set(), "last4", {3: [pymupdf.Rect(30, 90, 400, 130)]}, log=lambda *_: None)
    assert [p.get_text() for p in pymupdf.open(stream=res.data)] == boxed[0]
