"""K-1s and business returns (1065, 1120-S, 1041). Every name here is invented."""
import sys
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import redactor  # noqa: E402
from test_draft import cell  # noqa: E402
from test_redactor import assert_clean, ocr_text, scan  # noqa: E402

FIRM = "Juniper & Vale Holdings, LLC"


def right_side(p):
    for i, (label, value) in enumerate((("1 Ordinary business income (loss)", "48,211."),
                                        ("2 Net rental real estate income (loss)", "12,900."),
                                        ("4a Guaranteed payments for services", "30000"),
                                        ("19 Distributions", "15,500."))):
        cell(p, 320, 60 + 26 * i, 240, 26, label, value)


def k1(p, kind):
    who = {"1065": ("Partnership", "Partner"), "1120-S": ("Corporation", "Shareholder"),
           "1041": ("Estate's or trust", "Beneficiary")}[kind]
    p.insert_text((40, 40), f"Schedule K-1 (Form {kind}) 2025", fontsize=11)
    cell(p, 40, 60, 270, 24, f"A {who[0]}'s employer identification number", "47-1122338")
    firm = "LARKSPUR FAMILY TRUST" if kind == "1041" else FIRM
    cell(p, 40, 84, 270, 60, f"B {who[0]}'s name, address, city, state, and ZIP code", firm,
         "900 INDUSTRIAL PARK", "DAYTON OH 45402")
    label = "E Partner's SSN or TIN (Do not use TIN of a disregarded entity.)" if kind == "1065" \
        else f"E {who[1]}'s identifying number"
    cell(p, 40, 160, 270, 24, label, "222334444")
    label = "F Name, address, city, state, and ZIP code for partner entered in E" if kind == "1065" \
        else f"F {who[1]}'s name, address, city, state, and ZIP code"
    cell(p, 40, 184, 270, 60, label, "TAMSIN R ABERNATHY", "77 LAKEVIEW TER", "SPRINGFIELD IL 62704")
    if kind == "1065":
        p.insert_text((42, 262), "L Partner's capital account analysis", fontsize=7)
        for i, (t, v) in enumerate((("Beginning capital account", "125000"), ("Capital contributed", "20000"),
                                    ("Ending capital account", "161711"))):
            p.insert_text((46, 276 + 13 * i), t, fontsize=8)
            p.insert_text((230, 276 + 13 * i), v, fontsize=9)
    right_side(p)


def page_1065(p):
    p.insert_text((40, 30), "Form 1065 U.S. Return of Partnership Income 2025", fontsize=11)
    cell(p, 40, 50, 110, 24, "A Principal business activity", "Real estate")
    cell(p, 150, 50, 270, 24, "Name of partnership", FIRM)
    cell(p, 420, 50, 150, 24, "D Employer identification number", "471122338")
    cell(p, 40, 74, 110, 24, "C Business code number", "531120")
    cell(p, 150, 74, 270, 24, "Number, street, and room or suite no. If a P.O. box, see instructions.",
         "4821 Broadway Suite 300")
    cell(p, 420, 74, 150, 24, "E Date business started", "03/01/2011")
    p.insert_text((40, 130), "1a Gross receipts or sales", fontsize=8)
    p.insert_text((480, 130), "912,400.", fontsize=9)
    p.insert_text((40, 145), "Accounts receivable", fontsize=8)
    p.insert_text((480, 145), "45300", fontsize=9)
    p.insert_text((40, 200), "Designated Partnership Representative (see instructions)", fontsize=8)
    cell(p, 40, 206, 300, 24, "Name of PR", "Tamsin Abernathy")
    cell(p, 340, 206, 220, 24, "U.S. phone number of PR", "555-867-5309")
    p.insert_text((40, 260), "(i) Name of Individual or Estate", fontsize=7)
    p.insert_text((260, 260), "(ii) Identifying Number (if any)", fontsize=7)
    p.insert_text((420, 260), "(iii) Country of Citizenship", fontsize=7)
    for i, (n, t) in enumerate((("Tamsin Abernathy", "222-33-4444"), ("Osric Penhaligon", "222-33-5555"))):
        for x, v in ((42, n), (262, t), (422, "United States")):
            p.insert_text((x, 275 + 13 * i), v, fontsize=9)


def page_1120s(p):
    p.insert_text((40, 30), "Form 1120-S U.S. Income Tax Return for an S Corporation 2025", fontsize=11)
    cell(p, 150, 50, 270, 24, "Name", "Thistledown Bakery Inc")
    cell(p, 420, 50, 150, 24, "D Employer identification number", "47-9988776")
    cell(p, 150, 74, 270, 24, "Number, street, and room or suite no. If a P.O. box, see instructions.",
         "12 Harbour Walk")
    p.insert_text((40, 130), "7 Compensation of officers (see instructions)", fontsize=8)
    p.insert_text((480, 130), "88,000.", fontsize=9)
    p.insert_text((40, 180), "(a) Name of officer", fontsize=7)
    p.insert_text((220, 180), "(b) Social security number", fontsize=7)
    p.insert_text((400, 180), "(c) Percent of time devoted to business", fontsize=7)
    for x, v in ((42, "Osric Penhaligon"), (222, "222-33-5555"), (402, "100")):
        p.insert_text((x, 194), v, fontsize=9)


