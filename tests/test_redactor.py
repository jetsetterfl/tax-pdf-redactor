"""End-to-end tests. Every person, number and address here is invented."""
import re
import subprocess
import os
import sys
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import redactor  # noqa: E402

PROFILE = """
redact = ["Zebulon Holdings", "77-ABC-4410"]
[[people]]
name = "Jordan Q Fakename"
label = "Taxpayer"
show_letters = false
[[people]]
name = "Wilhelmina Fakename"
label = "Child A"
show_letters = false
"""

# (x, y, text)
LINES = [
    (40, 50, "Form 1040 U.S. Individual Income Tax Return 2025"),
    (40, 80, "Jordan Q Fakename"), (400, 80, "123 45 6789"),
    (40, 110, "Home address (number and street)"),
    (40, 122, "4821 Broadway"), (400, 122, "Apt 9"),
    (40, 140, "Springfield, IL 62704-1234"),
    (40, 170, "Dependents: Wilhelmina"), (220, 170, "Fakename"), (400, 170, "987-65-4321"),
    (40, 200, "1a Wages from Form W-2"), (480, 200, "85,250."),
    (40, 220, "2b Taxable interest"), (480, 220, "1,234."),
    (40, 240, "Acme Bank account 000123456789"), (480, 240, "1,234."),
    (40, 260, "Employer EIN 47-1122338 Acme Widgets Inc"),
    (40, 280, "Employer address 900 Industrial Park Blvd, Dayton, OH 45402"),
    (40, 300, "Zebulon Holdings ref 77-ABC-4410"),
    (40, 330, "35b Routing number"), (200, 330, "0 2 1 0 0 0 0 2 1"),
    (40, 350, "35d Account number"), (200, 350, "5 5 5 0 1 9 9 8 8 7"),
    (40, 390, "Phone no. (555) 867-5309"), (300, 390, "Email jordan@example.com"),
    (40, 410, "Identity Protection PIN"), (200, 410, "654321"),
    (40, 430, "Date of birth 03/14/1971"), (300, 430, "PTIN P01234567"),
    (40, 470, "Your signature"), (300, 470, "Date"), (400, 470, "Your occupation"),
    (400, 484, "Engineer"),
    (40, 540, "Total tax"), (480, 540, "9,876."),
]
SECRETS = [
    "123456789", "987654321", "4821", "broadway", "627041234", "wilhelmina", "fakename",
    "jordan", "000123456789", "900industrial", "zebulon", "77abc4410", "021000021",
    "5550199887", "8675309", "example", "654321", "03141971", "p01234567", "471122338",
]
KEPT = ["85,250", "1,234", "9,876", "Springfield", "Wages", "Dayton", "Acme"]


def make_pdf(path, lines=LINES):
    doc = pymupdf.open()
    page = doc.new_page()
    for x, y, t in lines:
        page.insert_text((x, y), t, fontsize=10)
    page.draw_bezier((60, 482), (90, 455), (120, 510), (200, 480), width=1.5)  # signature
    doc.set_metadata({"author": "Jordan Fakename", "title": "SSN 123-45-6789"})
    doc.embfile_add("w2.txt", b"123-45-6789")
    doc.save(path)
    return path


def scan(src, dst, rotate=0):
    """An image-only copy, as a scanner would make it."""
    a, b = pymupdf.open(src), pymupdf.open()
    for p in a:
        p.set_rotation(rotate)
        pix = p.get_pixmap(dpi=200)
        n = b.new_page(width=p.rect.width, height=p.rect.height)
        n.insert_image(n.rect, pixmap=pix)
    b.save(dst)
    return dst


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def run(src, tmp_path, *extra, profile=PROFILE):
    prof = tmp_path / "profile.toml"
    prof.write_text(profile)
    out = tmp_path / "out"
    code = redactor.main([str(src), "-o", str(out), "--profile", str(prof), *extra])
    files = sorted(out.glob("*.pdf")) if out.exists() else []
    return code, files


def ocr_text(path):
    text = ""
    for p in pymupdf.open(path):
        png = p.get_pixmap(dpi=300).tobytes("png")
        text += subprocess.run([redactor.TESSERACT or "tesseract", "stdin", "stdout", "--psm", "11"], input=png,
                               capture_output=True, check=True).stdout.decode()
    return text


def assert_clean(text, secrets=SECRETS):
    leaked = [s for s in secrets if s in norm(text)]
    assert not leaked, leaked


def test_digital_pdf(tmp_path):
    code, [out] = run(make_pdf(tmp_path / "return.pdf"), tmp_path)
    assert code == 0
    doc = pymupdf.open(out)
    text = "".join(p.get_text() for p in doc)
    assert_clean(text)
    assert_clean(ocr_text(out))
    for k in KEPT:
        assert k in text, k
    assert "XXX-XX-6789" in text and "XXX-XX-4321" in text
    assert "Child A" in text and "62704" in text
    assert "Engineer" in text


