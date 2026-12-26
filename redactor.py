"""Redact personal data from tax PDFs before sharing them with an LLM.

Runs entirely on this computer. Each page is redrawn as a picture with the
sensitive areas painted over, and saved in a brand-new PDF with a searchable
layer holding only the words that were kept. Nothing else from the original
file (hidden text, form fields, metadata, attachments) is copied.

The first run reads the return and drafts a private list of the names and
streets in it. Review that list, then run the same command again to redact.
"""
from __future__ import annotations

import argparse
import csv
import getpass
import io
import json
import math
import multiprocessing
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import tomllib
import unicodedata
from collections import Counter, OrderedDict, deque
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

import pymupdf

# The library prints damaged page content, which can be private, to the console.
pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

__version__ = "0.9.0"
OCR_DPI = 300
OUT_DPI = 200
MAX_ROUNDS = 5
MANY_PAGES = 25  # from here on, starting helpers takes less time than they save
PREFIX = "Redacted_"
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}  # no flashing console on Windows

KINDS = {
    "ssn": "SSN / ITIN", "ein": "Employer EIN", "account": "Account / routing number",
    "number": "Other long number", "pin": "IP PIN / signing PIN", "ptin": "Preparer PTIN",
    "id": "State ID / license / control number", "phone": "Phone", "email": "Email",
    "address": "Street address", "zip4": "ZIP+4 suffix", "dob": "Date of birth",
    "name": "Name", "custom": "Text you listed or marked", "signature": "Signature area",
}

class RedactionError(Exception):
    """The file could not be made safe, so nothing was written."""


class NeedsPassword(RedactionError):
    """The PDF is locked and no working password was given."""


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    ocr: bool = False
    conf: float = 100

    @property
    def rect(self) -> pymupdf.Rect:
        return pymupdf.Rect(self.x0, self.y0, self.x1, self.y1)

    @property
    def h(self) -> float:
        return max(self.y1 - self.y0, 1)


@dataclass
class Person:
    name: str
    label: str
    letters: bool = False  # show the first letters ("Ma***") instead of the label
    entity: bool = False   # a business or trust: matched as a phrase, never word by word


@dataclass
class Profile:
    people: list[Person]
    literals: list[str]


@dataclass
class Finding:
    kind: str
    label: str
    rects: list[pymupdf.Rect]
    secret: str = ""   # its digits
    text: str = ""
    value: str = ""    # digits and letters, for finding it again elsewhere
    by_hand: bool = False
    also: set[str] = field(default_factory=set)  # its value read another way


# ---------------------------------------------------------------- detection

@lru_cache(maxsize=100_000)
def norm(s: str) -> str:
    """Letters and digits only, in lower case, without accents: 'Núñez-Weiß' is 'nunezweiss'."""
    return "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if c.isalnum())


# Letters and digits that OCR confuses are treated as equal when looking for known text.
FOLD = str.maketrans("oqilzsb", "0011258")
OCR_DIGITS = str.maketrans("OoQDIl|!SB", "0000111158")
DASHES = str.maketrans("\u2010\u2011\u2012\u2013\u2014\u2212\u00ad", "-------")


def clean(w: Word) -> str:
    """Word text for matching: plain dashes, and common OCR digit mix-ups undone."""
    return cleaned(w.text, w.ocr)


@lru_cache(maxsize=100_000)
def cleaned(text: str, ocr: bool) -> str:
    t = text.translate(DASHES).replace("\u00a0", " ")
    if ocr and len(t) >= 3 and sum(c.isdigit() for c in t) * 2 >= len(t):
        t = t.translate(OCR_DIGITS)
    return t


class Row:
    """Words on one visual line, with a map from text position back to word."""

    def __init__(self, words: list[Word]):
        self.words = sorted(words, key=lambda w: w.x0)
        self.y0 = min(w.y0 for w in words)
        self.y1 = max(w.y1 for w in words)
        self.text, self.owner = "", []
        self.norm, self.norm_owner = "", []
        self.norm_starts, self.norm_ends = set(), set()
        for i, w in enumerate(self.words):
            if i:
                # Two spaces mark a new column, which most patterns will not cross.
                gap = "  " if w.x0 - self.words[i - 1].x1 > 1.8 * max(w.h, self.words[i - 1].h) else " "
                self.text += gap
                self.owner += [None] * len(gap)
            t = clean(w)
            if w.ocr:  # a line of the form read as part of a label: "B_Corporation's", "|Name"
                t = re.sub(r"^(?:[A-Za-z]\d?)?[_|]+(?=[A-Za-z]{2})", lambda m: re.sub(r"[_|]", " ", m[0]), t)
            self.text += t
            self.owner += [i] * len(t)
            self.norm_starts.add(len(self.norm))
            n = norm(t).translate(FOLD)
            self.norm += n
            self.norm_owner += [i] * len(n)
            self.norm_ends.add(len(self.norm))

    def span(self, start: int, end: int) -> list[int]:
        return sorted({i for i in self.owner[start:end] if i is not None})

    def tokens(self) -> list[tuple[list[int], str]]:
        """Single words, with digits printed one per box joined into one token."""
        out, run = [], []

        def flush():
            if len(run) >= 5:
                out.append(([i for i, _ in run], "".join(d for _, d in run)))
            else:
                out.extend(([i], d) for i, d in run)
            run.clear()

        for i, w in enumerate(self.words):
            m = re.fullmatch(r"[|\[\]{}()_]*(\d)[|\[\]{}()_]*", clean(w))
            if m:
                run.append((i, m[1]))
            else:
                flush()
                out.append(([i], re.sub(r"[_|]", "", clean(w)).strip(" [](){}:;,.#*")))
        flush()
        return out


    def grouped(self) -> list[tuple[list[int], str]]:
        """Numbers printed in groups, such as "4478 2210 93", joined into one token."""
        out, run = [], []
        for i, w in enumerate(self.words):
            t = clean(w).strip(":;,.#")
            near = run and w.x0 - self.words[run[-1][0]].x1 < 1.8 * w.h
            if re.fullmatch(r"\d{1,8}", t) and (near or not run):
                run.append((i, t))
                continue
            out.append(run)
            run = [(i, t)] if re.fullmatch(r"\d{1,8}", t) else []
        out.append(run)
        joined = [([i for i, _ in g], "".join(t for _, t in g)) for g in out if len(g) > 1]
        return [g for g in joined if 6 <= len(g[1]) <= 34]


def make_rows(words: list[Word]) -> list[Row]:
    rows: list[list[Word]] = []
    for w in sorted((w for w in words if w.text.strip()), key=lambda w: (w.y0 + w.y1) / 2):
        mid = (w.y0 + w.y1) / 2
        if rows:
            last = rows[-1][-1]
            if abs(mid - (last.y0 + last.y1) / 2) < 0.45 * min(w.h, last.h):
                rows[-1].append(w)
                continue
        rows.append([w])
    return [Row(r) for r in rows]


SUFFIX = ("Street|St|Avenue|Ave|Av|Road|Rd|Drive|Dr|Lane|Ln|Court|Ct|Circle|Cir|Boulevard|Blvd|"
          "Place|Pl|Terrace|Ter|Trail|Trl|Parkway|Pkwy|Way|Highway|Hwy|Square|Sq|Loop|Run|Plaza|"
          "Path|Pike|Alley|Cove|Crossing|Xing|Ridge|Row|Point|Pt")
SUFFIX += "|" + SUFFIX.upper()
STREET = re.compile(
    rf"(?<![\w.,$-])(?:[NSEW]{{1,2}})?\d{{1,6}}[A-Z]?(?:-\d+)? (?:[A-Z0-9][\w.'\u2019-]* ){{1,5}}?(?:{SUFFIX})\b\.?"
    r"(?: (?:NE|NW|SE|SW|[NSEW])\b\.?)?"
    r"|(?<![\w.,$-])\d{1,6} (?:[A-Z][\w.]* ){0,3}(?:Highway|Hwy|Route|Rte|HIGHWAY|HWY|ROUTE|RTE|"
    r"County Road|COUNTY ROAD|CR|FM) \d+\b")

# The same in lower case, only with endings that are not also everyday words.
STREET_LOWER = re.compile(
    r"(?i)(?<![\w.,$-])\d{1,6}[a-z]? (?:[a-z0-9][\w.'\u2019-]* ){1,4}?(?:street|st|avenue|ave|road|rd|drive|dr|lane|ln|"
    r"boulevard|blvd|circle|cir|court|ct|highway|hwy|parkway|pkwy|terrace|trail|trl)\b\.?")
NOT_STREET = set("""
tax taxes taxable paid other income if see for form line total amount from enter your this add subtract multiply net
gross schedule part year interest wages box column you are is was with not any all
""".split())
SMALL_WORDS = set("a an and at by in of on or the to".split())
_SEP = r"(?: ?- ?| {1,2})"  # between the parts of an identifier; two spaces need a label nearby

CARD = re.compile(r"(?<![\d-])\d{4}(?:[ -]\d{4}){3}(?![\d-])|(?<![\d-])\d{4}[ -]\d{6}[ -]\d{5}(?![\d-])")


def is_card(text: str) -> bool:
    """Real card numbers pass a checksum; four years or amounts in a row almost never do."""
    digits = [int(c) for c in text if c.isdigit()][::-1]
    return digits[-1] in {3, 4, 5, 6} and sum(d if i % 2 == 0 else sum(divmod(2 * d, 10))
                                              for i, d in enumerate(digits)) % 10 == 0


PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email", re.compile(r"[\w.+-]{1,64} ?@ ?[\w-]{1,64}(?:\.[\w-]{1,64}){1,8}")),
    ("zip4", re.compile(r"(?<![\d-])\d{5}-\d{4}(?![\d-])")),
    ("ssn", re.compile(rf"(?<![\d-])\d{{3}}{_SEP}\d{{2}}(?:{_SEP})?\d{{4}}(?!\d)")),
    ("ssn", re.compile(r"(?<![\d./])\d{3}([./])\d{2}\1\d{4}(?![\d/]|\.\d)")),
    ("ein", re.compile(r"(?<![\d-])\d{2}(?: ?- ?| {1,2})\d{7}(?!\d)")),
    ("number", CARD),
    ("account", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")),
    ("phone", re.compile(r"(?<![\d-])(?:\+?1[ .-]?)?(?:\(\d{3}\) *|\d{3}[./-] ?)\d{3}[ .-]{1,3}\d{4}(?!\d)"
                         r"|(?<![\d,.$-])\d{3} \d{3}[ -]\d{4}(?![\d,.])"
                         r"|(?<![\w+])\+\d{1,3}(?:[ .-]?\(?\d{1,4}\)?){2,5}(?!\d)")),
    ("ptin", re.compile(r"(?<![A-Za-z0-9])P ?\d{8}(?!\d)")),
    # A bank PIN. Four digits are common, so only right after the word.
    ("pin", re.compile(r"\bPIN\b[ :#-]{1,4}(?:(?:number|no\.?|code|is)[ :#-]{1,4})?\d{4}(?![\d,.-]*\d)", re.I)),
    ("address", STREET),
    ("address", STREET_LOWER),
    ("address", re.compile(r"\bP\.? ?O\.? ?Box #?\d+|\b(?:RR|HC|PSC|CMR|Unit) #?\d+,? Box #?\d+", re.I)),
    ("address", re.compile(r"\b(?:Apt|Apartment|Unit|Suite|Ste)\b\.? ?(?:no\.? ?)?#? ?(?:\d+\w*|[A-Z]-?\d+)\b", re.I)),
    ("number", re.compile(r"(?<![\d.,$])\d{8,34}(?!\d|,\d|\.\d)")),
]

SSN_CONTEXT = re.compile(r"\bSSN\b|social security n|\bITIN\b|taxpayer identification|identifying number|"
                         r"\bSSN or TIN\b", re.I)
EIN_CONTEXT = re.compile(r"employer identification|\bEIN\b", re.I)

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
DATE = re.compile(rf"\d{{4}}[-./ ]\d{{1,2}}[-./ ]\d{{1,2}}|\d{{1,2}}[-./ ]{{1,3}}\d{{1,2}}[-./ ]{{1,3}}(?:\d{{4}}|\d{{2}})\b|"
                  rf"\b\d{{8}}\b|{_MONTH} \d{{1,2}},? \d{{4}}|\d{{1,2}} {_MONTH},? \d{{4}}", re.I)
DOB_LABEL = re.compile(r"date of birth|birth ?date|\bDOB\b|\bborn\b(?! before)", re.I)  # "born before January 2, 1962" is printed on Form 1040
# "Account" alone also appears in ordinary phrases ("account fees 12,500"), so without one of
# these words after it, only the very next word can be the number.
NUMBER_WORD = re.compile(r"\W*(?:number|no\b|num\b|nbr|#|:|ending|ID\b)", re.I)

ACCOUNT_CONTEXT = re.compile(
    r"(?<!capital )\baccount\b(?! analysis)|\bacct\b|\ba/c\b|\brouting\b|\bRTN\b|\bIBAN\b", re.I)

# A printed label, and what a value beside it or just below it looks like.
ADJACENT: list[tuple[str, re.Pattern, re.Pattern]] = [
    ("pin", re.compile(r"\bPINs?\b|Personal identification number", re.I), re.compile(r"\d{5,6}")),
    ("account", ACCOUNT_CONTEXT,
     re.compile(r"(?=(?:[^\d]*\d){5})[A-Z0-9-]+", re.I)),
    ("address", re.compile(r"\bApt\.? n\w\b", re.I),
     re.compile(r"\d{1,4}[A-Z]?|[A-Z]-?\d{1,4}|[A-Z]")),
    ("id", re.compile(r"state [i1l]d\b|\bcontr\S+ number|licen[sc]e (?:number|no)|driver.?s licen[sc]e|passport", re.I),
     re.compile(r"(?=(?:[^\d]*\d){4})[A-Z0-9-]+", re.I)),
]
NOT_ADJACENT = re.compile(r"\d{2}-\d{7}|\d{5}-\d{4}|(?:19|20)\d\d-(?:19|20)?\d\d")
ADDRESS_LABEL = re.compile(
    r"address(?= \(|,? and zip|, city)|number,? (?:and )?street|street address|\b(?:mailing|business) address|address of each property", re.I)
SIGNATURE_LABEL = re.compile(r"\b(?:your|[a-z]+['\u2019]s) signature\b|\bSignature\b|\bSIGNATURE\b", re.I)

GENERIC = {"pin": "[PIN]", "dob": "[DOB]", "account": "[ACCOUNT]", "id": "[ID]", "ein": "[EIN]",
           "phone": "[PHONE]", "email": "[EMAIL]", "ptin": "[PTIN]", "address": "[STREET]",
           "number": "[NUMBER]", "custom": "[REMOVED]", "signature": "[SIGNATURE]"}


