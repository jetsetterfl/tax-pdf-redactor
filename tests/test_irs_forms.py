"""Official IRS forms filled with invented data, typed and scanned.

The blank forms are not in the project. Fetch them with: python tools/get_irs_forms.py
Every filled box is checked in the picture itself: private ones must be black, amounts must not.
"""
import os
import sys
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import redactor  # noqa: E402

FORMS = Path(os.environ.get("TAX_PDF_REDACTOR_IRS_FORMS") or Path(__file__).resolve().parent / "irs_forms")
FILES = ["f1040", "f1040sb", "f1040sc", "f1040se", "f8879", "f1065", "f1065sk1", "f1120s", "f1120ssk", "f1120", "f1041",
         "f1041sk1", "fw2"]
pytestmark = pytest.mark.skipif(not all((FORMS / f"{f}.pdf").exists() for f in FILES), reason="run tools/get_irs_forms.py first")

FIRM = "Juniper & Vale Holdings, LLC"
FIRM_BOX = f"{FIRM}\n4821 Broadway Suite 300\nSpringfield, IL 62704"
PARTNER_BOX = "Tamsin R Abernathy\n77 Lakeview Ter\nDayton, OH 45402"
PREPARER = {"name": "Quentin Ledgerman", "ptin": "P01234567", "ein": "47-9988776", "phone": "555-222-3333",
            "address": "12 Vault St, Akron, OH 44301"}
