"""Drafting the private list from the return itself. Everyone here is invented."""
import os
import sys
import tomllib
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import redactor  # noqa: E402
from test_redactor import assert_clean, ocr_text, scan  # noqa: E402


def cell(p, x, y, w, h, label, *values):
    p.draw_rect(pymupdf.Rect(x, y, x + w, y + h), width=0.6)
    p.insert_text((x + 2, y + 7), label, fontsize=6)
    for i, v in enumerate(values):
        p.insert_text((x + 6, y + 19 + 11 * i), v, fontsize=9, fontname="cour")


def page_1040(doc, dependents="rows"):
    p = doc.new_page(width=612, height=792)
    p.insert_text((40, 40), "Form 1040 U.S. Individual Income Tax Return", fontsize=10)
    cell(p, 40, 50, 180, 24, "Your first name and middle initial", "Marisol T")
    cell(p, 220, 50, 180, 24, "Last name", "Okonkwo-Reyes")
    cell(p, 400, 50, 150, 24, "Your social security number", "222 33 4444")
    cell(p, 40, 74, 180, 24, "If joint return, spouse's first name and middle initial", "Dev")
    cell(p, 220, 74, 180, 24, "Last name", "Okonkwo-Reyes")
    cell(p, 400, 74, 150, 24, "Spouse's social security number", "222 33 5555")
    cell(p, 40, 98, 290, 24, "Home address (number and street). If you have a P.O. box, see instructions.",
         "4821 Broadway")
    cell(p, 40, 122, 290, 24, "City, town, or post office. If you have a foreign address, also complete.",
         "Springfield")
    p.insert_text((40, 160), "Dependents (see instructions):", fontsize=7)
    kids = [("Ottoline", "Okonkwo", "222-33-6666", "Daughter"), ("Bram", "Reyes", "222-33-7777", "Son")]
    if dependents == "rows":  # returns up to 2024: one dependent per row
        p.insert_text((100, 170), "(1) First name", fontsize=6)
        p.insert_text((190, 170), "Last name", fontsize=6)
        p.insert_text((290, 170), "(2) Social security number", fontsize=6)
        p.insert_text((400, 170), "(3) Relationship to you", fontsize=6)
        p.insert_text((40, 183), "If more than four", fontsize=6)
        for i, k in enumerate(kids):
            for x, v in zip((102, 192, 292, 402), k):
                p.insert_text((x, 184 + 13 * i), v, fontsize=9)
    else:  # 2025 onwards: one dependent per column
        for j, (label, col) in enumerate((("(1) First name", 0), ("(2) Last name", 1), ("(3) SSN", 2),
                                          ("(4) Relationship", 3))):
            p.insert_text((60, 184 + 13 * j), label, fontsize=7)
            for i, k in enumerate(kids):
                p.insert_text((180 + 110 * i, 184 + 13 * j), k[col], fontsize=9)
    p.insert_text((40, 260), "1a Total amount from Form W-2, box 1", fontsize=8)
    p.insert_text((480, 260), "85,250.", fontsize=9)
    p.insert_text((40, 275), "2b Taxable interest", fontsize=8)
    p.insert_text((480, 275), "1,234.", fontsize=9)
    cell(p, 40, 400, 150, 24, "Preparer's name", "Quentin Ledgerman")
    cell(p, 40, 424, 260, 24, "Firm's name", "Tallybook LLP")


def page_w2(doc):
    p = doc.new_page(width=612, height=792)
    p.insert_text((40, 40), "W-2 Wage and Tax Statement   Copy C For Employee Records", fontsize=10)
    cell(p, 40, 98, 250, 60, "c Employer's name, address, and ZIP code", "ACME WIDGETS INC",
         "900 INDUSTRIAL PARK", "DAYTON OH 45402")
    cell(p, 290, 98, 130, 24, "3 Social security wages", "85250.00")
    cell(p, 40, 182, 250, 60, "e Employee's first name and initial  Last name", "MARISOL T OKONKWO-REYES",
         "4821 BROADWAY", "SPRINGFIELD IL 62704")


def page_schedule(doc):
    p = doc.new_page(width=612, height=792)
    p.insert_text((40, 40), "SCHEDULE B Interest and Ordinary Dividends", fontsize=10)
    cell(p, 40, 60, 380, 24, "Name(s) shown on return", "Marisol T & Dev Okonkwo-Reyes")
    cell(p, 420, 60, 140, 24, "Your social security number", "222-33-4444")
    p.insert_text((40, 120), "1 List name of payer. Joint account of Dev and Ottoline", fontsize=8)
    p.insert_text((480, 120), "1,234.", fontsize=9)