def one_edit(a: str, b: str) -> bool:
    """True if a and b differ by at most one inserted, dropped or changed letter."""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = next((k for k in range(len(a)) if a[k] != b[k]), len(a))
    return a[i:] == b[i + 1:] or a[i + 1:] == b[i + 1:]


def mask(name: str) -> str:
    """'Marisol' becomes 'Ma***'. Names of three letters or fewer show only one, and Chinese,
    Japanese and Korean names none, because one character can be the whole surname."""
    plain = re.sub(r"[\W_]", "", name)
    if any(c >= "\u2e80" for c in plain):
        return "***"
    return plain[:2 if len(plain) > 3 else 1] + "***"


MASKED = re.compile(r"[^\W_]{1,2}\*{3}")
# Names that are also everyday words. In lower case they only count beside another listed name.
COMMON_NAMES = set("""
max van gay kit bee lot ace ash bay bud dot don fin jet lea mac rod sal sol val
will mark grant may rose bill frank art dean chase page price young long brown white green black gray grey rich sue
pat drew grace hope faith joy dawn eve june april august summer autumn field fields bank banks case cash church day
gene guy jack john king knight lane law love major miles miller moore noble parks penny pope power rate ray reed
rich robin rob short small stone storm street strong sunny taylor true trust violet wade walker ward waters way wells
west win wise wood woods worth wright bond brook brooks bush carter cook cooper dale day dell duke earl farmer fisher
forest gift hall harmony heath hill holly house hunter iris ivy jewel lee mason melody mercy north olive patience
pearl post read rule sage self share skip star stock tanner temple tucker turner union value vance
""".split())
# So common that even with a capital ("Do not", "To whom") they need more to count as a name.
FUNCTION_WORDS = set("am an as at be by do go he if in is it me my no of on or so to up us we".split())
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


LEGAL_FORMS = {"llc", "lp", "llp", "lllp", "inc", "incorporated", "corp", "corporation", "co", "company", "ltd",
               "limited", "pllc", "pc", "pa", "the", "of", "and"}
# Common in business names, and common on tax forms. Never enough on their own to be a match.
GENERIC_WORDS = LEGAL_FORMS | set("""
associates bank business capital common development enterprises equity estate family financial first foundation
fund funds general global group holding holdings income industries international investment investments investors
management national partner partners partnership properties property real realty rental rentals residential
resources revocable irrevocable living services solutions state states stock systems tax trust united us ventures
""".split())


def entity_words(name: str) -> list[tuple[str, str]]:
    """(matching form, printed form) of each word, without LLC, Inc and the like at the end."""
    out = [(norm(t).translate(FOLD), t) for t in name.split() if norm(t)]
    while len(out) > 1 and norm(out[-1][1]) in LEGAL_FORMS:
        out.pop()
    return out


def entity_label(p: Person) -> str:
    core = [t for k, t in entity_words(p.name) if norm(t) not in LEGAL_FORMS] or [p.name]
    return " ".join(mask(t) for t in core[:2]) if p.letters else p.label


def entity_hits(row: Row, people: list[Person]):
    """Yield (word indexes, label) where a business name, or a telling part of it, is printed."""
    printed = [(i, norm(w.text).translate(FOLD), w) for i, w in enumerate(row.words) if norm(w.text)]
    for p in people:
        core = entity_words(p.name) if p.entity else []
        if not core:
            continue
        telling = {k for k, t in core if norm(t) not in GENERIC_WORDS}

        def same(word: Word, a: str, b: str) -> bool:
            return a == b or (word.ocr and len(b) >= 6 and one_edit(a, b))

        k = 0
        while k < len(printed):
            best = 0
            for j in range(len(core)):
                n = 0
                while (k + n < len(printed) and j + n < len(core)
                       and same(printed[k + n][2], printed[k + n][1], core[j + n][0])):
                    n += 1
                run = {core[j + m][0] for m in range(n)}
                whole = n == len(core)
                alone = n == 1 and run == telling and len(core[j][0]) >= 4
                if n > best and (whole or alone or (n > 1 and run & telling)):
                    best = n
            glued = "".join(c for c, _ in core)
            if not best and len(glued) >= 5 and glued in printed[k][1]:
                best = 1
            if best:
                end = k + best
                while end < len(printed) and norm(printed[end][2].text) in LEGAL_FORMS - {"the", "of", "and"}:
                    end += 1
                yield list(range(printed[k][0], printed[end - 1][0] + 1)), entity_label(p)
                k = end
            else:
                k += 1


def tells(key: str) -> bool:
    """Is this part of a name more than an initial? One Chinese character is a whole name."""
    return len(key) > 1 or key >= "\u2e80"


def name_hits(row: Row, people: list[Person]):
    """Yield (word indexes, label) for each printed name or part of a name."""
    firsts: dict[str, set[int]] = {}
    others: dict[str, set[int]] = {}
    shown: dict[str, str] = {}
    initials: set[str] = set()
    fulls: dict[str, tuple[int, list[str]]] = {}
    joined: dict[str, tuple[int, list[str]]] = {}
    for n, p in enumerate(people):
        if p.entity:
            continue
        printed = [t for t in p.name.replace(",", " ").split() if norm(t) and norm(t) not in SUFFIXES]
        toks = [norm(t) for t in printed]
        if not toks:
            continue
        if len(toks) > 1:
            for t in (toks[0] + toks[-1], toks[-1] + toks[0], "".join(toks)):
                fulls[t] = (n, [mask(printed[0]), mask(printed[-1])])
            for t in (toks[0][0] + toks[-1], toks[-1] + toks[0][0]):  # JSmith, SmithJ
                if len(toks[-1]) > 2:
                    joined[t] = (n, [mask(printed[-1])])
        initials |= {t[0] for t in toks}
        for i, (t, text) in enumerate(zip(toks, printed)):
            # Either half of a double name can be printed alone.
            halves = [h for h in re.split(r"[-\u2010-\u2015]", text) if len(norm(h)) > 1]
            for key, part in [(t, text), *((norm(h), h) for h in halves if len(halves) > 1)]:
                if tells(key):
                    (others if i else firsts).setdefault(key, set()).add(n)
                    shown.setdefault(key, mask(part))

    def lookup(w: Word, table: dict[str, set[int]]) -> dict[str, set[int]]:
        """Which listed names this word contains, and whose they are."""
        if MASKED.fullmatch(w.text.strip(",.")):
            return {}
        # Scripts without capital letters, such as Chinese, count as capitalised.
        capital = any(c.isupper() for c in w.text) or not any(c.islower() for c in w.text)
        usable = {t: who for t, who in table.items()
                  if (capital or t not in COMMON_NAMES) and t not in FUNCTION_WORDS}
        whole = norm(w.text)
        if whole in usable:
            return {whole: usable[whole]}
        hit = {x: usable[x] for x in map(norm, re.split(r"[\W\d_]+", w.text)) if x in usable}
        if not hit:  # inside a longer word, a user name or a web address
            least = 4 if re.search(r"@|www\.|\.(?:com|net|org|us|biz|info)\b", w.text, re.I) else 6
            hit = {t: who for t, who in usable.items() if len(t) >= least and t not in COMMON_NAMES and t in whole}
        if not hit and w.ocr:
            hit = {t: who for t, who in usable.items() if len(t) >= 6 and one_edit(t, whole)}
        return hit

    # A name printed one letter per box: O K O N K W O
    run: list[int] = []
    for i, w in enumerate([*row.words, None]):
        letter = norm(w.text) if w else ""
        if len(letter) == 1 and letter.isalpha():
            run.append(i)
            continue
        if len(run) >= 3:
            text = "".join(norm(row.words[k].text) for k in run)
            for table in (firsts, others):
                for t, who in table.items():
                    if len(t) > 2 and t in text:
                        lab = {shown[t] if people[n].letters else people[n].label for n in who}
                        yield list(run), lab.pop() if len(lab) == 1 else "[NAME]"
        run = []

    group: list[int] = []
    first: set[int] = set()
    last: set[int] = set()
    masks: list[str] = []

    def label() -> str:
        pool = (first & last) or first or last
        if any(people[n].letters for n in pool):
            return " ".join(dict.fromkeys(masks))
        labels = {people[n].label for n in pool}
        return labels.pop() if len(labels) == 1 else "[NAME]"

    def beside(i: int, k: int) -> bool:
        a, b = row.words[min(i, k)], row.words[max(i, k)]
        return b.x0 - a.x1 < 2 * max(a.h, b.h)

    def weak(i: int) -> dict[str, set[int]]:
        """An everyday word that is also a listed name: does its surrounding make it one?"""
        t = norm(row.words[i].text)
        who = firsts.get(t, set()) | others.get(t, set())
        if not who or MASKED.fullmatch(row.words[i].text.strip(",.")):
            return {}
        sides = [k for k in (i - 1, i + 1) if 0 <= k < len(row.words) and beside(i, k)]
        for k in sides:  # next to another part of the same person's name
            u = norm(row.words[k].text)
            if u != t and who & (firsts.get(u, set()) | others.get(u, set())):
                return {t: who}
        # capitalised in the middle of a sentence, as in "paid to An today"
        before = row.words[i - 1].text if i else ""
        if row.words[i].text[:1].isupper() and before[:1].islower() and before[-1:].isalpha():
            return {t: who}
        # alone in its own box, as in "First name | Last name"
        alone = not sides and any(c.isupper() for c in row.words[i].text)
        return {t: who} if alone else {}

    for i, w in enumerate(row.words):
        f, o = lookup(w, firsts), lookup(w, others)
        if not (f or o) and (hit := weak(i)):
            f, o = {t: w for t, w in hit.items() if t in firsts}, {t: w for t, w in hit.items() if t not in firsts}
        glued = None
        if not (f or o):
            whole = norm(w.text)
            glued = next((v for t, v in fulls.items() if t in whole), None) or next(
                (joined[x] for x in map(norm, re.split(r"[\W\d_]+", w.text)) if x in joined), None)
        near = group and w.x0 - row.words[group[-1]].x1 < 2 * w.h
        if f or o or glued:
            if group and not near:
                yield group, label()
                group, first, last, masks = [], set(), set(), []
            group.append(i)
            first |= set().union(*f.values(), {glued[0]} if glued else set())
            last |= set().union(*o.values())
            masks += glued[1] if glued else [shown[t] for t in dict.fromkeys([*f, *o])]
        elif near and (norm(w.text) in firsts.keys() | others.keys()
                       or len(norm(w.text)) == 1 and norm(w.text) in initials):
            group.append(i)
        elif group:
            yield group, label()
            group, first, last, masks = [], set(), set(), []
    if group:
        yield group, label()


CHECK_BOX_WORDS = {"single", "married", "rollover", "qcd", "pso"}


def boxed_noise(row: Row) -> list[list[int]]:
    """Digits printed one per box, which OCR on a poor scan returns as "[4]4]1[7|"."""
    groups: list[list[int]] = []
    for i, w in enumerate(row.words):
        marks = len(re.findall(r"[|\[\]{}]", w.text))
        if not w.ocr or not marks:
            continue
        if groups and i - groups[-1][-1] <= 2 and w.x0 - row.words[groups[-1][-1]].x1 < 4 * w.h:
            groups[-1] = list(range(groups[-1][0], i + 1))
        else:
            groups.append([i])
    out = []
    for g in groups:
        text = "".join(row.words[i].text for i in g)
        digits = len(re.findall(r"\d", text))
        # Check boxes on Form 1040 look alike: "[1 Single []". Only these exact words count, because
        # boxed digits are also read as letters: "(o[2]1 [oo Jofo[2]1".
        words = {t.lower() for i in g for t in re.findall(r"[A-Za-z]+", row.words[i].text)}
        if len(re.findall(r"[|\[\]{}]", text)) >= 3 and digits and not (digits < 4 and words & CHECK_BOX_WORDS):
            out.append(g)
    return out


def wrapped(rows: list[Row], text: list[str]):
    """Find words of the list that run on from the end of one line to the start of the next.
    Yields the places as {row: word indexes}."""
    def cell_ends(row: Row, i: int) -> bool:
        return i + 1 == len(row.words) or row.words[i + 1].x0 - row.words[i].x1 > 1.8 * row.words[i].h

    def follow(r: int, i: int, t: int) -> dict[int, list[int]] | None:
        row, own = rows[r], []
        while i < len(row.words):
            word = norm(row.words[i].text).translate(FOLD)
            if word and word != text[t]:
                return None
            own.append(i)
            t += bool(word)
            if t == len(text):
                return {r: own}
            if cell_ends(row, i):
                break
            i += 1
        last = row.words[own[-1]]
        for k in range(r + 1, min(r + 4, len(rows))):
            if rows[k].y0 - row.y1 > 1.5 * last.h:
                break
            for j, w in enumerate(rows[k].words):
                if w.x0 < last.x1 and norm(w.text) and (j == 0 or cell_ends(rows[k], j - 1)):
                    if rest := follow(k, j, t):
                        return {r: own} | rest
        return None

    if len(text) > 1:
        for r, row in enumerate(rows):
            for i, w in enumerate(row.words):
                if norm(w.text).translate(FOLD) == text[0] and (found := follow(r, i, 0)) and len(found) > 1:
                    yield found


LEFT_EDGE = re.compile(r"^(?:[|_!Il]+(?=-?\d)|[|_!]+(?=\w))")
RIGHT_EDGE = re.compile(r"(?:(?<=\d)[|_!Il]+|(?<=\w)[|_!]+)$")


def detect(words: list[Word], profile: Profile, **how) -> list[Finding]:
    """Find everything to hide, see `find_private`.

    In a scan, the edge of a box beside a number looks like a 1, and a 1 looks like an edge:
    "123-45-6789|", "123-45-678|". Nobody can tell which it was, so words with such a mark are
    read both ways, and hidden if either way is private.
    """
    lefts = [w for w in words if w.ocr and LEFT_EDGE.search(w.text)]
    rights = [w for w in words if w.ocr and RIGHT_EDGE.search(w.text)]

    def read(left: int | None, right: int | None) -> list[Word]:
        """The words with that many 1s for the marks at each end. None leaves them as they are."""
        out = []
        for w in words:
            text = w.text
            if w.ocr and left is not None:
                text = LEFT_EDGE.sub(lambda m: "1" * min(left, len(m[0])), text)
            if w.ocr and right is not None:
                text = RIGHT_EDGE.sub(lambda m: "1" * min(right, len(m[0])), text)
            out.append(w if text == w.text else replace(w, text=text))
        return out

    if not lefts and not rights:
        return find_private(words, profile, **how)
    ones = (0, None, 1, 2, 3)
    # Do the two ends of one number have marks? It can be several words: "|23 45 6789|".
    both = any(abs(a.y0 - b.y0) < a.h and -1 < b.x0 - a.x0 < 12 * a.h for a in lefts for b in rights)
    ways = [(a, b) for a in ones for b in ones] if both else [(a, a) for a in ones]
    out = find_private(read(*ways[0]), profile, **how)
    for left, right in ways[1:]:
        for f in find_private(read(left, right), profile, **how):
            same = [g for g in out if any(a.intersects(b) for a in f.rects for b in g.rects)]
            for g in same:
                g.also.add(f.value)
            if not all(any((a & b).get_area() > 0.9 * a.get_area() for g in same for b in g.rects) for a in f.rects):
                out.append(f)
    return out