# {form: {page: {text box number: private value}}}. Boxes listed under "open" are filled but not private.
PRIVATE = {
    "f1040": {0: {13: "Marisol T", 14: "Okonkwo", 15: "222334444", 16: "Dev", 17: "Okonkwo", 18: "222335555",
                  19: "4821 Broadway", 20: "9B", 30: "Ottoline", 31: "Bram", 32: "Linnea", 33: "Caspian",
                  34: "Okonkwo", 35: "Reyes", 36: "Okonkwo", 37: "Reyes",
                  38: "222336666", 39: "222337777", 40: "222338888", 41: "222339999"},
              1: {24: "222330000", 36: "021000021", 37: "44179908265", 42: "555-867-5309", 43: "48213",
                  45: "918273", 47: "564738", 48: "555-444-1212", 49: "marisol@example.com",
                  50: PREPARER["name"], 51: PREPARER["ptin"], 53: PREPARER["phone"], 54: PREPARER["address"],
                  55: PREPARER["ein"]}},
    "f1065sk1": {0: {5: "47-1122338", 6: FIRM_BOX, 8: "222-33-4444", 9: PARTNER_BOX, 10: "47-5566778",
                     11: "Abernathy Family Trust"}},
    "f1120ssk": {0: {5: "47-1122338", 6: FIRM_BOX, 10: "222334444", 11: PARTNER_BOX, 12: "222-33-5555",
                     13: "Osric Penhaligon"}},
    "f1041sk1": {0: {6: "47-1122338", 7: "Larkspur Family Trust", 8: "Osric Penhaligon\n4821 Broadway\nSpringfield, IL 62704",
                     10: "222-33-4444", 11: PARTNER_BOX}},
    "f1065": {0: {3: FIRM, 4: "4821 Broadway", 13: "47-1122338", 54: "021000021", 55: "4417990826",
                  56: PREPARER["name"], 57: PREPARER["ptin"], 59: PREPARER["address"], 60: PREPARER["ein"],
                  61: PREPARER["phone"]}},
    "f1120s": {0: {3: "Thistledown Bakery Inc", 4: "4821 Broadway", 12: "47-1122338", 53: "021000021", 54: "4417990826",
                   56: PREPARER["name"], 57: PREPARER["ptin"], 59: PREPARER["ein"], 60: PREPARER["address"],
                   61: PREPARER["phone"]}},
    "f1120": {0: {3: "Thistledown Bakery Inc", 4: "4821 Broadway", 10: "47-1122338", 55: "021000021", 56: "4417990826",
                  58: PREPARER["name"], 59: PREPARER["ptin"], 61: PREPARER["ein"], 62: PREPARER["address"],
                  63: PREPARER["phone"]}},
    "f1041": {0: {3: "Larkspur Family Trust", 4: "Osric Penhaligon, Trustee", 5: "4821 Broadway", 12: "47-1122338",
                  51: "021000021", 52: "4417990826", 54: PREPARER["name"], 55: PREPARER["ptin"],
                  57: PREPARER["address"], 58: PREPARER["ein"], 59: PREPARER["phone"]}},
    "fw2": {2: {0: "222-33-4444", 1: "47-1122338", 2: "Acme Widgets Inc\n900 Industrial Park\nDayton, OH 45402",
                3: "0099 AB12345", 4: "Marisol T", 5: "Okonkwo", 7: "4821 Broadway\nSpringfield, IL 62704",
                32: "12345678-000"}},
    "f1040sb": {0: {0: "Marisol T & Dev Okonkwo", 1: "222-33-4444"}},
    "f1040sc": {0: {0: "Marisol T Okonkwo", 1: "222-33-4444", 4: "Thistledown Bakery", 5: "471122338",
                    6: "4821 Broadway"}},
    "f1040se": {0: {0: "Marisol T & Dev Okonkwo", 1: "222-33-4444", 2: "4821 Broadway", 7: "77 Lakeview Ter",
                    12: "15 Old Quarry"},
                1: {0: "Marisol T & Dev Okonkwo", 1: "222-33-4444", 5: FIRM, 7: "471122338",
                    8: "Blue Harbor Dental LLC", 10: "479988776"}},
    "f8879": {0: {0: "12345678901234567890", 1: "Marisol T Okonkwo", 2: "222-33-4444", 3: "Dev Okonkwo",
                  4: "222-33-5555", 12: "48213", 14: "59324"}},
}
OPEN = {
    "f1040": {0: {21: "Springfield", 22: "IL", 23: "62704", 42: "Daughter", 43: "Son", 44: "Daughter", 45: "Son"},
              1: {44: "Engineer", 46: "Teacher"}},
    "f1065": {0: {6: "Springfield", 7: "IL", 9: "62704", 10: "Real estate", 11: "Rentals", 12: "531120", 14: "03/01/2011"}},
    "f1120s": {0: {6: "Springfield", 7: "IL", 9: "62704", 10: "01/01/2015", 11: "311800", 13: "03/01/2011", 55: "President"}},
    "f1120": {0: {6: "Springfield", 7: "IL", 9: "62704", 11: "03/01/2011", 57: "President"}},
    "f1040sb": {0: {2: "First Fictional Bank", 4: "Acme Savings"}},
    "f1040sc": {0: {2: "Bakery"}},
    "f1040se": {0: {4: "Springfield", 6: "62704", 9: "Dayton", 14: "Akron"}},
    "f1041": {0: {7: "Springfield", 8: "IL", 10: "62704", 13: "03/01/2011"}},
}
# Lines inside an address box that stay visible, or are not checked word by word.
STAYS = ("Springfield", "Dayton", "Akron", "Acme")
SKIP = {"f1040sb": {0: {*range(6, 40, 2), *range(41, 66)}}, "f1040sc": {0: {7}},
        "f1040se": {0: {3, 8, 13}, 1: {11, 14, *range(17, 79)}}, "f8879": {0: {11, 13}},
        "f1040": {0: range(0, 13), 1: {41, 52}}, "f1065": {0: {0, 1, 2, 58, 16, 17}}, "f1120s": {0: {0, 1, 2, 58, 15}},
        "f1120": {0: {0, 1, 2, 60}}, "f1041": {0: {0, 1, 2, 11, 14, 53, 56}}, "fw2": {2: {6, 16, *range(19, 32), 33, 34, *range(45, 93)}},
        "f1065sk1": {0: {*range(5), 7, 12}}, "f1120ssk": {0: {*range(5), 7, 14}}, "f1041sk1": {0: {*range(6), 9}}}