def page_1099(doc):
    p = doc.new_page(width=612, height=792)
    p.insert_text((40, 40), "Form 1099-INT Interest Income", fontsize=10)
    cell(p, 40, 50, 260, 70, "PAYER'S name, street address, city or town, state or province, country, ZIP",
         "First Fictional Bank", "12 Vault St")
    cell(p, 40, 130, 260, 24, "RECIPIENT'S name", "Marisol Okonkwo-Reyes")
    cell(p, 40, 154, 260, 24, "Street address (including apt. no.)", "4821 Broadway")
    cell(p, 300, 50, 200, 24, "1 Interest income", "1,234.00")


def make(path, dependents="rows"):
    doc = pymupdf.open()
    page_1040(doc, dependents)
    page_w2(doc)
    page_schedule(doc)
    page_1099(doc)
    doc.save(path)
    return path


SECRETS = ["marisol", "okonkwo", "reyes", "ottoline", "bram", "quentin", "ledgerman", "4821",
           "broadway", "222334444", "222335555", "222336666", "222337777"]


def listed(path):
    data = tomllib.loads(path.read_text())
    return {p["label"]: p["name"] for p in data["people"]}, data


@pytest.mark.parametrize("dependents", ["rows", "columns"])
@pytest.mark.parametrize("scanned", [False, True])
def test_list_is_drafted_from_the_return(tmp_path, dependents, scanned, capsys):
    src = make(tmp_path / "r.pdf", dependents)
    if scanned:
        src = scan(src, tmp_path / "scan.pdf")
    draft = src.with_suffix(".private.toml")
    assert redactor.main([str(src)]) == 0
    assert not (tmp_path / "out").exists(), "must stop for review first"
    printed = capsys.readouterr().out
    assert "Okonkwo" not in printed and "Broadway" not in printed
    people, data = listed(draft)
    assert people == {"Taxpayer": "Marisol T Okonkwo-Reyes", "Spouse": "Dev Okonkwo-Reyes",
                      "Dependent 1": "Ottoline Okonkwo", "Dependent 2": "Bram Reyes",
                      "Preparer": "Quentin Ledgerman"}
    assert "4821 broadway" in [x.lower() for x in data["redact"]]
    text = draft.read_text()
    assert '# "ACME WIDGETS INC"' in text and '# "First Fictional Bank"' in text  # suggestions only
    assert "222-33-4444" not in text and "XXX-XX-4444" in text
    assert (os.name == "nt" or draft.stat().st_mode & 0o077 == 0)

    assert redactor.main([str(src), "-o", str(tmp_path / "out")]) == 0  # second run uses the reviewed list
    [out] = (tmp_path / "out").glob("*.pdf")
    both = ocr_text(out) + "".join(p.get_text() for p in pymupdf.open(out))
    assert_clean(both, SECRETS)
    for kept in ("85,250", "1,234", "ACME WIDGETS", "Springfield"):
        assert kept in both


def test_edits_to_the_list_are_respected_and_never_overwritten(tmp_path):
    src = make(tmp_path / "r.pdf")
    redactor.main([str(src)])
    draft = tmp_path / "r.private.toml"
    text = draft.read_text().replace('# "ACME WIDGETS INC"', '"ACME WIDGETS INC"')
    draft.write_text(text)
    assert redactor.main([str(src), "-o", str(tmp_path / "out")]) == 0
    assert draft.read_text() == text
    [out] = (tmp_path / "out").glob("*.pdf")
    assert "ACME" not in "".join(p.get_text() for p in pymupdf.open(out))


def test_no_review_option_does_it_in_one_go(tmp_path):
    src = make(tmp_path / "r.pdf")
    assert redactor.main([str(src), "--no-review", "-o", str(tmp_path / "out")]) == 0
    [out] = (tmp_path / "out").glob("*.pdf")
    assert_clean("".join(p.get_text() for p in pymupdf.open(out)), SECRETS)


def test_folder_shares_one_list(tmp_path):
    folder = tmp_path / "2025"
    folder.mkdir()
    for name, page in (("a", page_1040), ("b", page_w2)):
        doc = pymupdf.open()
        page(doc)
        doc.save(folder / f"{name}.pdf")
    assert redactor.main([str(folder)]) == 0
    assert (folder / "private.toml").exists()
    assert redactor.main([str(folder)]) == 0
    assert len(list(folder.glob("Redacted_*.pdf"))) == 2