def find_private(words: list[Word], profile: Profile, *, seeds: dict[str, str] | None = None,
                 keep: frozenset[str] | set[str] = frozenset(), ssn: str = "last4",
                 adjacent: bool = True) -> list[Finding]:
    """Find everything to hide. `seeds` maps long numbers found elsewhere to their kind.

    `adjacent=False` skips rules that rely on a printed label nearby; it is used
    to re-check pages whose values have already been painted over.
    """
    rows = make_rows(words)
    claimed: set[tuple[int, int]] = set()
    out: list[Finding] = []

    def add(kind: str, r: int, idx: list[int], secret: str = "", label: str = "", learn: bool = True):
        idx = [i for i in idx if (r, i) not in claimed]
        if kind in keep or not idx:
            return
        claimed.update((r, i) for i in idx)
        rects: list[pymupdf.Rect] = []
        for i in idx:
            w = rows[r].words[i]
            if rects and w.x0 - rects[-1].x1 < 2.5 * w.h:
                rects[-1] |= w.rect
            else:
                rects.append(w.rect)
        digits = re.sub(r"\D", "", secret)
        if kind == "ssn":
            label = f"XXX-XX-{digits[-4:]}" if ssn == "last4" and len(digits) == 9 else "[SSN]"
        elif kind == "zip4":
            label = digits[:5]
        out.append(Finding(kind, label or GENERIC[kind], rects, digits,
                           " ".join(rows[r].words[i].text for i in idx), norm(secret).translate(FOLD) if learn else ""))

    def labelled(r: int, idx: list[int], context: re.Pattern, column: bool = True) -> tuple | None:
        """Where the nearest label matching `context` is, beside these words or above them in
        their column. A larger answer is nearer."""
        x = rows[r].words[idx[0]].x0
        before = rows[r].words[idx[0] - 1] if idx[0] else None
        if column and before and x - before.x1 < 1.8 * before.h and re.search(r"[A-Za-z]{2}", before.text):
            return None  # it has a label of its own, so it is not part of a column
        for k in range(r, -1, -1):
            if not column and rows[r].y0 - rows[k].y1 > 20:
                break
            near = None
            for m in context.finditer(rows[k].text):
                own = rows[k].span(*m.span())
                x0, x1 = rows[k].words[own[0]].x0, rows[k].words[own[-1]].x1
                if (k == r and x0 <= x) or (k < r and x0 - 60 <= x <= x1 + 40):
                    near = (k, x0)
            if near:
                return near
        return None

    def number_kind(r: int, idx: list[int], text: str) -> str:
        """What a nine-digit number is: the nearest label decides, so that a routing number
        below an SSN is not shown with its last four digits."""
        if len(re.sub(r"\D", "", text)) == 9:
            kept = None
            for column in (False, True):
                near = {kind: at for kind, context in (("account", ACCOUNT_CONTEXT), ("ssn", SSN_CONTEXT), ("ein", EIN_CONTEXT))
                        if (at := labelled(r, idx, context, column))}
                hide = {kind: at for kind, at in near.items() if kind not in keep}
                if hide:
                    return max(hide, key=hide.get)
                kept = kept or (max(near, key=near.get) if near else None)
            if kept:  # only labels of a kind that was chosen to stay visible
                return kept
        elif "account" not in keep and labelled(r, idx, ACCOUNT_CONTEXT, False):
            return "account"
        return "number"

    def split(text: str) -> list[str]:
        return [n for t in text.split() if (n := norm(t).translate(FOLD))]

    for lit in profile.literals:
        for found in wrapped(rows, split(lit)):
            for r, idx in found.items():
                add("custom", r, idx)
    for p in profile.people:
        label = entity_label(p) if p.entity else p.label
        for found in wrapped(rows, [k for k, _ in entity_words(p.name)] if p.entity else split(p.name)):
            for r, idx in found.items():
                own = " ".join(mask(rows[r].words[i].text) for i in idx if norm(rows[r].words[i].text))
                add("name", r, idx, label=label if p.entity or not p.letters else own)

    # A listed "Acme Widgets Inc" is also printed as "Acme Widgets".
    firms = [Person(lit, GENERIC["custom"], False, True) for lit in profile.literals
             if not any(c.isdigit() for c in lit) and len(lit.split()) > 1
             and all(t[:1].isupper() or t in {"of", "and", "the", "&", "for"} for t in lit.split())]
    for r, row in enumerate(rows):
        for idx, label in entity_hits(row, firms):
            add("custom", r, idx, label=label)
        for lit in profile.literals:
            loose = sum(c.isdigit() for c in lit) >= 5
            n = norm(lit).translate(FOLD)
            for m in re.finditer(re.escape(n), row.norm) if n else ():
                if loose or (m.start() in row.norm_starts and m.end() in row.norm_ends):
                    street = "address" not in keep and re.match(r"\d+[A-Z]? +[A-Za-z0-9]", lit)
                    add("address" if street else "custom", r, sorted(set(row.norm_owner[m.start():m.end()])))
        for s, kind in (seeds or {}).items():
            if len(s) < 8:  # short: only as a whole word, so the amount 5,550,199 is not account 5550199
                for idx, tok in (*row.tokens(), *row.grouped()):
                    if "," not in tok and not re.search(r"\d\.\d\d?$", tok) and norm(tok).translate(FOLD) == s:
                        add(kind, r, idx, s)
                continue
            for m in re.finditer(re.escape(s), row.norm):
                add(kind, r, sorted(set(row.norm_owner[m.start():m.end()])), s)
        for kind, pat in PATTERNS:
            start = 0
            while m := pat.search(row.text, start) if kind != "email" or "@" in row.text else None:
                start = m.end()
                idx = row.span(*m.span())
                middle = set(re.findall(r"[a-z]+", m[0].lower())[:-1])
                if pat in (STREET, STREET_LOWER) and (middle & NOT_STREET or middle and middle <= SMALL_WORDS):
                    start = m.start() + 1  # form text; a real street may still follow
                    continue
                if pat is CARD and "-" not in m[0] and not is_card(m[0]):
                    continue
                # Separate columns, or a line number and an amount, are not one identifier.
                if kind == "ssn" and "  " in m[0] and not labelled(r, idx, SSN_CONTEXT):
                    continue
                if kind == "ein" and "-" not in m[0] and not labelled(r, idx, EIN_CONTEXT):
                    continue
                # An account number can be written like a ZIP+4 or an SSN, which would show part of it.
                sort = number_kind(r, idx, m[0]) if kind in {"number", "zip4", "ssn"} else kind
                if kind == "ssn" and (sort != "account" or "account" in keep):
                    sort = "ssn"
                elif kind == "zip4" and (sort == "number" or sort in keep):
                    sort = "zip4"  # not labelled as anything else
                add(sort, r, idx, m[0])
        for idx, tok in row.tokens():
            if len(idx) >= 7:  # one digit per box
                # Dependents' SSNs stand side by side on Form 1040, with no gap between them.
                several = len(idx) > 9 and len(idx) % 9 == 0 and len(tok) == len(idx) and labelled(r, idx, SSN_CONTEXT, False)
                for k in range(0, len(idx), 9 if several else len(idx)):
                    part = slice(k, k + 9) if several else slice(None)
                    add("ssn" if several else number_kind(r, idx, tok), r, idx[part], tok[part])
        for idx in boxed_noise(row):
            add("number", r, idx)
        # Businesses first: "Okonkwo Holdings" is one name, not a person's surname.
        for idx, label in [*entity_hits(row, profile.people), *name_hits(row, profile.people)]:
            add("name", r, idx, label=label)

    # Split over two lines with a hyphen: "123-45-" / "6789", "Okon-" / "kwo"
    parts = {norm(t) for p in profile.people if not p.entity for t in p.name.split() if len(norm(t)) > 3}
    for r, (row, following) in enumerate(zip(rows, rows[1:])):
        if following.y0 - row.y1 > 1.2 * row.words[0].h:
            continue
        for i, a in enumerate(row.words):
            for j, b in enumerate(following.words):
                x, y = clean(a), clean(b)
                if not (x.endswith("-") or y.startswith("-")) or b.x0 > a.x0:
                    continue
                whole = re.search(r"(?<!\d)\d{3}-?\d{2}-?\d{4}(?!\d)", x + y)
                if whole and "-" in whole[0]:
                    add("ssn", r, [i], whole[0])
                    add("ssn", r + 1, [j], whole[0])
                elif norm(a.text + b.text) in parts:
                    add("name", r, [i], label="[NAME]")
                    add("name", r + 1, [j], label="[NAME]")

    if not adjacent:
        return out

    found = [False]  # whether the row just looked at held a value

    def column_below(r: int, own: list[int]):
        """The label's own row, then the rows below it for as long as they hold values."""
        found[0] = False
        yield r
        if found[0]:
            return
        bottom, started, misses = rows[r].y1, False, 0
        for k in range(r + 1, len(rows)):
            if rows[k].y0 - bottom > 20 or misses > 1:
                return
            found[0] = False
            yield k
            if found[0]:
                bottom, started, misses = rows[k].y1, True, 0
            elif started:
                misses += 1

    def neighbour(row: Row, i: int) -> float:
        """Where the next label on this row begins; values from there on belong to it."""
        for a, b in zip(row.words[i:], row.words[i + 1:]):
            if b.x0 - a.x1 > 1.8 * max(a.h, b.h) and re.search(r"[A-Za-z]{2}", b.text) and not re.search(r"\d{3}", b.text):
                return b.x0 - 3
        return math.inf

    for r, row in enumerate(rows):
        for m in DOB_LABEL.finditer(row.text):
            own = row.span(*m.span())
            x0, x1 = row.words[own[0]].x0, row.words[own[-1]].x1
            for k in column_below(r, own):
                dates = [(rows[k].span(*d.span()), d[0]) for d in DATE.finditer(rows[k].text, m.end() if k == r else 0)]
                dates = [(idx, d) for idx, d in dates if x0 - 40 <= rows[k].words[idx[0]].x0 < x1 + (260 if k == r else 80)]
                for idx, d in dates:
                    add("dob", k, idx, d)
                found[0] = bool(dates)
        for kind, lab, val in ADJACENT:
            for m in lab.finditer(row.text):
                own = row.span(*m.span())
                x0, x1 = row.words[own[0]].x0, row.words[own[-1]].x1
                strict = kind == "account" and not NUMBER_WORD.match(row.text, m.end())
                if strict and phrase_end(row, own[-1]) != own[-1]:
                    follows = row.words[own[-1] + 1]
                    if not re.search(r"\d", follows.text):
                        continue  # "account fees 12500"
                edge = neighbour(row, own[-1])
                for k in column_below(r, own):
                    found[0] = False
                    for idx, tok in (*rows[k].grouped(), *rows[k].tokens()):
                        w = rows[k].words[idx[0]]
                        if k == r:
                            ok = x0 <= w.x0 < min(x1 + 260, edge) and not found[0]
                            if strict:
                                ok = ok and idx[0] == own[-1] + 1 and w.x0 - x1 < 1.8 * w.h
                        else:
                            ok = x0 - 40 <= w.x0 < min(x1 + 80, edge)
                        if ok and val.fullmatch(tok) and not NOT_ADJACENT.fullmatch(tok):
                            # A short plain number may equal an amount elsewhere, so it is hidden
                            # here but only searched for on other pages if the label was explicit.
                            vague = tok.isdigit() and len(tok) < (6 if strict else 8 if kind in {"id", "address"} else 0)
                            add(kind, k, idx, tok, learn=not vague)
                            found[0] = True
        for m in ADDRESS_LABEL.finditer(row.text):
            x0 = label_left(row, row.span(*m.span())[0])
            after = [k for k in range(r + 1, len(rows)) if rows[k].y0 - row.y1 <= 48]
            # Form W-2 prints "Employee's address and ZIP code" under the address instead.
            before = [k for k in range(r - 1, -1, -1) if row.y0 - rows[k].y1 <= 60]
            hit = None
            for k in [*after, *before]:
                if hit is not None and (k < r or rows[k].y0 - rows[hit].y1 > 8):
                    break
                line: list[int] = []
                for i, w in enumerate(rows[k].words):
                    if w.x0 < x0 - 30 or (line and w.x0 - rows[k].words[line[-1]].x1 > 20):
                        if len(line) == 1 and len(rows[k].words[line[0]].text) == 1:
                            line = [i]  # the row letter in a table: A, B, C
                            continue
                        if line:
                            break
                        continue
                    line.append(i)
                if len(line) > 2 and re.fullmatch(r"[A-Za-z]{1,2}", rows[k].words[line[0]].text):
                    line = line[1:]
                text = [clean(rows[k].words[i]) for i in line]
                if len(text) > 1 and re.fullmatch(r"\d+[A-Z]?", text[0]) and re.match(r"[A-Z0-9]", text[1]) \
                        and norm(text[1]) not in FORM_WORDS and not is_form_text([rows[k].words[i] for i in line]):
                    add("address", k, line)
                    hit = k
                elif hit is not None:  # one address, or a table of them
                    break
        if "signature" not in keep:
            for m in SIGNATURE_LABEL.finditer(row.text):
                own = row.span(*m.span())
                if mentions_signature(row, own):
                    continue
                first, last = row.words[own[0]], row.words[own[-1]]
                stop = next((w.x0 - 3 for w in row.words[own[-1] + 1:]
                             if norm(w.text) == "date"), last.x1 + 230)
                # "Preparer's signature" is printed at the top of its box, so little above it is signed.
                up = 4 if re.match(r"(?!signature)", m[0], re.I) else 16
                out.append(Finding("signature", GENERIC["signature"],
                                   [pymupdf.Rect(first.x0 - 2, first.y0 - up, stop, last.y1 + 24)]))
    return out


# ------------------------------------------------------------ reading pages

def find_tesseract() -> str | None:
    """Tesseract, also where installers put it without telling the system."""
    if found := shutil.which("tesseract"):
        return found
    folders = [Path(p) / "Tesseract-OCR" for v in ("ProgramFiles", "ProgramFiles(x86)") if (p := os.environ.get(v))]
    if p := os.environ.get("LOCALAPPDATA"):
        folders += [Path(p) / "Tesseract-OCR", Path(p) / "Programs" / "Tesseract-OCR"]
    folders += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    for f in folders:
        for name in ("tesseract.exe", "tesseract"):
            if (f / name).is_file():
                return str(f / name)
    return None