def fill(form, commas=True):
    """The filled form, and the words of every private and every open value with their places."""
    blank = pymupdf.open(FORMS / f"{form}.pdf")
    doc = pymupdf.open()
    private, visible = [], []
    for n, values in PRIVATE[form].items():
        page = blank[n]
        texts = [w for w in page.widgets() if w.field_type_string == "Text"]
        done = {}
        for i, w in enumerate(texts):
            if i in values:
                v, secret = values[i], True
            elif i in OPEN.get(form, {}).get(n, {}):
                v, secret = OPEN[form][n][i], False
            elif i in SKIP.get(form, {}).get(n, ()) or w.rect.width < 45 or w.text_maxlen:
                continue
            else:  # an amount, different in every box
                amount = 10_000 + 1_373 * i
                v, secret = f"{amount:,}" if commas else str(amount), False
            if w.text_maxlen:
                v = v.replace("-", "") if len(v) > w.text_maxlen else v
                assert len(v) <= w.text_maxlen, (form, i, v)
            w.field_value = v
            if "\n" in v:
                w.field_flags |= pymupdf.PDF_TX_FIELD_IS_MULTILINE
                w.text_fontsize = 9
            w.update()
            done[i] = (pymupdf.Rect(w.rect), v, secret)
        single = pymupdf.open()
        single.insert_pdf(blank, from_page=n, to_page=n)
        single.bake()
        words = single[0].get_text("words")
        for box, v, secret in done.values():
            inside = [w for w in words if box.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))]
            assert inside, (form, v)
            for w in inside:
                line = next((x for x in v.split("\n") if w[4] in x), v)
                keep = not secret or line.startswith(STAYS) or w[4] in ("Akron,", "OH", "44301", "Trustee") or len(redactor.norm(w[4])) < 2
                (visible if keep else private).append((len(doc), pymupdf.Rect(w[:4]), w[4], v))
                if keep and secret:
                    visible.pop()  # city lines and initials: either way is fine
        doc.insert_pdf(single)
    return doc, private, visible


def scanned(doc, dpi):
    out = pymupdf.open()
    for p in doc:
        pix = p.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
        q = out.new_page(width=p.rect.width, height=p.rect.height)
        q.insert_image(q.rect, stream=pix.tobytes("jpeg", jpg_quality=70))
    return out


def black(page, rect):
    """How black the middle of a word is. A redacted word is black apart from its label."""
    r = pymupdf.Rect(rect)
    r.y0, r.y1 = r.y0 + 0.25 * r.height, r.y1 - 0.25 * r.height
    pix = page.get_pixmap(dpi=100, clip=r, colorspace=pymupdf.csGRAY)
    return sum(v < 70 for v in pix.samples) / max(len(pix.samples), 1)


@pytest.mark.parametrize("how", ["typed", "typed, no commas", "scan 300", "scan 200"])
@pytest.mark.parametrize("form", list(PRIVATE))
def test_official_form(form, how):
    doc, private, visible = fill(form, commas="no commas" not in how)
    if how.startswith("scan"):
        doc = scanned(doc, int(how.split()[1]))
    src, pages = redactor.read_document(doc.tobytes(), log=lambda *_: None)
    draft = redactor.make_draft([pages])
    profile = redactor.Profile(redactor.draft_people(draft), draft.streets)
    res = redactor.redact_document(src, pages, profile, set(), "full", log=lambda *_: None)
    out = pymupdf.open(stream=res.data)
    # Judge the page picture alone: a label's white letters would make its box look lighter.
    pictures = pymupdf.open()
    for p in out:
        q = pictures.new_page(width=p.rect.width, height=p.rect.height)
        q.insert_image(q.rect, stream=out.extract_image(p.get_images()[0][0])["image"])
    showing = [(n + 1, w, v) for n, r, w, v in private if black(pictures[n], r) < 0.8]
    lost = [(n + 1, w, v) for n, r, w, v in visible if black(pictures[n], r) > 0.6]
    assert not showing and not lost, f"\nSTILL SHOWING {showing}\nWRONGLY HIDDEN {lost}\nDRAFT {draft.people}"