def test_no_names_found_is_refused_not_guessed(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((40, 60), "Just some ordinary words about taxable interest and dividends", fontsize=10)
    doc.save(tmp_path / "x.pdf")
    assert redactor.main([str(tmp_path / "x.pdf"), "--no-review"]) != 0
    assert not (tmp_path / "out").exists()


def test_more_ssns_than_people_is_flagged(tmp_path, capsys):
    doc = pymupdf.open()
    page_1040(doc)
    for i in range(4):
        doc[0].insert_text((40, 500 + 14 * i), f"Other person 333-44-555{i}", fontsize=9)
    doc.save(tmp_path / "r.pdf")
    redactor.main([str(tmp_path / "r.pdf")])
    assert "more SSNs than people" in capsys.readouterr().out


def drafted(build):
    doc = pymupdf.open()
    build(doc.new_page(width=612, height=792))
    page = redactor.PageState([redactor.Word(*w[:5]) for w in doc[0].get_text("words")], [])
    return redactor.make_draft([[page]])


def top(p, first, last, sfirst="", slast=""):
    cell(p, 40, 50, 180, 24, "Your first name and middle initial", first)
    cell(p, 220, 50, 180, 24, "Last name", last)
    cell(p, 400, 50, 150, 24, "Your social security number", "222 33 4444")
    cell(p, 40, 74, 180, 24, "If joint return, spouse's first name and middle initial", sfirst)
    cell(p, 220, 74, 180, 24, "Last name", slast)
    cell(p, 400, 74, 150, 24, "Spouse's social security number", "")
    cell(p, 40, 98, 290, 24, "Home address (number and street). If you have a P.O. box, see instructions.",
         "77 Lakeview Ter")


@pytest.mark.parametrize("first,last,expected", [
    ("Ana", "de la Cruz", "Ana de la Cruz"), ("Sean P", "O'Brien Jr", "Sean P O'Brien Jr"),
    ("JOSÉ", "NÚÑEZ", "JOSÉ NÚÑEZ"), ("Mary Jo", "Van Dyke", "Mary Jo Van Dyke"),
])
def test_single_filer_with_varied_names(first, last, expected):
    assert drafted(lambda p: top(p, first, last)).people == [("Taxpayer", expected)]


def test_siblings_with_similar_names_are_both_kept():
    def build(p):
        top(p, "Rosa", "Vega")
        p.insert_text((40, 160), "Dependents (see instructions):", fontsize=7)
        p.insert_text((100, 170), "(1) First name", fontsize=6)
        p.insert_text((190, 170), "Last name", fontsize=6)
        p.insert_text((290, 170), "(2) Social security number", fontsize=6)
        for i, k in enumerate(("Maria", "Mario", "Marie")):
            p.insert_text((102, 184 + 13 * i), k, fontsize=9)
            p.insert_text((192, 184 + 13 * i), "Vega", fontsize=9)
    assert [n for _, n in drafted(build).people] == ["Rosa Vega", "Maria Vega", "Mario Vega", "Marie Vega"]


def test_list_survives_odd_characters(tmp_path):
    d = redactor.Draft(people=[("Taxpayer", 'Al "Bo" C\\D')], orgs=["A\x7fB"], streets=['1 "X" St'])
    f = tmp_path / "l.toml"
    f.write_text(redactor.draft_text(d, ""), encoding="utf-8")
    assert redactor.load_profile(f).people[0].name == 'Al "Bo" C\\D'


def read(path):
    return redactor.read_document(path.read_bytes(), log=lambda *_: None)


def test_report_says_what_was_hidden_where_without_private_data(tmp_path):
    src, pages = read(make(tmp_path / "r.pdf"))
    profile = redactor.Profile([redactor.Person("Marisol Okonkwo-Reyes", "Taxpayer"),
                             redactor.Person("Typo Nobody", "Child")], ["4821 Broadway", "Nowhere LLC"])
    res = redactor.redact_document(src, pages, profile, set(), "last4", log=lambda *_: None)
    assert {i.page for i in res.items} == {1, 2, 3, 4}
    assert any(i.kind == "ssn" and i.page == 3 and i.label == "XXX-XX-4444" for i in res.items)
    assert res.unused == ["Typo Nobody", "Nowhere LLC"]
    said = " ".join(t for _, t in res.questions)
    assert "4 different SSNs" in said and "left visible" in said
    assert_clean(said + " ".join(i.label for i in res.items), SECRETS)


def test_area_marked_by_hand_is_removed_from_picture_and_text(tmp_path):
    src, pages = read(make(tmp_path / "r.pdf"))
    profile = redactor.Profile([redactor.Person("Marisol Okonkwo-Reyes", "Taxpayer")], [])
    box = pymupdf.Rect(470, 250, 540, 264)  # around 85,250.
    res = redactor.redact_document(src, pages, profile, set(), "last4", {0: [box]}, log=lambda *_: None)
    page = pymupdf.open(stream=res.data)[0]
    assert "85,250" not in page.get_text()
    assert page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY).pixel(530, 257)[0] < 30