TESSERACT = find_tesseract()
NEED_TESSERACT = "Tesseract is needed to read pages. Install it: " + {
    "darwin": "brew install tesseract", "win32": "winget install --id UB-Mannheim.TesseractOCR",
}.get(sys.platform, "sudo apt install tesseract-ocr (or your system's package)")


def ocr(png: bytes, dpi: float = OCR_DPI) -> list[Word]:
    """Read a page image with Tesseract. Coordinates come back in points."""
    try:
        return _ocr(png, dpi)
    except subprocess.TimeoutExpired:
        raise RedactionError("a page took too long to read") from None


def _ocr(png: bytes, dpi: float) -> list[Word]:
    res = subprocess.run(
        [TESSERACT or "tesseract", "stdin", "stdout", "--dpi", str(round(dpi)), "--psm", "11", "tsv"],
        input=png, capture_output=True, timeout=300, env={**os.environ, "OMP_THREAD_LIMIT": "1"}, **NO_WINDOW)
    if res.returncode:
        raise RedactionError("Tesseract could not read a page")
    s, words = 72 / dpi, []
    for row in csv.DictReader(io.StringIO(res.stdout.decode("utf-8", "replace")),
                              delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (row["text"] or "").strip()
        if row["level"] != "5" or not text:
            continue
        x, y, w, h = (int(row[k]) * s for k in ("left", "top", "width", "height"))
        words.append(Word(x, y, x + w, y + h, text, ocr=True, conf=float(row["conf"])))
    return words


def without_lines(gray: bytes, width: int, height: int, dpi: float) -> bytes:
    """The picture with the lines of the form painted white. Tesseract often skips whatever is
    printed in a tight box. Strokes of large letters go too, so this only adds to the plain reading."""
    dark = gray.translate(bytes(v < 200 for v in range(256)))
    out = bytearray(gray)
    across = re.compile(b"\x01{%d,}" % round(18 / 72 * dpi))
    down = re.compile(b"\x01{%d,}" % round(10.5 / 72 * dpi))
    for y in range(height):
        for m in across.finditer(dark, y * width, (y + 1) * width):
            out[m.start():m.end()] = b"\xff" * (m.end() - m.start())
    for x in range(width):
        for m in down.finditer(dark[x::width]):
            out[x + m.start() * width:x + (m.end() - 1) * width + 1:width] = b"\xff" * (m.end() - m.start())
    return bytes(out)


def add_boxed(words: list[Word], boxed: list[Word]) -> list[Word]:
    """The plain reading, plus words that were only read once the lines were gone."""
    known = [w.rect for w in words if norm(w.text)]
    return words + [w for w in boxed if norm(w.text) and w.conf >= 30 and not covered(w, known)]


def readable(words: list[Word]) -> int:
    """Count real words. Upside-down text also yields "words", but with low confidence."""
    return sum(w.conf >= 80 and bool(re.fullmatch(r"[A-Za-z]{4,}[.,:]?", w.text)) for w in words)


def covered(w: Word, rects: list[pymupdf.Rect], share: float = 0.25) -> bool:
    """Is more than this share of the word inside one of the areas? (Plain numbers, because
    this runs millions of times and Rect objects are slow.)"""
    x0, y0, x1, y1 = w.x0, w.y0, w.x1, w.y1
    enough = share * (x1 - x0) * (y1 - y0)
    for r in rects:
        a, b = min(x1, r.x1) - max(x0, r.x0), min(y1, r.y1) - max(y0, r.y0)
        if a > 0 and b > 0 and a * b > enough:
            return True
    return False


@dataclass
class Reading:
    """Words read from the page in another way: turned, with pale text darkened, or along
    a slanted line. `back` turns their coordinates into page coordinates."""
    words: list[Word]
    back: pymupdf.Matrix

    def beyond(self, upright: list[Word]) -> list[Word]:
        """The words, without those a turned picture "reads" in text that is clear the right way up."""
        if not any(w.ocr for w in self.words) or (self.back.a > 0 and abs(self.back.b) < 0.01):
            return self.words
        clear = [w for w in upright if w.conf >= 60 and len(norm(w.text)) > 1]
        return [w for w in self.words
                if not covered(Word(*(w.rect * self.back), w.text), clear, 0.3)]


@dataclass
class PageState:
    native: list[Word]
    ocr: list[Word]
    findings: list[Finding] = field(default_factory=list)
    withheld: bool = False
    others: list[Reading] = field(default_factory=list)
    pictures: bool = False                                # holds a scan or picture
    visible: list[Word] = field(default_factory=list)     # what OCR reads after painting

    @property
    def rects(self) -> list[pymupdf.Rect]:
        return [r for f in self.findings for r in f.rects]

    def kept(self) -> list[Word]:
        """Words for the searchable layer: only what can be seen in the redacted picture.

        The PDF's own text is used for its exact spelling, but only where OCR reads the same
        thing. Text hidden under a black bar, or in white, must not come back.
        """
        burned = self.rects
        by_hand = [r for f in self.findings if f.by_hand for r in f.rects]
        lines: dict[int, list[Word]] = {}
        for o in self.visible:
            for y in range(int(o.y0 // 20), int(o.y1 // 20) + 1):
                lines.setdefault(y, []).append(o)

        def read(w: Word) -> str:
            """What OCR reads where this word stands."""
            near = {id(o): o for y in range(int(w.y0 // 20), int(w.y1 // 20) + 1) for o in lines.get(y, [])}
            mx, my = (w.x0 + w.x1) / 2, (w.y0 + w.y1) / 2
            here = [o for o in near.values()
                    if (o.x0 <= mx <= o.x1 and o.y0 - 2 <= my <= o.y1 + 2)
                    or (w.x0 <= (o.x0 + o.x1) / 2 <= w.x1 and w.y0 <= (o.y0 + o.y1) / 2 <= w.y1)]
            return "".join(norm(o.text) for o in sorted(here, key=lambda o: o.x0))

        def seen(w: Word) -> bool:
            # Exactly, because hidden text can differ from what is printed by a single letter.
            return bool(norm(w.text)) and norm(w.text) == read(w)

        open_words = [w for w in self.native
                      if not any(w.rect.intersects(r) for r in by_hand) and not covered(w, burned)]
        native = [w for w in open_words if seen(w)]
        base = [w.rect for w in native]
        # Where the PDF and OCR disagree about an amount, neither is trusted: it stays in the
        # picture, but a wrong figure must not be offered as text.
        base += [w.rect for w in open_words if len(norm(w.text)) > 2 and norm(w.text).isdigit() and not seen(w)]
        return native + [w for w in self.visible if not covered(w, burned) and not covered(w, base)]


def paint_black(pix: pymupdf.Pixmap, box: pymupdf.IRect):
    """Fill an area of a gray picture, a line at a time. The library's own way goes pixel by pixel."""
    dots, black = pix.samples_mv, bytes(box.width)
    for y in range(box.y0 - pix.y, box.y1 - pix.y):
        start = y * pix.stride + box.x0 - pix.x
        dots[start:start + box.width] = black


class Document:
    def __init__(self, data: bytes, password: str = ""):
        try:
            self.doc = pymupdf.open(stream=data, filetype="pdf")
            if self.doc.needs_pass and not self.doc.authenticate(password):
                raise NeedsPassword("wrong password" if password else "this PDF needs a password")
            if not len(self.doc):
                raise RedactionError("the PDF has no pages")
        except RedactionError:
            raise
        except Exception as e:
            raise RedactionError(f"not a readable PDF ({type(e).__name__})") from None
        self.doc.bake()  # turn form fields and notes into ordinary page content
        self.opened_with = data, password  # for the helpers, which open it themselves
        self.helpers: ProcessPoolExecutor | None = None
        self.readings: dict[tuple, OrderedDict] = {}  # what OCR read, so the same picture is never read twice

    @contextmanager
    def helped(self):
        """Within this, a long return has helper processes. Python uses one core at a time, so
        without them Tesseract waits for pages to be drawn and searched."""
        count = 0 if self.helpers else helper_count(len(self.doc), len(self.opened_with[0]))
        pool = None
        if count:
            try:
                pool = ProcessPoolExecutor(count, multiprocessing.get_context("spawn"), start_helping, self.opened_with)
                pool.submit(int).result()
            except (OSError, BrokenProcessPool):  # not allowed here: work without them
                if pool:
                    pool.shutdown(cancel_futures=True)
                pool = None
        if not pool:
            yield
            return
        self.helpers = pool
        try:
            yield
        except BrokenProcessPool:
            raise RedactionError("a helper program stopped before the work was done. Try again") from None
        finally:
            self.helpers = None
            pool.shutdown(cancel_futures=True)

    def ask(self, work, *args):
        """Have a helper do some work. Without helpers it is done here, when the result is asked for."""
        return self.helpers.submit(work, *args).result if self.helpers else lambda: work(*args)

    def ask_page(self, work: str, n: int, *args):
        """Like `ask`, for one of the methods below that take a page number first."""
        if self.helpers:
            return self.helpers.submit(help_with_page, work, n, self.doc[n].rotation, args).result
        done = getattr(self, work)(n, *args)
        return lambda: done

    def dpi(self, n: int, wanted: float) -> float:
        """The wanted sharpness, less for a very large page so it still fits in memory."""
        r = self.doc[n].rect
        return min(wanted, 72 * 9000 / max(r.width, r.height, 1))

    def render(self, n: int, dpi: float, rects: list[pymupdf.Rect] = (), turn: int = 0) -> pymupdf.Pixmap:
        s = self.dpi(n, dpi) / 72
        m = pymupdf.Matrix(s, s) * pymupdf.Matrix(turn)
        pix = self.doc[n].get_pixmap(matrix=m, colorspace=pymupdf.csGRAY, alpha=False)
        for r in rects:
            r = r * m
            box = pymupdf.IRect(int(r.x0 // 1) - 2, int(r.y0 // 1) - 2, int(r.x1 // 1) + 3, int(r.y1 // 1) + 3) & pix.irect
            if not box.is_empty:
                paint_black(pix, box)
        return pix

    def reading(self, kind: str, n: int, rects: list[pymupdf.Rect] = ()):
        """A job for the pool that reads page n with these areas painted black: `kind` is "plain",
        "no lines" or "views". The page, how it is turned and the areas decide the picture, so with
        the same ones the last reading is used again and nothing is drawn."""
        known = self.readings.setdefault((kind, n), OrderedDict())
        key = self.doc[n].rotation, frozenset((r.x0, r.y0, r.x1, r.y1) for r in rects)
        if key in known:
            known.move_to_end(key)
            words = known[key]
            return lambda: list(words)
        picture = self.ask_page({"plain": "png", "no lines": "png_without_lines", "views": "other_views"}[kind], n, rects)

        def read():
            words = read_views(picture()) if kind == "views" else ocr(*picture())
            known[key] = words
            while len(known) > MAX_ROUNDS + 2:  # the page as it was, and one for each round of checking
                known.popitem(last=False)
            return list(words)
        return read

    def png(self, n: int, rects: list[pymupdf.Rect] = ()) -> tuple[bytes, float]:
        return self.render(n, OCR_DPI, rects).tobytes("png"), self.dpi(n, OCR_DPI)

    def png_without_lines(self, n: int, rects: list[pymupdf.Rect] = ()) -> tuple[bytes, float]:
        pix = self.render(n, OCR_DPI, rects)
        plain = without_lines(pix.samples, pix.width, pix.height, self.dpi(n, OCR_DPI))
        return pymupdf.Pixmap(pymupdf.csGRAY, pix.width, pix.height, plain, False).tobytes("png"), self.dpi(n, OCR_DPI)

    def jpeg(self, n: int, rects: list[pymupdf.Rect]) -> bytes:
        """The page as it goes into the redacted PDF."""
        return self.render(n, OUT_DPI, rects).tobytes("jpeg", jpg_quality=80)

    def screen(self, n: int, dpi: float, quality: int) -> bytes:
        """The page in color, to show in the window."""
        pix = self.doc[n].get_pixmap(dpi=round(self.dpi(n, dpi)), alpha=False)
        return pix.tobytes("jpeg", jpg_quality=quality)

    def other_views(self, n: int, rects: list[pymupdf.Rect] = ()) -> list[tuple[bytes, float, pymupdf.Matrix]]:
        """Pictures of the page for text the plain one misses: pale, sideways or upside down."""
        dpi = self.dpi(n, OCR_DPI)
        views = []
        for turn in (0, 90, 180, 270):
            pix = self.render(n, OCR_DPI, rects, turn)
            if not turn:
                darker = bytes(0 if v < 225 else 255 for v in range(256))
                pix = pymupdf.Pixmap(pymupdf.csGRAY, pix.width, pix.height, pix.samples.translate(darker), False)
            # points in the picture -> pixels -> the turned page -> the page
            back = (pymupdf.Matrix(dpi / 72, dpi / 72) * pymupdf.Matrix(1, 0, 0, 1, pix.x, pix.y)
                    * ~(pymupdf.Matrix(dpi / 72, dpi / 72) * pymupdf.Matrix(turn)))
            views.append((pix.tobytes("png"), dpi, back))
        return views

    def slanted_text(self, n: int) -> list[Reading]:
        """Typed text that does not run left to right, read along its own direction."""
        page = self.doc[n]
        by_angle: dict[int, list[Word]] = {}
        for block in page.get_text("rawdict", clip=pymupdf.INFINITE_RECT())["blocks"]:
            for line in block.get("lines", []):
                turn = page.rotation_matrix
                dx, dy = line["dir"]
                dx, dy = dx * turn.a + dy * turn.c, dx * turn.b + dy * turn.d
                angle = round(math.degrees(math.atan2(dy, dx)))
                if abs(angle) < 3:
                    continue
                level = pymupdf.Matrix(1, 1) * pymupdf.Matrix(math.cos(math.radians(angle)), -math.sin(math.radians(angle)),
                                                              math.sin(math.radians(angle)), math.cos(math.radians(angle)), 0, 0)
                word: list[tuple[float, float, float, str]] = []

                def finish():
                    if word:
                        size = max(z for _, _, z, _ in word)
                        y = word[0][1]
                        by_angle.setdefault(angle, []).append(
                            Word(word[0][0], y - 0.8 * size, word[-1][0] + 0.6 * size, y + 0.2 * size,
                                 "".join(c for *_, c in word)))
                        word.clear()

                for span in line["spans"]:
                    for ch in span["chars"]:
                        at = pymupdf.Point(ch["origin"]) * page.rotation_matrix * level
                        if ch["c"].isspace():
                            finish()
                        else:
                            word.append((at.x, at.y, span["size"], ch["c"]))
                finish()
        out = []
        for angle, words in by_angle.items():
            rad = math.radians(angle)
            out.append(Reading(words, pymupdf.Matrix(math.cos(rad), math.sin(rad), -math.sin(rad), math.cos(rad), 0, 0)))
        return out

    def has_pictures(self, n: int) -> bool:
        """Is anything here that could hold words the PDF does not know as text? That is any
        image bigger than a check mark, and drawings with enough curves to be letters."""
        page = self.doc[n]
        images = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
        if any(min(r.width, r.height) > 6 for r in images) or sum(abs(r.get_area()) for r in images) > 200:
            return True  # the total also catches a picture cut into thin strips
        return sum(item[0] == "c" for d in page.get_cdrawings() for item in d["items"]) > 60

    def native_words(self, n: int) -> list[Word]:
        page = self.doc[n]
        words = []
        for x0, y0, x1, y1, text, *_ in page.get_text("words", clip=pymupdf.INFINITE_RECT()):
            r = pymupdf.Rect(x0, y0, x1, y1) * page.rotation_matrix
            words.append(Word(r.x0, r.y0, r.x1, r.y1, text))
        return words

    def read_page(self, n: int, first: list[Word], going=lambda: None) -> PageState:
        """Take a page's OCR words; if it looks sideways, turn it upright first. `going` may raise, to stop."""
        going()
        page, best = self.doc[n], first
        if readable(first) < 20:
            start, turn = page.rotation, 0
            for deg in (90, 180, 270):
                going()
                page.set_rotation((start + deg) % 360)
                words = self.reading("plain", n)()
                if readable(words) > 1.5 * readable(best) + 3:
                    best, turn = words, deg
            page.set_rotation((start + turn) % 360)
        state = PageState(self.native_words(n), best)
        state.others = self.slanted_text(n)
        state.pictures = self.has_pictures(n) or len(state.native) < 20
        if readable(best) + readable(state.native) < 5:
            # Almost no words. Unless the page is blank, or what is on it was read clearly, hide it all.
            pix = self.render(n, 72)
            zoom = pymupdf.Matrix(pix.width / page.rect.width, pix.height / page.rect.height)
            for w in best:
                size = (w.x1 - w.x0) / max(w.h, 1) / max(len(w.text), 1)  # width of a letter, for its height
                if w.conf >= 80 and len(norm(w.text)) > 1 and w.h < 40 and 0.2 < size < 1.5:
                    pix.set_rect((w.rect * zoom + (-2, -2, 2, 2)).irect & pix.irect, (255,) * pix.n)
            state.withheld = sum(pix.samples.count(bytes([v])) for v in range(225)) > 40
        return state


# ------------------------------------------------- drafting the private list

ROLES = ["Taxpayer", "Spouse", "Dependent", "Preparer", "Person", "Business"]
FIRST_NAME = re.compile(r"(?:if (?:a )?joint return\W+)?(your |spouse\W{0,2}s )?first name(?: and (?:middle )?initial)?", re.I)
LAST_NAME = re.compile(r"last name", re.I)
# "'s name", with one space: two spaces mean the next box on the form, not the same label.
OWN_NAME = r"(?:[^\w\s]? ?s|[^\w\s])?[^\w\s]? name\b"
PERSON_LABEL = re.compile(
    r"\bname\(?s?\)? (?:as )?shown on\b|\bname and title of fiduciary\b|\bname of (?:proprietor|taxpayer|person|fiduciary|pr\b|"
    r"(?:the )?designated individual)|(?<!['\u2019]s )(?<!s )\bname, address"
    r"|(?<!change in )\b(recipient|employee|spouse|borrower|partner|shareholder|proprietor|preparer|taxpayer|beneficiary|"
    r"student|payee|participant|fiduciary)" + OWN_NAME, re.I)
ORG_LABEL = re.compile(
    r"\b(?:employer|payer|lender|firm|filer|trustee|creditor|issuer)" + OWN_NAME + r"|\bbusiness name\b", re.I)
# The business or trust a return or K-1 is about. Usually the user's own, so hidden by default.
ENTITY_LABEL = re.compile(
    r"(?<!change in )\b(?:partnership|corporation|estate|trust|organization)" + OWN_NAME +
    r"|\bbusiness name(?=\W+if no\b)|\bname of (?:the )?(?:partnership|s? ?corporation|estate or trust|trust|organization)\b", re.I)
# Column headings with several names listed below them.
TABLE_LABEL = re.compile(r"\bname of (?:individual|officer|entity|partner|shareholder|beneficiary)\b|\(a\) name\b", re.I)
# The large form number is often misread in a scan, so the title and web address count too.
BUSINESS_RETURN = re.compile(r"\b(?:Form ?)?(?:1065|1120|1120-?S|1041)\b|return of partnership income|"
                             r"corporation income tax return|tax return for (?:an s corp|estates)", re.I)
BUSINESS_WORDS = LEGAL_FORMS - {"the", "of", "and", "co", "pa", "limited"} | {
    "trust", "partnership", "partners", "holdings", "foundation", "fund", "associates", "enterprises",
    "properties", "ventures", "investments", "group"}
# Words printed on forms that can never be part of a person's name here.
FORM_WORDS = set("""
address amount and apt box check city code copy country date dependent dependents ein employee employer
federal first foreign form from here if income initial instructions last more name names number occupation
of on or payer post preparer province recipient return see shown social security signature ssn state street
tax than the this to town trust united wages your zip relationship daughter son spouse
phone identifying partner partners partnership shareholder beneficiary officer entity individual fiduciary
percent percentage time devoted stock owned line schedule part item instructions corporation representative
""".split())
# Form words that are also surnames, accepted after a first name in a box for a name: "Mary Street"
SURNAMES = {"street", "town", "post", "son", "to", "or", "stock", "here", "line", "part", "case", "trust"}
# Headings of statements and worksheets. Words that are also surnames, such as Price, Gross or Key, are
# left out, and one of these words alone never rules out a name: "Royalty Jones".
HEADING_WORDS = set("""
accelerated account accounts accrual accrued accumulated active activities activity additional additions adjusted
adjustment adjustments allocable allocated allocation allowable allowed alternative amortization amounts analysis
annual applicable asset assets at-risk attach attached attachment balance balances basis before beginning books
bulletin business businesses calculation campaign capital carried carryback carryforward carryforwards carryover
carryovers category caution charitable column combine combined complete computation contributed contribution
contributions costs credits cumulative debts decrease decreases deductible deduction deductions deferred deficit
depletion depreciation description detail details disallowed disposed disposition dispositions distribution
distributions distributive dividend dividends domestic during earned earnings election eligible ending enter
estimated excess exclusion exempt expense expenses explanation filing financial fiscal guaranteed holding
identification increase increases information intangible interest internal inventory investment investments
itemized liabilities liability limitation limitations limited loans loss losses material maximum method minimum
miscellaneous nonbusiness nondeductible nonpassive nonqualified nonrecourse not notes official only operating
operations ordinary other owned ownership owe paid participation partial passive payable payment payments personal
portfolio practitioner proceeds production profit profits property proprietorship qualified quarter rata ratable
realized receivable recognized reconciliation recourse reduction reimbursed related remaining rental rentals
reported required research reserved responsibilities retained returns revenue royalties royalty schedules section
sections securities separately sequence service services short-term long-term statement statements status
subchapter subtotal summary supplemental suspended tangible tax-exempt taxable taxes taxpayer total totals trade
transaction transactions type types unadjusted unallowed undistributed unrealized unrecaptured unreimbursed
unrelated unused vehicle was were withheld withholding worksheet worksheets year years yes
class estate item items net real
""".split())
TITLES = {"trustee", "executor", "executrix", "administrator", "fiduciary", "president", "secretary", "treasurer",
          "owner", "manager", "member", "cpa", "esq", "ea", "ceo", "cfo", "director"}
PARTICLES = {"de", "la", "del", "der", "den", "van", "von", "da", "dos", "di", "bin", "al", "el", "y"}


@dataclass
class Draft:
    people: list[tuple[str, str]] = field(default_factory=list)  # (role, name)
    streets: list[str] = field(default_factory=list)
    orgs: list[str] = field(default_factory=list)      # suggested only, stay visible
    numbers: dict[str, str] = field(default_factory=dict)  # digits -> kind
    doubts: list[tuple[int, str]] = field(default_factory=list)  # page index and a "heading" that may be a name
    found: list[tuple[int, Finding]] = field(default_factory=list)  # page index and what its own shape or label gives away


def heading_word(token: str) -> bool:
    if token.lower() in HEADING_WORDS:
        return True
    # Some programs print headings with the spaces lost: "TypeNot"
    parts = re.findall(r"[A-Z][a-z]+", token)
    return len(parts) > 1 and "".join(parts) == token and all(p.lower() in HEADING_WORDS for p in parts)


def is_heading(tokens: list[str]) -> bool:
    """Mostly words from headings, such as "Passive Activity Type"."""
    real = [t for t in tokens if len(t) > 1]
    return 2 * sum(map(heading_word, real)) > len(real)


def typed_small(words: list[Word]) -> bool:
    """A name typed without capitals, "marisol okonkwo", rather than words of the form."""
    toks = []
    for w in words:
        t = w.text.strip("|[](){}:;,.*_\u2014-")
        if any(c.isdigit() for c in t):
            break
        if t:
            toks.append(t)
    return (0 < len(toks) <= 4 and any(t[:1].islower() for t in toks) and any(len(t) > 2 for t in toks)
            and all(re.fullmatch(r"[^\W\d_]+(?:['\u2019-][^\W\d_]+)*", t) and (len(t) != 2 or t.lower() in PARTICLES)
                    and t.lower() not in FORM_WORDS | FUNCTION_WORDS and not heading_word(t) for t in toks))


def person_name(words: list[Word], labelled: bool = False, named: bool = False) -> str | None:
    """The words as a person's name, or None if they do not look like one. `labelled` means they
    stand in a box for a first or last name, where a heading is not expected, and `named` that
    they stand in a box for a whole name."""
    toks, cut, small = [], False, (labelled or named) and typed_small(words)
    for n, w in enumerate(words):
        t = w.text.strip("|[](){}:;,.*_\u2014-")
        if toks and t.lower() in TITLES:
            break
        if len(t) > 1 and any(c.isdigit() for c in t):
            break  # an SSN or amount: the name has ended
        surname = ((labelled or named) and t.lower() in SURNAMES and t[:1].isupper()
                   and any(len(x) > 1 and not heading_word(x) for x in toks)
                   and not any(x.text.lower().strip(",.") in FORM_WORDS for x in words[n + 1:]))
        if t.lower() in FORM_WORDS and not surname:
            if toks and heading_word(toks[-1]) and sum(len(x) > 1 and not heading_word(x) for x in toks) > 1:
                cut = True  # "Marisol Okonkwo Total Income": the next column after a complete name
                break
            return None
        if t.lower() in PARTICLES or ((not t[:1].islower() or small) and re.fullmatch(r"[^\W\d_][^\W\d_'\u2019.-]*(?:['\u2019.-][^\W\d_]+)*", t)):
            toks.append(t)
    if not labelled:
        # Several heading words after a name that is already complete are the next column.
        end = len(toks)
        while end and heading_word(toks[end - 1]):
            end -= 1
        if len(toks) - end > (0 if cut else 1) and sum(len(t) > 1 for t in toks[:end]) > 1:
            toks = toks[:end]
        # In a box for a name, one ordinary word is enough to make it a name.
        if is_heading(toks) and not (named and any(len(t) > 1 and not heading_word(t) for t in toks)):
            return None
    return " ".join(toks) if any(len(t) > 1 for t in toks) and len(toks) <= 6 else None


def split_couple(words: list[Word]) -> list[str]:
    """'Ann & Bo Smith' is two people who share the last name."""
    parts: list[list[Word]] = [[]]
    for w in words:
        if w.text.lower() in {"&", "and"}:
            parts.append([])
        else:
            parts[-1].append(w)
    names = [n for n in (person_name(p, named=True) for p in parts) if n]
    if len(names) > 1:
        last = names[-1].split()[-1]
        names = [n if len([t for t in n.split() if len(t) > 1]) > 1 else f"{n} {last}" for n in names]
    return names


def looks_like_business(text: str) -> bool:
    toks = [norm(t) for t in text.split()]
    return len(toks) > 1 and any(t in BUSINESS_WORDS for t in toks)


def is_form_text(words: list[Word]) -> bool:
    """A label running on to its next line, rather than something filled in."""
    text = " ".join(w.text for w in words)
    lower = sum(w.text[:1].islower() for w in words)
    return 2 * lower >= len(words) or bool(
        re.search(r"\b(?:ZIP|telephone|foreign|address|number|instructions|see|code)\b", text, re.I))


def label_gap(a: Word, b: Word) -> bool:
    """Do two words belong to different labels? On IRS forms neighbouring boxes start only
    about 6 points apart, while words in a label are 2 or 3 apart. OCR often reads the line
    between two boxes as "|"."""
    room = 8 if a.text.endswith((".", ",")) else 4.2  # scans leave more space after a period
    return a.text.endswith("|") or b.text.startswith("|") or b.x0 - a.x1 > max(room, 0.4 * max(a.h, b.h))


def mentions_signature(row: Row, own: list[int]) -> bool:
    """Is the word "signature" part of a sentence, rather than the label of a place to sign?
    Only clear cases count, because a signature must never show by mistake."""
    if len(own) > 1:
        return False  # "Your signature", "Preparer's signature"
    i, words = own[0], row.words
    end = phrase_end(row, i)  # what follows in the next box says nothing about this one
    after = " ".join(norm(w.text) for w in words[i + 1:min(i + 4, end + 1)])
    if re.match(r"(?:or (?:other )?)?authori(?:ty|ties|[sz]ations?)\b", after):  # to use an account, or to file for someone
        return True
    start = phrase_start(row, i)
    before = words[i - 1].text.strip("([|_") if start < i else ""
    if before == "a" and start == i - 1:
        return False  # the letter of a row on the form: "a Signature of officer"
    if not words[i].text.strip("([|_")[:1].islower():
        return before in {"a", "my"}  # OCR can read a small s as a capital
    if before in {"a", "the", "my", "or", "and", "as", "by", "of", "for", "electronic", "handwritten"}:
        return True
    # A line of running text can also start with the word, when the sentence began on the line above.
    return not before and end - i > 3 and not re.match(r"(?:of|if|and date)\b", after)


def phrase_end(row: Row, i: int) -> int:
    """Index of the last word of the label that contains word i."""
    while i + 1 < len(row.words) and not label_gap(row.words[i], row.words[i + 1]):
        i += 1
    return i


def phrase_start(row: Row, i: int) -> int:
    while i and not label_gap(row.words[i - 1], row.words[i]):
        i -= 1
    return i


def label_left(row: Row, i: int) -> float:
    """The left edge of the box a label belongs to. The box letter ("F  Name, address...")
    stands well to the left of the words, and so does what is filled in."""
    i = phrase_start(row, i)
    if i:
        code = row.words[i - 1]
        if re.fullmatch(r"\(?[A-Za-z]?\d?[a-z]?\)?", code.text) and row.words[i].x0 - code.x1 < 35:
            return code.x0
    return row.words[i].x0


def beneath(rows: list[Row], r: int, x0: float, x1: float, reach: float):
    """Word groups under row r, between two x positions, nearest first."""
    for k in range(r + 1, len(rows)):
        if rows[k].y0 - rows[r].y1 > reach:
            return
        line = rows[k].words
        words = [w for w in line if x0 <= w.x0 < x1]
        if words:
            # The filled-in line may start left of its label; the words that touch it belong to it.
            i = line.index(words[0])
            while i and line[i - 1].x0 > x0 - 40 and words[0].x0 - line[i - 1].x1 < max(6, 0.8 * words[0].h):
                i -= 1
                words.insert(0, line[i])
            yield rows[k], words


CITY_LINE = re.compile(r"\b[A-Z]{2}\.?,? +\d{5}\b|, [A-Z]{2}\.?$")


def one_cell(words: list[Word]) -> list[Word]:
    """The words up to the first wide gap, where the next column begins, without a row letter."""
    if len(words) > 1 and re.fullmatch(r"\(?[A-Za-z0-9]\)?", words[0].text) and label_gap(words[0], words[1]):
        words = words[1:]
    for i in range(1, len(words)):
        if words[i].x0 - words[i - 1].x1 > max(12, 2 * words[i].h):
            return words[:i]
    return words


def name_lines(rows: list[Row], r: int, x0: float, x1: float, block: bool) -> list[list[Word]]:
    """The filled-in name below a label: one line, or in an address block every line above the street."""
    out: list[list[Word]] = []
    bottom = 0.0
    for line, words in beneath(rows, r, x0, x1, 64 if block else 32):
        words = one_cell(words)
        text = " ".join(w.text for w in words).strip("|[] ")
        if not out and is_form_text(words) and not typed_small(words):
            continue
        if out and (re.match(r"\d|P\.? ?O\b", text) or CITY_LINE.search(text) or line.y0 - bottom > 1.5 * words[0].h):
            break
        out.append(words)
        bottom = line.y1
        if not block or len(out) == 4:
            break
    return out


def like_heading(words: list[Word]) -> bool:
    """A few capitalised words that read like a heading, but could just be a person: "Royalty Holding"."""
    toks = [t for w in words if len(t := w.text.strip("|[](){}:;,.*_")) > 1]
    return 2 <= len(toks) <= 3 and all(t[:1].isupper() and t.isalpha() for t in toks) and is_heading(toks)


def find_people(rows: list[Row], doubts: list[str] | None = None) -> tuple[list[tuple[str, str]], list[str]]:
    """People and businesses with their roles, and other firms. `doubts` collects what was taken
    for a heading where a name could stand."""
    doubts = [] if doubts is None else doubts
    people: list[tuple[str, str]] = []
    orgs: list[str] = []
    business_page = any(BUSINESS_RETURN.search(row.text) for row in rows[:12])

    def right_edge(row: Row, i: int, room: float) -> float:
        end = phrase_end(row, i)
        return row.words[end + 1].x0 - 2 if end + 1 < len(row.words) else row.words[end].x1 + room

    for r, row in enumerate(rows):
        m = FIRST_NAME.search(row.text)
        if m:
            lastname = LAST_NAME.search(row.text, m.end())
            i = phrase_start(row, row.span(*m.span())[0])
            left = label_left(row, i)
            who = (m[1] or "").lower()
            nearby = " ".join(x.text for x in rows[max(0, r - 3):r + 1])
            table = not who and "initial" not in m[0].lower() and re.search(r"dependent", nearby, re.I)
            if lastname:
                right = right_edge(row, row.span(*lastname.span())[-1], 90)
            elif table:
                right = 0
            else:
                right = right_edge(row, i, 150)
            if table and lastname:  # one dependent per row
                bottom = row.y1
                for line, words in beneath(rows, r, left - 8, right, 120):
                    if line.y0 - bottom > 20:
                        break
                    name = person_name(words, labelled=True)
                    if name:
                        people.append(("Dependent", name))
                        bottom = line.y1
            elif table:  # one dependent per column, last names on a row below
                people += [("Dependent", n) for n in dependents_in_columns(rows, r, row.span(*m.span())[-1])]
            else:
                role = "Taxpayer" if who.startswith("your") else "Spouse" if who else "Person"
                for _, words in beneath(rows, r, left - 14, right, 20):
                    name = person_name(words, labelled=True)
                    if name:
                        people.append((role, name))
                    break
        taken: list[int] = []
        for pat, sort in ((ENTITY_LABEL, "entity"), (ORG_LABEL, "org"), (PERSON_LABEL, "person")):
            for m in pat.finditer(row.text):
                own = row.span(*m.span())
                if set(own) & set(taken):
                    continue
                taken += own
                if re.search(r"name of (?:pr|the designated|designated)", m[0], re.I):
                    # This one is also filled in beside the label, on the same line.
                    beside = [w for w in row.words[phrase_end(row, own[-1]) + 1:]][:4]
                    if beside and (typed_small(beside) or not is_form_text(beside)) and split_couple(beside):
                        people += [("Person", n) for n in split_couple(beside)]
                        continue
                i = phrase_start(row, own[0])
                block = "address" in row.text[m.start():].split("  ")[0].lower()
                lines = name_lines(rows, r, label_left(row, own[0]) - 8, right_edge(row, own[-1], 200), block)
                texts = [" ".join(w.text for w in words).strip("|[] ") for words in lines]
                if sort == "entity":
                    if lines and re.search(r"[^\W\d_]{2}", texts[0]):
                        people.append(("Business", " ".join(texts)))
                elif sort == "org":
                    if lines and re.search(r"[^\W\d_]{2}", texts[0]) and not texts[0][0].isdigit():
                        orgs.append(texts[0])
                else:
                    role = {"preparer": "Preparer", "taxpayer": "Taxpayer", "spouse": "Spouse"}.get(
                        (m[1] or "").lower(), "Person")
                    for words, text in zip(lines, texts):
                        if looks_like_business(text):
                            people.append(("Business", text))
                        else:
                            names = split_couple(words)
                            people += [(role, n) for n in names]
                            if not names and like_heading(words):
                                doubts.append(text)
        for m in TABLE_LABEL.finditer(row.text):
            own = row.span(*m.span())
            # A heading is often centered over its column, so names can start well to its left.
            first = phrase_start(row, own[0])
            left = row.words[first - 1].x1 if first else 0
            before, maybe = len(people), []
            bottom, misses = row.y1, -2  # the heading may run on for a few lines
            for line, words in beneath(rows, r, left, right_edge(row, own[-1], 120), 420):
                if line.y0 - bottom > 30 or misses > 1:
                    break
                bottom, words = line.y1, one_cell(words)
                text = " ".join(w.text for w in words).strip("|[] ")
                if is_heading(re.findall(r"[^\W\d_]+", text)) and not looks_like_business(text):
                    if like_heading(words):  # numbers beside it make a name more likely
                        beside = any(c.isdigit() for w in line.words if w.x0 > words[-1].x1 for c in w.text)
                        (doubts if beside else maybe).append(text)
                    continue  # more headings: the names can still follow
                if not is_form_text(words) and looks_like_business(text):
                    people.append(("Business", text))
                elif not is_form_text(words) and (name := person_name(words)) and " " in name:
                    people.append(("Person", name))
                else:
                    misses += 1
            if len(people) > before:  # a list of names, so one of these can be a name after all
                doubts += maybe
        # "TIN ____ Name ____": filled in on the same line (Schedule K-1, disregarded entity)
        for m in re.finditer(r"\bTIN\b.{0,60}?\b(Name)\b", row.text, re.I):
            words = one_cell(row.words[row.span(*m.span(1))[0] + 1:])
            text = " ".join(w.text for w in words).strip("|[] ")
            if words and looks_like_business(text):
                people.append(("Business", text))
            elif words and not is_form_text(words):
                people += [("Person", n) for n in split_couple(words)]
        # Forms 1120, 1120-S and 1041 label the filer's box with the single word "Name".
        if business_page:
            for i, w in enumerate(row.words):
                if norm(w.text) != "name" or phrase_start(row, i) != i or phrase_end(row, i) != i:
                    continue
                for _, words in beneath(rows, r, w.x0 - 8, right_edge(row, i, 200), 20):
                    words = one_cell(words)
                    text = " ".join(x.text for x in words).strip("|[] ")
                    if not is_form_text(words) and re.search(r"[A-Za-z]{2}", text):
                        people.append(("Business", text))
                    break
    return people, orgs


def dependents_in_columns(rows: list[Row], r: int, label_end: int) -> list[str]:
    def columns(row: Row, start: int) -> list[list[Word]]:
        cols: list[list[Word]] = []
        for w in row.words[start:]:
            if cols and w.x0 - cols[-1][-1].x1 < 1.5 * w.h:
                cols[-1].append(w)
            else:
                cols.append([w])
        return cols

    firsts = columns(rows[r], label_end + 1)
    lasts: list[list[Word]] = []
    for row in rows[r + 1:r + 5]:
        m = LAST_NAME.search(row.text)
        if m:
            lasts = columns(row, row.span(*m.span())[-1] + 1)
            break
    names = []
    for f in firsts:
        near = [c for c in lasts if abs(c[0].x0 - f[0].x0) < 45]
        name = person_name(f + min(near, key=lambda c: abs(c[0].x0 - f[0].x0), default=[]), labelled=True)
        if name:
            names.append(name)
    return names


def name_key(name: str) -> tuple[str, str]:
    toks = [norm(t) for t in name.split()]
    toks = [t for t in toks if t and t not in {"jr", "sr", "ii", "iii", "iv"}] or [norm(name)]
    return toks[0], toks[-1]


def middles(name: str) -> list[str]:
    toks = [norm(t) for t in name.split()]
    return [t for t in toks if t and t not in {"jr", "sr", "ii", "iii", "iv"}][1:-1]


def adds_nothing(name: str, to: str) -> bool:
    """Is every middle name in `name` also in `to`? An initial is enough only for an initial."""
    return all(any(alike(m, t) or len(m) == 1 and t.startswith(m) for t in middles(to)) for m in middles(name))


def one_person(a: str, b: str) -> bool:
    """Can two names with the same first and last name be one person? "John A Smith" can be "John Alan
    Smith" or "John Smith", but "John Brian Smith" is someone else."""
    return adds_nothing(a, b) or adds_nothing(b, a)


def entity_key(name: str) -> tuple[str, str]:
    return "business", "".join(k for k, _ in entity_words(name))


def alike(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) >= 4 and one_edit(a, b))


def key_of(role: str, name: str) -> tuple[str, str]:
    return entity_key(name) if role == "Business" else name_key(name)


def same_place(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    """Neighbouring lines can touch, so touching is not enough."""
    return (a & b).get_area() > 0.4 * min(a.get_area(), b.get_area())


def make_draft(documents: list[list[PageState]]) -> Draft:
    """Work out who and what a set of documents is about."""
    d, nobody = Draft(), Profile([], [])
    people: list[tuple[str, str]] = []
    for n, page in enumerate(p for pages in documents for p in pages):
        doubts: list[str] = []
        native, orgs = find_people(make_rows(page.native), doubts)
        scanned, orgs2 = find_people(make_rows(page.ocr), doubts)
        people += native
        # OCR re-reads the same words: skip its misspellings of names we have exactly.
        for role, name in scanned:
            a = key_of(role, name)
            if not any(alike(a[0], b[0]) and alike(a[1], b[1]) and (role == "Business" or adds_nothing(name, x[1]))
                       for x in native for b in [key_of(*x)]):
                people.append((role, name))
        d.doubts += [(n, x) for x in dict.fromkeys(doubts)]
        d.orgs += orgs + [o for o in orgs2 if not any(alike(norm(o), norm(x)) for x in orgs)]

        found, found_ocr = detect(page.native, nobody), detect(page.ocr, nobody)
        for f in (*found, *found_ocr):  # OCR finds the same things again
            if not any(m == n and g.kind == f.kind and any(same_place(a, b) for a in f.rects for b in g.rects) for m, g in d.found):
                d.found.append((n, f))

        def streets(fs):
            return [f.text.strip(" ,.;|") for f in fs
                    if f.kind == "address" and re.match(r"\d+[A-Z]? +\S*[A-Za-z]", f.text)]
        exact = streets(found)
        d.streets += exact + [x for x in streets(found_ocr) if not any(alike(norm(x), norm(y)) for y in exact)]
        # A misread digit would look like another person, so prefer the exact text.
        exact_numbers = [f for f in found if f.kind in {"ssn", "account"}]
        numbers = exact_numbers + [f for f in found_ocr
                                   if not any(alike(f.secret, x.secret) for x in exact_numbers)]
        for f in numbers:
            if f.kind in {"ssn", "account"} and len(f.secret) >= 5:
                d.numbers.setdefault(f.secret, f.kind)

    seen: dict[tuple[str, str], list[int]] = {}
    for role, name in sorted(people, key=lambda x: ROLES.index(x[0])):  # stable: best role first
        same = seen.setdefault(key_of(role, name), [])
        known = next((i for i in same if role == "Business" or one_person(name, d.people[i][1])), None)
        if known is None:
            same.append(len(d.people))
            d.people.append((role, name))
        elif role != "Business" and not adds_nothing(name, d.people[known][1]):
            d.people[known] = (d.people[known][0], name)  # the fuller name, so its middle name is hidden too
    d.orgs = [o for o in d.orgs if entity_key(o) not in seen]
    for items in (d.streets, d.orgs):
        unique = {norm(x): x for x in reversed(items) if norm(x)}
        items[:] = reversed(unique.values())
    return d


def quoted(text: str) -> str:
    return json.dumps("".join(c for c in text if c.isprintable()), ensure_ascii=False)


def draft_people(d: Draft) -> list[Person]:
    """The draft's people and businesses, with numbered labels where there are several."""
    counts, nth = Counter(role for role, _ in d.people), Counter()
    out = []
    for role, name in d.people:
        nth[role] += 1
        numbered = role in {"Dependent", "Person"} or counts[role] > 1
        out.append(Person(name, f"{role} {nth[role]}" if numbered else role, True, role == "Business"))
    return out


def draft_text(d: Draft, warning: str) -> str:
    out = ["# PRIVATE: this file lists what to hide. Never upload it, share it or show it to an AI.",
           "# Drafted automatically from your document. Check it, save it, then run the same command again.",
           ""]
    if warning:
        out += [f"# CHECK THIS: {warning}", ""]
    out += ["# 1. TEXT TO HIDE EVERYWHERE",
            "#    Add account nicknames, usernames, unusual street names and so on, in quotes with a",
            "#    comma after each. Spaces, dashes and upper/lower case are ignored.",
            "redact = ["]
    out += [f"  {quoted(x)}," for x in d.streets]
    if d.orgs:
        out += ["", "  # Employers, payers and firms found. These stay VISIBLE, because they help a review.",
                "  # To hide one, delete the # in front of it."]
        out += [f"  # {quoted(x)}," for x in d.orgs]
    out += ["]", "",
            "# 2. PEOPLE AND BUSINESSES",
            "#    Is everyone here, spelled as printed? First and last names are also hidden separately.",
            "#    show_letters = true leaves the first two letters visible, such as Ma*** Ok***.",
            '#    Change it to false to show the "label" instead. Delete a block that is not a person.']
    for p in draft_people(d):
        out += ["", "[[businesses]]" if p.entity else "[[people]]", f"name = {quoted(p.name)}",
                f"label = {quoted(p.label)}", "show_letters = true"]
    out += ["", "# To add someone, copy this block and remove the # signs:",
            "# [[people]]", '# name = "First M Last"', '# label = "Dependent 3"', "# show_letters = true",
            "# For a business or trust, start the block with [[businesses]] instead.", "",
            "# 3. FOR INFORMATION: also hidden, no need to list them",
            "#    Every email, phone number, EIN, PTIN, PIN, birth date and signature area, plus:"]
    for digits, kind in d.numbers.items():
        out.append(f"#    SSN XXX-XX-{digits[-4:]}" if kind == "ssn"
                   else f"#    Account or routing number ending {digits[-2:]}")
    return "\n".join(out) + "\n"


def draft_warning(d: Draft) -> str:
    people = sum(role not in {"Preparer", "Business"} for role, _ in d.people)
    ssns = sum(k == "ssn" for k in d.numbers.values())
    if not d.people:
        return "no names were found. Add everyone on the return by hand."
    if ssns > people:
        return f"there are more SSNs than people ({ssns} against {people}). Someone may be missing."
    return ""


# ----------------------------------------------------------------- redaction

def workers() -> int:
    return max(1, (os.cpu_count() or 2) - 1)


def helper_count(pages: int, size: int) -> int:
    """How many helpers to use for a return. Each holds a copy of the file."""
    count = min(6, workers() // 3)
    return 0 if pages < MANY_PAGES or count < 2 else 2 if size > 60 * 10**6 else count


def start_helping(data: bytes, password: str):
    """What a helper does first: open the return, and make sure to end when the program that started it does."""
    global helped_document
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C is for that program, which then ends us
    parent = multiprocessing.parent_process()
    threading.Thread(target=lambda: (parent.join(), os._exit(1)), daemon=True).start()
    helped_document = Document(data, password)


def help_with_page(work: str, n: int, turn: int, args: tuple):
    helped_document.doc[n].set_rotation(turn)
    return getattr(helped_document, work)(n, *args)


def ahead_of(src: Document, jobs):
    """Go through (key, function that asks for the work) and give (key, result), in order. Helpers
    are asked some way ahead. Without them, each job is asked for just before its result is used."""
    asked: deque = deque()
    for key, job in jobs:
        asked.append((key, job()))
        if len(asked) > (workers() if src.helpers else 0):
            key, result = asked.popleft()
            yield key, result()
    for key, result in asked:
        yield key, result()


def pictures(src: Document, dpi: float, quality: int, step=lambda done, total: None) -> list[bytes]:
    """All pages, to show in the window."""
    count = len(src.doc)
    with src.helped():
        jobs = ((n, lambda n=n: src.ask_page("screen", n, dpi, quality)) for n in range(count))
        return [picture for _, picture in counted(ahead_of(src, jobs), step, 0, count)]


def in_turn(pool: ThreadPoolExecutor, work, items):
    """Like pool.map, but prepares only a few items ahead, so a long return's pictures
    are not all in memory at once."""
    ahead: deque = deque()
    for item in items:
        ahead.append(pool.submit(work, item))
        if len(ahead) > workers() + 1:
            yield ahead.popleft().result()
    while ahead:
        yield ahead.popleft().result()


def read_file(path: Path) -> tuple[Document, list[PageState]]:
    data = path.read_bytes()
    try:
        return read_document(data)
    except NeedsPassword:
        return read_document(data, getpass.getpass(f"Password for {path.name}: "))


def count_of(pages: int) -> str:
    return f"{pages} page{'' if pages == 1 else 's'}"


def counted(items, step, done: int, total: int):
    """Report each finished page. `step` may raise, which stops the work."""
    for item in items:
        done += 1
        step(done, total)
        yield item


def read_document(data: bytes, password: str = "", log=print, step=lambda done, total: None) -> tuple[Document, list[PageState]]:
    src = Document(data, password)
    count = len(src.doc)
    log(f"  reading {count_of(count)}...")
    with src.helped(), ThreadPoolExecutor(max_workers=workers()) as pool:
        first = list(counted(in_turn(pool, run, (src.reading("plain", n) for n in range(count))), step, 0, 2 * count))
        pages = [src.read_page(n, words, lambda: step(count, 2 * count)) for n, words in enumerate(first)]
        boxes = in_turn(pool, run, (src.reading("no lines", n) for n in range(count)))
        for p, boxed in zip(pages, counted(boxes, step, count, 2 * count)):
            p.ocr = add_boxed(p.ocr, boxed)
            p.others.append(Reading(boxed, pymupdf.Matrix(1, 1)))
        busy = [n for n, p in enumerate(pages) if p.pictures]
        if busy:
            log(f"  looking closer at {count_of(len(busy))} with pictures...")
        closer = in_turn(pool, run, (src.reading("views", n) for n in busy))
        for n, readings in zip(busy, counted(closer, step, 0, len(busy))):
            pages[n].others += readings
    return src, pages


def run(job):
    return job()


def read_views(views: list[tuple[bytes, float, pymupdf.Matrix]]) -> list[Reading]:
    return [Reading(ocr(png, dpi), back) for png, dpi, back in views]


@dataclass
class Item:
    """One line of the report. Holds the replacement label, never the hidden text."""
    page: int
    kind: str
    label: str


@dataclass
class Result:
    data: bytes
    items: list[Item]
    questions: list[tuple[int | None, str]]  # (page, what a person should check)
    unused: list[str]  # list entries that matched nothing. Private: these are real names.
    # Names in the return that the list does not cover: role, name, pages where they still show. Private too.
    unlisted: list[tuple[str, str, list[int]]] = field(default_factory=list)


def build(src: Document, pages: list[PageState]) -> tuple[pymupdf.Document, list[Item]]:
    """A new PDF of the redacted pages."""
    out = pymupdf.open()
    items: list[Item] = []
    ready = ahead_of(src, ((n, lambda n=n, p=p: src.ask_page("jpeg", n, p.rects)) for n, p in enumerate(pages) if not p.withheld))
    for n, p in enumerate(pages):
        size = src.doc[n].rect
        page = out.new_page(width=size.width, height=size.height)
        if p.withheld:
            page.draw_rect(page.rect, color=0, fill=0)
            page.insert_text((40, 60), "[PAGE WITHHELD: could not be read, so could not be checked]",
                             fontsize=10, color=(1, 1, 1))
            continue
        page.insert_image(page.rect, stream=next(ready)[1])
        items += [Item(n + 1, kind, label) for kind, label in add_text(page, p)]
    return out, items


@dataclass
class Search:
    """What to look for, in a form a helper can be sent."""
    profile: Profile
    keep: set[str]
    ssn: str
    seeds: dict[str, str]  # numbers learned so far

    def look(self, words: list[Word], adjacent: bool = True) -> list[Finding]:
        return detect(words, self.profile, seeds=self.seeds, keep=self.keep, ssn=self.ssn, adjacent=adjacent)

    def turned(self, reading: Reading, upright: list[Word], adjacent: bool = True) -> list[Finding]:
        # A column of amounts read sideways can look like a long number with hardly a digit in it.
        found = [f for f in self.look(reading.beyond(upright), adjacent)
                 if f.kind != "number" or sum(c.isdigit() for c in f.text) > 2]
        for f in found:
            f.rects = [r * reading.back for r in f.rects]
        return found

    def page(self, p: PageState) -> list[Finding]:
        """Look through every reading of a page."""
        return self.look(p.native) + self.look(p.ocr) + [f for r in p.others for f in self.turned(r, p.ocr)]

    def painted(self, p: PageState, boxed: list[Word], views: list[Reading]) -> list[Finding]:
        """Look through what can still be read of a painted page."""
        found = self.look(p.visible, False) + self.look(p.kept(), False) + self.look(boxed, False)
        return found + [f for r in views for f in self.turned(r, p.visible, False)]


def redact_document(src: Document, *args, **how) -> Result:
    """Redact a document. See `redact_pages` for what it takes."""
    with src.helped():
        return redact_pages(src, *args, **how)


def redact_pages(src: Document, pages: list[PageState], profile: Profile, keep: set[str], ssn: str,
                   boxes: dict[int, list[pymupdf.Rect]] | None = None, log=print,
                   step=lambda done, total: None) -> Result:
    """Redact a document. `boxes` are extra areas a person marked, by page index."""
    count = len(pages)
    for p in profile.people:
        if not p.letters and detect([Word(9 * i, 0, 9 * i + 8, 10, t) for i, t in enumerate(p.label.split())],
                  profile, adjacent=False):
            raise RedactionError(f'the replacement label "{p.label}" itself contains something on your list')
    seeds: dict[str, str] = {}

    def search() -> Search:
        return Search(profile, keep, ssn, dict(seeds))

    def look_everywhere() -> list[list[Finding]]:
        now = search()
        return [found for _, found in ahead_of(src, ((n, lambda p=p: src.ask(now.page, p)) for n, p in enumerate(pages)))]

    rank = ["number", "id", "pin", "account", "ein", "ssn"]  # keep the most specific kind

    def learn(findings):
        for f in findings:
            least = 5 if f.kind in {"account", "pin", "id"} else 8
            if f.kind in rank and least <= len(f.value) <= 34:
                for value in {f.value} | f.also:
                    if len(value) >= least and rank.index(f.kind) >= rank.index(seeds.get(value, "number")):
                        seeds[value] = f.kind

    with ThreadPoolExecutor(max_workers=workers()) as pool:
        # Learn every number in the file first, so page 1 benefits from page 9.
        learn([f for found in look_everywhere() for f in found])
        for n, found in enumerate(look_everywhere()):
            pages[n].findings = [Finding("custom", "[REMOVED]", [b], by_hand=True) for b in (boxes or {}).get(n, [])]
            pages[n].findings += found

        # Read the painted pages again until nothing sensitive is legible.
        todo = [n for n in range(count) if not pages[n].withheld]
        for _ in range(MAX_ROUNDS):
            log(f"  checking {count_of(len(todo))}...")
            again = in_turn(pool, run, (src.reading("plain", n, pages[n].rects) for n in todo))
            closer = in_turn(pool, run, (src.reading("views", n, pages[n].rects) if pages[n].pictures else list for n in todo))
            boxes_read = in_turn(pool, run, (src.reading("no lines", n, pages[n].rects) for n in todo))

            def checks():
                for n, words, boxed, views in zip(todo, again, boxes_read, closer):
                    pages[n].visible = add_boxed(words, boxed)
                    now, shown = search(), replace(pages[n], ocr=[], others=[])  # less to send
                    yield (n, now, shown, boxed, views), lambda: src.ask(now.painted, shown, boxed, views)
            dirty = []
            for (n, then, *read), new in counted(ahead_of(src, checks()), step, 0, len(todo)):
                if then.seeds != seeds:  # a page before this one taught us a number since
                    new = search().painted(*read)
                if new:
                    learn(new)
                    pages[n].findings += new
                    dirty.append(n)
            todo = dirty
            if not todo:
                break
        else:
            raise RedactionError(f"page(s) {[n + 1 for n in todo]} still show sensitive text")

    for _ in range(MAX_ROUNDS):
        out, items = build(src, pages)
        # Search the finished file's own text once more; hide anything found and build it again.
        now = search()
        missed = dict(ahead_of(src, ((page.number, lambda w=[Word(*w[:5]) for w in page.get_text("words")]:
                                      src.ask(now.look, w, False)) for page in out)))
        if not any(missed.values()):
            break
        for n, found in missed.items():
            pages[n].findings += found
    else:
        raise RedactionError("the final check kept finding sensitive text")
    out.set_metadata({})
    return Result(out.tobytes(garbage=4, deflate=True), items,
                  open_questions(pages, profile, keep), unused_entries(pages, profile),
                  unlisted_names(pages, profile))


VALUE_LABEL = re.compile(r"routing number|account number|social security number|"
                         r"identity protection pin|date of birth", re.I)


def unused_entries(pages: list[PageState], profile: Profile) -> list[str]:
    """People and text on the list that matched nothing, which often means a typo."""
    rows = [row for p in pages for words in (p.native, p.ocr) for row in make_rows(words)]
    unused = []
    for person in profile.people:
        if not any(True for row in rows for _ in (*name_hits(row, [person]), *entity_hits(row, [person]))):
            unused.append(person.name)
    for lit in profile.literals:
        n = norm(lit).translate(FOLD)
        if n and not any(n in row.norm for row in rows):
            unused.append(lit)
    return unused


def places(rows: list[Row], person: Person | None = None, text: str = "") -> list[pymupdf.Rect]:
    """Where one entry of the list is printed, to show a person before anything is blacked out."""
    name = person.name if person else text
    keys = [norm(t).translate(FOLD) for t in re.split(r"[\s\-\u2010-\u2015]+", name)]
    # Rows without at least half of one of its words cannot match, not even with a misread letter.
    parts = {h for k in keys if len(k) > 1 for h in ((k[:len(k) // 2], k[len(k) // 2:]) if len(k) > 5 else (k,))}
    whole = norm(name).translate(FOLD)
    out: list[pymupdf.Rect] = []
    for row in rows:
        if not whole or not any(p in row.norm for p in parts or {whole}):
            continue
        if person:
            hits = [idx for idx, _ in (*name_hits(row, [person]), *entity_hits(row, [person]))]
        else:
            loose = sum(c.isdigit() for c in text) >= 5
            hits = [sorted(set(row.norm_owner[m.start():m.end()])) for m in re.finditer(re.escape(whole), row.norm)
                    if loose or m.start() in row.norm_starts and m.end() in row.norm_ends]
        for idx in hits:
            box = pymupdf.Rect(min(row.words[i].x0 for i in idx), min(row.words[i].y0 for i in idx),
                               max(row.words[i].x1 for i in idx), max(row.words[i].y1 for i in idx))
            if not any(same_place(box, r) for r in out):
                out.append(box)
    return out


def left_out(name: str, profile: Profile) -> set[str]:
    """The words of a name that the list would not hide. A phrase on it does not hide its single words."""
    words = [Word(9 * i, 0, 9 * i + 8, 10, t) for i, t in enumerate(name.split())]
    hits = [r for f in detect(words, profile) if f.kind in {"name", "custom"} for r in f.rects]
    return {t for w in words if not covered(w, hits) and tells(t := norm(w.text))}


def unlisted_names(pages: list[PageState], profile: Profile, draft: Draft | None = None) -> list[tuple[str, str, list[int]]]:
    """Names in this return that the list does not cover, for instance after a typo or with an older list.
    A name without pages could not be found on any page: hidden by something else, or unreadable."""
    out = []
    for person in draft_people(draft or make_draft([pages])):
        missing = left_out(person.name, profile) - (LEGAL_FORMS if person.entity else set())
        if missing:
            out.append((person.label, person.name,
                        [n for n, p in enumerate(pages, 1) if not p.withheld and still_shows(p, missing)]))
    return out


def still_shows(p: PageState, parts: set[str]) -> bool:
    """Is one of these words left on the redacted page? OCR can misread it, so the PDF's own words count too."""
    return (any(norm(w.text) in parts for w in p.visible)
            or any(norm(w.text) in parts and not covered(w, p.rects) for w in p.native))


def unlisted_note(count: int) -> str:
    return (f"{count} name{'s' if count > 1 else ''} found in this return {'are' if count > 1 else 'is'} "
            "not on your list, and may still be visible. Is someone missing from the list?")


def open_questions(pages: list[PageState], profile: Profile, keep: set[str]) -> list[tuple[int | None, str]]:
    """What the script could not do or is unsure about, in plain words and without private data."""
    out: list[tuple[int | None, str]] = []
    draft = make_draft([pages])
    ssns = sum(k == "ssn" for k in draft.numbers.values())
    people = sum(p.label.lower() != "preparer" and not p.entity for p in profile.people)
    if ssns > people:
        out.append((None, f"{ssns} different SSNs were found, but your list has {people} people. "
                          "Is someone missing from the list?"))
    unlisted = len(unlisted_names(pages, profile, draft))
    if unlisted:
        out.append((None, unlisted_note(unlisted)))
    listed = {norm(x) for x in profile.literals} | {norm(p.name) for p in profile.people if p.entity}
    shown = [o for o in draft.orgs if norm(o) not in listed]
    if shown:
        out.append((None, f"{len(shown)} employer, payer or firm name{'s were' if len(shown) > 1 else ' was'} "
                          "left visible. Is that all right?"))
    for kind in sorted(keep):
        out.append((None, f"You chose to leave this visible: {KINDS[kind]}."))
    everyday = {norm(t) for x in profile.people if not x.entity for t in x.name.split()} & COMMON_NAMES
    if any(norm(w.text) in everyday for p in pages for w in p.visible):
        out.append((None, "A name on your list is also an everyday word, such as Will or Grant. Where it is printed "
                          "in small letters away from the rest of the name, it was left visible. Is that all right?"))
    doubtful = {n + 1 for n, text in draft.doubts if left_out(text, profile) and still_shows(pages[n], left_out(text, profile))}
    for n, p in enumerate(pages, 1):
        if n in doubtful and not p.withheld:
            out.append((n, "Something printed where a name can stand reads like a heading, so it was left visible. "
                           "If it is a person's name, add it to the list."))
        if p.withheld:
            out.append((n, "Could not be read, so the whole page is blacked out."))
            continue
        if p.pictures:
            what = "is a scan" if len(p.native) < 20 else "includes a picture, scan or drawing"
            out.append((n, f"This page {what}. Handwriting, stamps and very faint text are not recognised, "
                           "so look for any that are still visible."))
        words = [w.conf for w in p.ocr if len(w.text) > 2]
        if len(p.native) < 20 and words and sum(words) / len(words) < 75:
            out.append((n, "The scan is hard to read, so something may have been missed."))
        empty = []
        for row in make_rows(p.native or p.ocr):
            for m in VALUE_LABEL.finditer(row.text):
                own = row.span(*m.span())
                near = pymupdf.Rect(row.words[own[0]].x0 - 40, row.y0 - 3, row.words[own[-1]].x1 + 220, row.y1 + 24)
                wanted = {"identity protection pin": {"pin"}, "date of birth": {"dob"}}.get(
                    m[0].lower(), {"ssn", "account"}) | {"number", "custom"}
                if not any(near.intersects(r) for f in p.findings if f.kind in wanted for r in f.rects):
                    empty.append(m[0].lower())
        for name in dict.fromkeys(empty):
            shown_as = name.replace("identity protection pin", "Identity Protection PIN")
            out.append((n, f'"{shown_as[0].upper() + shown_as[1:]}" is printed here, but nothing was hidden '
                           "beside it. Is it blank?"))
        everyday = {norm(t) for x in profile.people if not x.entity for t in x.name.split()} & FUNCTION_WORDS
        if any(norm(w.text) in everyday and w.text[:1].isupper() for w in p.visible):
            out.append((n, "A short name on your list is also an everyday word, such as An or Do. "
                           "It is still printed here. Is it the name?"))
        if any(f.kind == "signature" for f in p.findings):
            out.append((n, "Signature areas are hidden by position. Does each black box cover the whole signature?"))
    return out


def add_text(page: pymupdf.Page, state: PageState) -> list[tuple[str, str]]:
    """Add the searchable words (invisible) and white labels on the black boxes."""
    font = pymupdf.Font("helv")
    hidden, labels = pymupdf.TextWriter(page.rect), pymupdf.TextWriter(page.rect)
    for row in make_rows(state.kept()):
        for w in row.words:
            if not page.rect.contains(w.rect):
                continue
            size = max(1, min(w.h, (w.x1 - w.x0) / max(font.text_length(w.text, 1), 0.1)))
            hidden.append((w.x0, w.y1 - 0.2 * w.h), w.text + " ", font=font, fontsize=size)
    done: list[pymupdf.Rect] = []
    shown: list[tuple[str, str]] = []
    for f in state.findings:
        box = f.rects[0] & page.rect
        if box.is_empty or covered(Word(*box, ""), done, 0.3):
            continue
        done += f.rects
        shown.append((f.kind, f.label))
        size = min(9, 0.8 * box.height, 0.95 * box.width / font.text_length(f.label, 1))
        if size >= 2:
            labels.append((box.x0 + 1, (box.y0 + box.y1) / 2 + 0.35 * size), f.label,
                          font=font, fontsize=size)
    if hidden.text_rect.is_valid and not hidden.text_rect.is_empty:
        hidden.write_text(page, render_mode=3)
    if done:
        labels.write_text(page, color=(1, 1, 1))
    return shown


# ------------------------------------------------------------- command line

def load_profile(path: Path) -> Profile:
    if not path.exists():
        raise RedactionError(f"no private list at {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        people = [Person(p["name"], p.get("label", "[NAME]"), p.get("show_letters", True) is True, group == "businesses")
                  for group in ("people", "businesses") for p in data.get(group, [])]
        literals = [str(x) for x in data.get("redact", [])]
    except (tomllib.TOMLDecodeError, KeyError, TypeError, AttributeError):
        raise RedactionError(f"{path} is not filled in correctly; check the quotes and commas, "
                         "or delete it and run again for a fresh draft") from None
    if not any(norm(p.name) for p in people):
        raise RedactionError(f"{path} lists no people or businesses. Add everyone named on the return.")
    return Profile(people, literals)


def safe_stem(stem: str, profile: Profile) -> str:
    """The file name with private parts taken out, and everything else as it was."""
    patterns_only = Profile([p for p in profile.people if p.entity], profile.literals)

    def names(text: str) -> str | None:
        """None if there is no name in it, else what to show instead."""
        # File names are often lower case, and names are only matched when capitalised.
        word = Word(0, 0, 6 * len(text), 10, text[:1].upper() + text[1:])
        hits = [lab for _, lab in name_hits(Row([word]), profile.people)]
        if not hits:  # be stricter here than on a page: any listed name inside the word counts
            plain = norm(text)
            runs = {norm(x) for x in re.findall(r"[^\W\d_]+", text)}  # "grant2025"
            hits = [mask(t) if p.letters else "" for p in profile.people if not p.entity for t in p.name.split()
                    if len(norm(t)) > 3 and norm(t) not in COMMON_NAMES and norm(t) in plain
                    or len(norm(t)) > 1 and norm(t) in runs]
        if not hits:
            return None
        return " ".join(m[:-3] for m in hits[0].split() if MASKED.fullmatch(m))

    # Numbers, emails and listed text can span several words, so look at the whole name first.
    words, x = [], 0
    pieces = re.split(r"([_\s]+)", stem)
    for i, t in enumerate(pieces):
        if i % 2 == 0:
            words.append(Word(x, 0, x + 6 * len(t), 10, t))
        x += 6 * len(t)
    hits = [rect for f in detect(words, patterns_only) for rect in f.rects]
    for i, w in enumerate(words):
        if w.text and covered(w, hits):
            pieces[2 * i] = ""
            continue
        parts = re.split(r"([-.])", w.text)
        for k in range(0, len(parts), 2):
            if parts[k] and (swap := names(parts[k])) is not None:
                parts[k] = swap
        # Two halves of one surname should not show more letters than the name would.
        text = "".join(parts)
        whole = names(w.text)
        single = whole is not None and len(whole.split()) == 1 and norm(w.text) in {
            norm(t) for p in profile.people for t in p.name.split()}
        pieces[2 * i] = whole if single else text
    out = re.sub(r"([_\s-])[_\s-]+", r"\1", "".join(pieces)).strip(" _-.")
    return out or "document"


def redacted_name(stem: str, profile: Profile) -> str:
    return f"{PREFIX}{safe_stem(stem, profile)}.pdf"


def report_text(name: str, result: Result) -> str:
    """The report as plain text. It never contains the hidden text itself."""
    lines = [f"Redaction report: {name}", "", "Needs your eyes:"]
    lines += [f"  {f'Page {p}: ' if p else ''}{t}" for p, t in result.questions] or ["  Nothing."]
    lines += ["", f"{len(result.items)} items hidden:"]
    lines += [f"  Page {i.page}: {KINDS[i.kind]}, shown as {i.label}" for i in result.items]
    return "\n".join(lines) + "\n"


def write_private(path: Path, data: bytes) -> None:
    """Write a file only its owner can read. (On Windows the folder's own rules apply.)

    It is written under a temporary name and then moved into place. If the name was already a
    link to another file, such as the original, the link is replaced and that file is untouched.
    """
    temp = path.with_name(f".{secrets.token_hex(8)}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def free_name(path: Path) -> Path:
    """The path itself, or with _2, _3 and so on if something is already there."""
    k, dest = 1, path
    while os.path.lexists(dest):
        k += 1
        dest = path.with_name(f"{path.stem}_{k}{path.suffix}")
    return dest


def write_new(path: Path, data: bytes) -> Path:
    """Save under the first free name, never over a file another run saved a moment ago."""
    while True:
        dest = free_name(path)
        try:
            os.close(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))  # claim the name
        except FileExistsError:
            continue
        try:
            write_private(dest, data)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        return dest


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a file name the console cannot show must not stop the run
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Redact personal data from tax PDFs, on this computer.")
    ap.add_argument("input", nargs="?", type=Path, help="a PDF, or a folder of PDFs")
    ap.add_argument("-o", "--out", type=Path, help="output folder (default: the folder the original is in)")
    ap.add_argument("--profile", type=Path, metavar="LIST",
                    help="use this private list instead of the one drafted beside the input")
    ap.add_argument("--no-review", action="store_true",
                    help="draft the list and redact straight away, without stopping for you to check it")
    ap.add_argument("--ssn", choices=["last4", "full"], default="last4",
                    help="last4 shows XXX-XX-1234; full hides every digit")
    ap.add_argument("--keep", default="", metavar="KINDS",
                    help="comma-separated kinds NOT to redact: " + ", ".join(KINDS))
    a = ap.parse_args(argv)

    def fail(msg) -> int:
        print(f"error: {msg}", file=sys.stderr)
        return 2

    if not a.input:
        ap.print_usage()
        return 2
    keep = {k.strip() for k in a.keep.split(",") if k.strip()}
    if keep - KINDS.keys():
        return fail(f"unknown kind(s) in --keep: {', '.join(sorted(keep - KINDS.keys()))}")
    if not TESSERACT:
        return fail(NEED_TESSERACT)
    if a.input.is_dir():
        files = sorted(p for p in a.input.iterdir() if p.suffix.lower() == ".pdf"
                       and not p.name.startswith(PREFIX))
    else:
        files = [a.input] if a.input.is_file() else []
    if not files:
        return fail(f"no PDF found at {a.input}")
    listing = a.profile or (a.input / "private.toml" if a.input.is_dir()
                            else a.input.with_suffix(".private.toml"))
    loaded: dict[Path, tuple[Document, list[PageState]]] = {}
    try:
        if not a.profile and not listing.exists():
            for f in files:
                print(f.name)
                loaded[f] = read_file(f)
            d = make_draft([pages for _, pages in loaded.values()])
            warning = draft_warning(d)
            write_private(listing, draft_text(d, warning).encode())
            unread = sum(p.withheld for _, pages in loaded.values() for p in pages)
            print(f"\nFound {len(d.people)} people and businesses, and {len(d.streets)} street address(es). "
                  f"Private list drafted:\n  {listing}")
            if warning:
                print(f"CHECK: {warning}")
            if unread:
                print(f"CHECK: {unread} page(s) could not be read, so names on them are not listed.")
            if not a.no_review:
                print("\nNothing is redacted yet. Open the list, check it, then run the same command again.")
                return 0
        profile = load_profile(listing)
    except RedactionError as e:
        return fail(e)
    out_dir = a.out or (a.input if a.input.is_dir() else a.input.parent)

    failed = 0
    for f in files:
        print(f.name)
        try:
            src, pages = loaded.pop(f, None) or read_file(f)
            res = redact_document(src, pages, profile, keep, a.ssn)
        except Exception as e:  # never write a file that was not fully checked
            failed += 1
            print(f"  FAILED, nothing written: {e if isinstance(e, RedactionError) else type(e).__name__}",
                  file=sys.stderr)
            continue
        out_dir.mkdir(parents=True, exist_ok=True)
        wanted = out_dir / redacted_name(f.stem, profile)
        dest = write_new(wanted, res.data)
        print("  Hidden:")
        for n in sorted({i.page for i in res.items}):
            kinds = Counter(i.kind for i in res.items if i.page == n)
            print(f"    page {n}: " + ", ".join(f"{c} {KINDS[k]}" for k, c in kinds.most_common()))
        if res.unused:
            res.questions.insert(0, (None, f"{len(res.unused)} of the entries on your list matched nothing. "
                                           "Check the spelling."))
        if res.questions:
            print("  Please check:")
            for page, text in res.questions:
                print(f"    {f'page {page}: ' if page else ''}{text}")
        print(f"  -> {dest}")
        if dest != wanted:
            print(f"     An earlier {wanted.name} was already there and was kept. Take care to use the new one.")
    print("\nLook through every page before uploading. Handwriting, unusual layouts and names "
          f"missing from\nyour list can be missed. Add anything you spot to {listing.name} and run again.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