def build(path, *pages, scanned=False):
    doc = pymupdf.open()
    for page in pages:
        page(doc.new_page(width=612, height=792))
    doc.save(path)
    return scan(path, path.with_name("scan.pdf")) if scanned else path


def everything(path):
    return ocr_text(path) + "".join(p.get_text() for p in pymupdf.open(path))


def draft_of(path):
    return redactor.make_draft([redactor.read_document(path.read_bytes(), log=lambda *_: None)[1]])


@pytest.mark.parametrize("scanned", [False, True])
@pytest.mark.parametrize("kind", ["1065", "1120-S", "1041"])
def test_k1(tmp_path, kind, scanned):
    src = build(tmp_path / "k1.pdf", lambda p: k1(p, kind), scanned=scanned)
    d = draft_of(src)
    firm = "LARKSPUR FAMILY TRUST" if kind == "1041" else FIRM
    assert d.people == [("Person", "TAMSIN R ABERNATHY"), ("Business", firm)]
    assert redactor.main([str(src), "--no-review", "-o", str(tmp_path / "out")]) == 0
    [out] = (tmp_path / "out").glob("*.pdf")
    text = everything(out)
    assert_clean(text, ["juniper", "vale", "larkspur", "tamsin", "abernathy", "222334444", "471122338",
                        "77lakeview", "900industrial"])
    for kept in ("48,211", "12,900", "30000", "15,500", "SPRINGFIELD"):
        assert kept in text, kept
    if kind == "1065":  # capital accounts are amounts, not account numbers
        for kept in ("125000", "20000", "161711"):
            assert kept in text, kept


@pytest.mark.parametrize("scanned", [False, True])
def test_partnership_and_s_corporation_returns(tmp_path, scanned):
    src = build(tmp_path / "biz.pdf", page_1065, page_1120s, scanned=scanned)
    d = draft_of(src)
    assert {n for r, n in d.people if r == "Business"} == {FIRM, "Thistledown Bakery Inc"}
    assert {n for r, n in d.people if r != "Business"} == {"Tamsin Abernathy", "Osric Penhaligon"}
    assert redactor.main([str(src), "--no-review", "-o", str(tmp_path / "out")]) == 0
    [out] = (tmp_path / "out").glob("*.pdf")
    text = everything(out)
    assert_clean(text, ["juniper", "thistledown", "tamsin", "abernathy", "osric", "penhaligon", "4821", "12harbour",
                        "222334444", "222335555", "471122338", "479988776", "8675309"])
    for kept in ("912,400", "45300", "88,000", "531120", "Partnership Income", "S Corporation", "Real estate"):
        assert kept in text, kept


def words(text):
    out, x = [], 0
    for t in text.split():
        out.append(redactor.Word(x, 0, x + 6 * len(t), 10, t))
        x += 6 * len(t) + 4
    return out


@pytest.mark.parametrize("name,text,hidden", [
    ("Juniper & Vale Holdings, LLC", "Paid to JUNIPER & VALE HOLDINGS LLC in 2025", "JUNIPER & VALE HOLDINGS LLC"),
    ("Juniper & Vale Holdings, LLC", "K-1 from Juniper & Vale", "Juniper & Vale"),
    ("Juniper & Vale Holdings, LLC", "stock holdings and real estate", ""),
    ("Capital Partners LLC", "Partners share of capital and income", ""),
    ("Capital Partners LLC", "from Capital Partners LLC today", "Capital Partners LLC"),
    ("Q&ZT7, LLC", "loan to Q&ZT7 repaid", "Q&ZT7"),
    ("Penhaligon Group Inc", "due from Penhaligon", "Penhaligon"),
])
def test_business_names_match_as_phrases_not_loose_words(name, text, hidden):
    prof = redactor.Profile([redactor.Person(name, "Business", entity=True)], [])
    assert " ".join(f.text for f in redactor.detect(words(text), prof)) == hidden


def test_business_name_leaves_file_name():
    prof = redactor.Profile([redactor.Person("Q&ZT7, LLC", "Business", True, entity=True)], [])
    assert "ZT7" not in redactor.safe_stem("2021 return 1065 - Q&ZT7, LLC", prof)
    assert "2021 return 1065" in redactor.safe_stem("2021 return 1065 - Q&ZT7, LLC", prof)


def test_undashed_ein_is_called_an_ein():
    found = redactor.detect(words("Employer identification number 471122338"), redactor.Profile([], []))
    assert [f.kind for f in found] == ["ein"]