def test_empty_box_next_to_a_label_is_asked_about(tmp_path):
    doc = pymupdf.open()
    page_1040(doc)
    doc[0].insert_text((40, 560), "35b Routing number", fontsize=8)
    doc.save(tmp_path / "r.pdf")
    src, pages = read(tmp_path / "r.pdf")
    res = redactor.redact_document(src, pages, redactor.Profile([redactor.Person("Marisol Reyes", "T")], []), set(),
                               "last4", log=lambda *_: None)
    assert any(p == 1 and "Routing number" in t for p, t in res.questions)


def test_label_that_repeats_the_name_is_refused(tmp_path):
    src, pages = read(make(tmp_path / "r.pdf"))
    with pytest.raises(redactor.RedactionError, match="label"):
        redactor.redact_document(src, pages, redactor.Profile([redactor.Person("Dev Reyes", "Dev")], []), set(),
                             "last4", log=lambda *_: None)


def test_locked_pdf_needs_its_password(tmp_path):
    make(tmp_path / "r.pdf")
    pymupdf.open(tmp_path / "r.pdf").save(tmp_path / "l.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256,
                                          user_pw="opensesame", owner_pw="opensesame")
    data = (tmp_path / "l.pdf").read_bytes()
    for wrong in ("", "nope"):
        with pytest.raises(redactor.NeedsPassword):
            redactor.read_document(data, wrong, log=lambda *_: None)
    assert len(redactor.read_document(data, "opensesame", log=lambda *_: None)[1]) == 4


def words(*texts):
    out, x = [], 0
    for t in texts:
        out.append(redactor.Word(x, 0, x + 6 * len(t), 10, t))
        x += 6 * len(t) + 4
    return out


def name_labels(people, *texts):
    return [f.label for f in redactor.detect(words(*texts), redactor.Profile(people, []))]


def test_first_two_letters_of_names_can_stay_visible():
    me = redactor.Person("Marisol T Okonkwo-Reyes", "Taxpayer", True)
    kid = redactor.Person("Ottoline Okonkwo-Reyes", "Dependent 1")
    assert name_labels([me], "MARISOL", "T", "OKONKWO-REYES") == ["Ma*** Ok***"]
    assert name_labels([me], "Marisol") == ["Ma***"]
    assert name_labels([me, kid], "Ottoline", "Okonkwo-Reyes") == ["Dependent 1"]
    assert name_labels([me, kid], "Okonkwo-Reyes") == ["Ok***"]
    # Short names must not be given away whole.
    assert name_labels([redactor.Person("Bo Lee", "x", True)], "Bo", "Lee") == ["B*** L***"]


def test_either_half_of_a_double_surname_is_hidden():
    me = redactor.Person("Dev Okonkwo-Reyes", "Taxpayer")
    assert name_labels([me], "Reyes") == ["Taxpayer"] and name_labels([me], "Okonkwo") == ["Taxpayer"]


def test_letters_left_visible_do_not_trip_the_final_check(tmp_path):
    src, pages = read(make(tmp_path / "r.pdf"))
    people = [redactor.Person("Marisol T Okonkwo-Reyes", "Taxpayer", True), redactor.Person("Ma Ok", "Friend", True)]
    res = redactor.redact_document(src, pages, redactor.Profile(people, []), set(), "last4", log=lambda *_: None)
    assert "Ma***" in pymupdf.open(stream=res.data)[0].get_text()


@pytest.mark.parametrize("stem,expected", [
    ("2025 Tax Return", "2025 Tax Return"), ("Marisol_2025_return", "Ma_2025_return"),
    ("marisol okonkwo-reyes 2025", "Ma Ok 2025"), ("reyes-2025-final", "Re-2025-final"),
    ("Ottoline 1040", "1040"), ("return 222-33-4444", "return"), ("MarisolOkonkwoReyes2025", "Ma Ok"),
])
def test_file_name_keeps_everything_but_private_parts(stem, expected):
    prof = redactor.Profile([redactor.Person("Marisol T Okonkwo-Reyes", "Taxpayer", True),
                          redactor.Person("Ottoline Vega", "Dependent 1")], [])
    assert redactor.safe_stem(stem, prof) == expected