def test_nothing_carried_over_from_original_file(tmp_path):
    _, [out] = run(make_pdf(tmp_path / "return.pdf"), tmp_path)
    doc = pymupdf.open(out)
    assert doc.embfile_count() == 0
    assert not any(doc.metadata.get(k) for k in ("author", "title", "subject", "keywords"))
    blob = b"".join(doc.xref_stream(x) or b"" for x in range(1, doc.xref_length())
                    if doc.xref_is_stream(x))
    assert b"123-45-6789" not in blob and b"Fakename" not in blob
    assert (os.name == "nt" or out.stat().st_mode & 0o077 == 0)


def test_signature_is_blacked_out(tmp_path):
    _, [out] = run(make_pdf(tmp_path / "return.pdf"), tmp_path)
    pix = pymupdf.open(out)[0].get_pixmap(dpi=72, colorspace=pymupdf.csGRAY)
    assert all(pix.pixel(x, 482)[0] < 90 for x in (62, 90, 180, 198))


@pytest.mark.parametrize("rotate", [0, 90, 180])
def test_scanned_pdf(tmp_path, rotate):
    src = scan(make_pdf(tmp_path / "a.pdf"), tmp_path / "scan.pdf", rotate)
    code, [out] = run(src, tmp_path)
    assert code == 0
    assert_clean(ocr_text(out))
    assert_clean("".join(p.get_text() for p in pymupdf.open(out)))
    assert "85,250" in ocr_text(out)


def test_fillable_form_values_and_notes(tmp_path):
    doc = pymupdf.open(make_pdf(tmp_path / "a.pdf"))
    page = doc[0]
    w = pymupdf.Widget()
    w.field_name, w.field_type = "f1", pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect, w.field_value = pymupdf.Rect(40, 600, 200, 620), "222-33-4444"
    page.add_widget(w)
    page.insert_text((40, 592), "Social security number", fontsize=8)
    page.add_freetext_annot(pymupdf.Rect(40, 640, 250, 660), "call 555-222-3333")
    src = tmp_path / "form.pdf"
    doc.save(src)
    _, [out] = run(src, tmp_path)
    both = ocr_text(out) + pymupdf.open(out)[0].get_text()
    assert_clean(both, SECRETS + ["222334444", "5552223333"])
    assert "XXX-XX-4444" in both


def test_ssn_label_mode_and_keep(tmp_path):
    _, [out] = run(make_pdf(tmp_path / "a.pdf"), tmp_path, "--ssn", "full", "--keep", "ein")
    text = pymupdf.open(out)[0].get_text()
    assert "6789" not in text and "47-1122338" in text


def test_missing_profile_is_refused(tmp_path):
    src = make_pdf(tmp_path / "a.pdf")
    code = redactor.main([str(src), "-o", str(tmp_path / "o"), "--profile", str(tmp_path / "no.toml")])
    assert code != 0 and not (tmp_path / "o").exists()