def test_command_line_saves_beside_the_original(tmp_path):
    src = make(tmp_path / "2025 return.pdf")
    before = src.read_bytes()
    assert redactor.main([str(src), "--no-review"]) == 0
    assert (tmp_path / "Redacted_2025 return.pdf").exists() and src.read_bytes() == before
    text = pymupdf.open(tmp_path / "Redacted_2025 return.pdf")[0].get_text()
    assert "Ma***" in text and "Ok***" in text and "Ot***" in text and "Marisol" not in text


def test_folder_run_does_not_redact_its_own_output_again(tmp_path):
    make(tmp_path / "a.pdf")
    for _ in range(3):  # drafts the list, then redacts twice
        assert redactor.main([str(tmp_path)]) == 0
    assert sorted(p.name for p in tmp_path.glob("*.pdf")) == ["Redacted_a.pdf", "Redacted_a_2.pdf", "a.pdf"]


def test_headings_are_not_people():
    def read(text):
        return redactor.person_name([redactor.Word(60 * i, 0, 60 * i + 50, 10, t) for i, t in enumerate(text.split())])
    for text in ("Passive Activity Type", "Passive Activity TypeNot", "Passive Activity TypeOther", "Section A Increases",
                 "Section B Decreases", "Beginning Basis", "Suspended Losses Allowed", "Internal Revenue Service",
                 "Distributive Share Items", "Rental Real Estate", "OtherDeductions Net"):
        assert read(text) is None, text
    # Names that are also words, or have a capital inside, and a heading right after a name
    for text in ("Grant Price", "Penny Cash", "James Bond", "Rose Share", "Ronan McDonald", "Ana DeLuca", "Ian MacArthur",
                 "Page Banks", "Marisol T Okonkwo-Reyes", "April May", "LeAnn Major", "Will Self",
                 "Ada Gross", "Alicia Key", "Maddox Prior", "Nguyen Thi Loan"):
        assert read(text) == text
    assert read("Marisol Okonkwo Total Losses") == "Marisol Okonkwo"
    assert read("Marisol Okonkwo Total Income") == "Marisol Okonkwo"
    assert read("Marisol Reyes Holding 123-45-6789") == "Marisol Reyes Holding"
    assert read("Total Income") is None and read("Net Rental Income") is None
    for text in ("Royalty Jones", "Ana Holding", "Sven Loss", "Holding Marie Berg", "Ann Books"):  # one such word is not enough
        assert read(text) == text
    assert not redactor.HEADING_WORDS & redactor.COMMON_NAMES


def test_first_name_box_accepts_any_name():
    words = [redactor.Word(60 * i, 0, 60 * i + 50, 10, t) for i, t in enumerate(["Royalty", "Holding"])]
    assert redactor.person_name(words, labelled=True) == "Royalty Holding" and redactor.person_name(words) is None


def test_surnames_that_are_also_form_words():
    d = drafted(lambda p: top(p, "Mary", "Street", "Ann", "Town"))
    assert [n for _, n in d.people] == ["Mary Street", "Ann Town"]
    words = lambda s: [redactor.Word(60 * i, 0, 60 * i + 50, 10, t) for i, t in enumerate(s.split())]
    assert redactor.split_couple(words("Mary Street")) == ["Mary Street"]
    assert redactor.split_couple(words("Ben & Mary Post")) == ["Ben Post", "Mary Post"]
    for label in ("Street", "Street Address", "City Town", "Post Office Address", "Home Address", "Foreign Country Name"):
        assert redactor.person_name(words(label), labelled=True) is None and not redactor.split_couple(words(label)), label


def test_names_typed_in_small_letters():
    d = drafted(lambda p: top(p, "marisol t", "okonkwo", "Ann", "berg"))
    assert [n for _, n in d.people] == ["marisol t okonkwo", "Ann berg"], d.people
    words = lambda s: [redactor.Word(60 * i, 0, 60 * i + 50, 10, t) for i, t in enumerate(s.split())]
    assert redactor.split_couple(words("marisol okonkwo")) == ["marisol okonkwo"]
    assert redactor.split_couple(words("Royalty Holding Berg")) == ["Royalty Holding Berg"]
    for label in ("see attached", "if joint return", "print or type", "and middle initial", "passive activity", "Passive Activity TypeOther"):
        assert not redactor.split_couple(words(label)), label