def test_unreadable_page_is_withheld(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    for i in range(60):  # scribble: ink, but no readable words
        page.draw_line((50, 50 + i * 10), (500, 60 + (i * 37) % 600), width=2)
    src = tmp_path / "scribble.pdf"
    doc.save(src)
    code, [out] = run(src, tmp_path)
    pix = pymupdf.open(out)[0].get_pixmap(dpi=36, colorspace=pymupdf.csGRAY)
    assert code == 0 and pix.pixel(20, 20)[0] < 30 and pix.pixel(250, 380)[0] < 30


def test_name_in_file_name_is_removed(tmp_path):
    _, [out] = run(make_pdf(tmp_path / "Jordan_Fakename_2025_123-45-6789.pdf"), tmp_path)
    assert_clean(out.name)
    assert "2025" in out.name


def test_original_is_untouched(tmp_path):
    src = make_pdf(tmp_path / "a.pdf")
    before = src.read_bytes()
    run(src, tmp_path)
    assert src.read_bytes() == before


def found(text, **kw):
    words, x = [], 0
    for t in text.split():
        words.append(redactor.Word(x, 0, x + 6 * len(t), 10, t))
        x += 6 * len(t) + 4
    return {f.kind for f in redactor.detect(words, redactor.Profile([], []), **kw)}


@pytest.mark.parametrize("text", [
    "Total 1,234,567. and 85,250 less 12,000.00", "OMB No. 1545-0074", "Form 8949 (2025)",
    "Dec 31, 2025", "Attachment Sequence No. 12A", "SSN XXX-XX-1234", "2025 2024 2023",
])
def test_ordinary_tax_text_is_left_alone(text):
    assert found(text) == set()


@pytest.mark.parametrize("text,kind", [
    ("123-45-6789", "ssn"), ("SSN:123-45-6789", "ssn"), ("1 2 3 4 5 6 7 8 9", "number"),
    ("social security number 123456789", "ssn"), ("912\u201370\u20131234", "ssn"),
    ("12-3456789", "ein"), ("a.b@c.co", "email"), ("555.123.4567", "phone"),
    ("PO Box 1187", "address"), ("12 N 5th Ave", "address"), ("1200 OAK HILL DR", "address"),
    ("Account no. 4417-1234", "account"), ("Acct # Z12-345678", "account"),
])
def test_detects(text, kind):
    assert kind in found(text)


def test_boxed_digits_on_a_poor_scan(tmp_path):
    """OCR reads boxed digits as noise like "[4]4]1[7]", so check pixels, not OCR."""
    doc = pymupdf.open()
    page = doc.new_page()
    for x, y, t in LINES[:1] + LINES[20:]:
        page.insert_text((x, y), t, fontsize=10)
    for y, label, digits in ((600, "35b Routing number", "021000021"),
                             (625, "35d Account number", "4417990826")):
        page.insert_text((40, y), label, fontsize=8)
        for i, c in enumerate(digits):
            page.draw_rect(pymupdf.Rect(140 + i * 14, y - 11, 154 + i * 14, y + 4), width=.4)
            page.insert_text((144 + i * 14, y), c, fontsize=9)
    low = page.get_pixmap(matrix=pymupdf.Matrix(1.8, 1.8).prerotate(0.6), colorspace=pymupdf.csGRAY)
    b = pymupdf.open()
    n = b.new_page()
    n.insert_image(n.rect, stream=low.tobytes("jpeg", jpg_quality=45))
    b.save(tmp_path / "poor.pdf")
    code, [out] = run(tmp_path / "poor.pdf", tmp_path)
    assert code == 0
    pix = pymupdf.open(out)[0].get_pixmap(dpi=72, colorspace=pymupdf.csGRAY)
    # Every digit box must have turned mostly black. The scan is tilted, scaled and centred.
    k = min(n.rect.width / low.width, n.rect.height / low.height)
    ox, oy = (n.rect.width - k * low.width) / 2, (n.rect.height - k * low.height) / 2
    m = pymupdf.Matrix(1.8, 1.8).prerotate(0.6)
    full = page.rect * m
    for y, count in ((596, 9), (621, 10)):
        for i in range(count):
            q = pymupdf.Point(147 + i * 14, y) * m
            cx, cy = ox + (q.x - full.x0) * k, oy + (q.y - full.y0) * k
            area = [pix.pixel(int(cx + dx), int(cy + dy))[0] for dx in range(-3, 4) for dy in range(-3, 4)]
            dark = sum(v < 60 for v in area) / len(area)
            assert dark > 0.3, (y, i, dark)  # white label text lightens some boxes


def test_hard_layouts():
    P = [redactor.Word(40, 0, 100, 8, "Phone"), redactor.Word(40, 10, 60, 18, "555"),
         redactor.Word(64, 10, 84, 18, "867"), redactor.Word(88, 10, 115, 18, "5309")]
    assert {f.kind for f in redactor.detect(P, redactor.Profile([], []))} == {"phone"}
    W2 = [redactor.Word(40, 0, 80, 6, "Employer's"), redactor.Word(83, 0, 110, 6, "address"),
          redactor.Word(113, 0, 130, 6, "and"), redactor.Word(133, 0, 150, 6, "ZIP"),
          redactor.Word(44, 10, 80, 18, "ACME"),
          redactor.Word(44, 21, 60, 29, "900"), redactor.Word(64, 21, 120, 29, "INDUSTRIAL"),
          redactor.Word(124, 21, 150, 29, "PARK")]
    [f] = redactor.detect(W2, redactor.Profile([], []))
    assert f.kind == "address" and f.rects[0].x0 == 44 and f.rects[0].x1 == 150


def test_routing_number_and_ein_never_get_an_ssn_label(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    for i, t in enumerate(["Your social security number 222-33-4444", "Employer EIN 47-1122338",
                           "Firm's EIN 471122338", "Routing number 021000021",
                           "Some ordinary words here that make this page readable"]):
        page.insert_text((40, 60 + 30 * i), t, fontsize=10)
    doc.save(tmp_path / "a.pdf")
    _, [out] = run(tmp_path / "a.pdf", tmp_path)
    text = pymupdf.open(out)[0].get_text()
    assert re.findall(r"XXX-XX-\d{4}", text) == ["XXX-XX-4444"]


def test_undashed_ssn_under_its_label_is_labelled_everywhere(tmp_path):
    doc = pymupdf.open()
    for lines in (["Your social security number", "222334444", "Some ordinary words fill this page"],
                  ["Some ordinary words fill this page too", "", "222-33-4444"]):
        page = doc.new_page()
        for i, t in enumerate(lines):
            page.insert_text((40, 60 + 14 * i), t, fontsize=10)
    doc.save(tmp_path / "a.pdf")
    _, [out] = run(tmp_path / "a.pdf", tmp_path)
    for page in pymupdf.open(out):
        assert "XXX-XX-4444" in page.get_text() and "[NUMBER]" not in page.get_text()


def test_listed_street_is_shown_as_street_and_hidden_even_if_streets_are_kept():
    words = [redactor.Word(0, 0, 20, 10, "4821"), redactor.Word(24, 0, 70, 10, "Broadway")]
    prof = redactor.Profile([], ["4821 Broadway"])
    assert [f.label for f in redactor.detect(words, prof)] == ["[STREET]"]
    assert [f.label for f in redactor.detect(words, prof, keep={"address"})] == ["[REMOVED]"]
