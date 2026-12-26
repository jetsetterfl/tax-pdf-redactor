# Tax PDF Redactor

Hide the personal details in a US tax return before you share it with an AI assistant or
anyone else. Tax PDF Redactor finds names, Social Security numbers, bank details, addresses and
more, lets you check the list, and makes a new PDF with them blacked out.

**Everything happens on your own computer.** No data is sent anywhere.

![A made-up return being redacted: private details are found, checked beside the return, and blacked out](docs/demo.gif)

*A made-up return, with the waiting time cut.*

![The same page before and after redaction](docs/images/before-after.png)

> [!WARNING]
> No tool catches everything. **Look at every page before you share it.** Tax PDF Redactor comes
> with no warranty, and is not tax, legal or security advice.

Works with Form 1040, W-2, 1099, Schedule K-1 (Forms 1065, 1120-S and 1041) and business
returns, on Mac, Windows and Linux. It has been tested on official IRS forms filled with
invented data, typed and scanned.

## Install

You need a Mac, Windows or Linux computer, not a phone. Pick one way.

### Let an AI assistant set it up

If you use an assistant that can run commands on your computer, such as Claude Code, Codex or
Cursor, paste this in:

```text
Set up https://github.com/jetsetterfl/tax-pdf-redactor on this computer, in my home folder.
Read docs/HOW-TO.md in the repo and follow "Set up once" and "Start and stop" for my system.
Use what is already installed, and the folder if it is already there. Install only what the
guide lists, and ask me before each install. If a step needs my password, or signing out, give
me the exact step to do myself. Then start it, and tell me how to stop it and start it again.
Do not open, read or search for my tax documents. I will choose the file myself in the
browser page.
```

If you have to sign out or restart partway, paste it in again afterwards.

> [!IMPORTANT]
> **Don't give the assistant your original return.** It may be able to read files on your
> computer. Choose the PDF yourself on the Tax PDF Redactor page, and share only the redacted
> copy, after checking every page.

### Set it up yourself

You need Git to copy this repository, [uv](https://docs.astral.sh/uv/) to run the program, and
[Tesseract](https://tesseract-ocr.github.io/) to read scanned pages.

**Mac,** with [Homebrew](https://brew.sh), in Terminal:

```bash
brew install uv tesseract
cd ~
git clone https://github.com/jetsetterfl/tax-pdf-redactor.git
cd tax-pdf-redactor
scripts/mac/start.sh
```

**Windows,** in PowerShell:

```powershell
winget install --id Git.Git
winget install --id astral-sh.uv
winget install --id UB-Mannheim.TesseractOCR
```

Sign out of Windows and back in, open PowerShell again, then:

```powershell
cd ~
git clone https://github.com/jetsetterfl/tax-pdf-redactor.git
cd tax-pdf-redactor
scripts\windows\start.bat
```

**Linux:** install uv from [its instructions](https://docs.astral.sh/uv/getting-started/installation/).
Then, on Debian or Ubuntu:

```bash
sudo apt install git tesseract-ocr zenity
cd ~
git clone https://github.com/jetsetterfl/tax-pdf-redactor.git
cd tax-pdf-redactor
scripts/linux/start.sh
```

The page opens in your browser. The first start takes longer, because it downloads a PDF
component, and Python if you don't have a suitable version. The
[How-To guide](docs/HOW-TO.md#set-up-once) explains each step.

**To update later,** stop Tax PDF Redactor, run `git pull` in the `tax-pdf-redactor` folder, and
start it again.

## Use

New here? The [How-To guide](docs/HOW-TO.md) goes through it step by step. Run these from the
`tax-pdf-redactor` folder:

| | Start | Stop |
|---|---|---|
| Mac | `scripts/mac/start.sh` | `scripts/mac/stop.sh` |
| Windows | `scripts\windows\start.bat` | `scripts\windows\stop.bat` |
| Linux | `scripts/linux/start.sh` | `scripts/linux/stop.sh` |

1. **Choose the PDF.** Tax PDF Redactor drafts a list of the people, businesses and streets in it.
2. **Check the list** beside your return, where everything to be hidden is marked yellow.
   Fix spellings, add anyone missing, tick employers to hide.
3. **Look through every page**, one at a time. It names anyone still showing and says where to look
   closely. Drag a box over anything it missed, then press *Apply changes*.
4. **Save.** The result goes beside the original as `Redacted_<original name>.pdf`.
   Nothing is written to disk before this, and the original is never changed.

Names show their first two letters (`Ma*** Ok***`) so you can tell whose return it is.
Press *Change* to show a label such as `Child A` instead.

### Without the window

```bash
uv run redactor.py ~/Documents/taxes/2025-return.pdf
```

The first run drafts a private list beside the PDF (`2025-return.private.toml`) and
stops. Check the list, then run the same command to save `Redacted_2025-return.pdf` in
the same folder. A folder of PDFs shares one list, `private.toml`.

| Option | Effect |
|---|---|
| `--no-review` | Draft the list and redact in one go |
| `--ssn full` | Hide all SSN digits, not just the first five |
| `--keep ein,dob` | Leave some kinds visible (`--help` lists them) |
| `-o FOLDER` | Save somewhere else |

## What it hides

- **By pattern:** SSN/ITIN, EIN, phone, email, PTIN, street and PO box, ZIP+4
  (keeps the 5-digit ZIP), card numbers, IBANs, and any unformatted number of 8 to 34 digits.
- **By the label printed nearby:** routing and account numbers, IP PIN and other
  PINs, date of birth, apartment, state ID, passport, control number, signature areas.
- **From the list:** names (whole, or first and last separately), the business or
  trust a return or K-1 is about (matched as a phrase), streets, and anything you add.

Dollar amounts, form text, city, state and ZIP stay.

## How it stays safe

- Each page is redrawn as a picture with the areas painted over, in a new PDF.
  Hidden text, form fields, notes, attachments and metadata are not copied. The
  searchable text holds only words you can see in the redacted picture.
- Redacted pages are read again with OCR until nothing sensitive is found. If that
  never happens, no file is written.
- A page that can't be read is blacked out completely.
- The window is served only to this computer, needs a secret made fresh at each start,
  and loads nothing from the internet.

## What it can miss

- Handwriting, stamps, and very faint or poor scans.
- A signature with no printed "signature" label near it.
- Names missing from the list. Drafting relies on the labels printed on the forms, so
  a name that only appears in a letter or statement may not be found.
- Names that end in, or consist of, words from tax headings, such as Royalty or Holding.
- Streets without a word like St or Ave, away from an address label
  ("4821 Broadway"). Check yours is on the list.
- A business name shortened or split in an unusual way.
- Facts that identify you indirectly: employer, occupation, city, exact income.
- State returns and other forms may use layouts it has not seen. Check them closely.

Private lists (`*.private.toml`) hold real personal data. Never upload them. Git ignores
them and all PDFs.

## Documentation

| | |
|---|---|
| [How-To guide](docs/HOW-TO.md) | Install and use it, step by step |
| [How it is built](docs/ARCHITECTURE.md) | The design, for contributors and the curious |
| [Security](SECURITY.md) | What it protects against, and reporting a leak privately |
| [Contributing](CONTRIBUTING.md) | Setting up, adding a form, the rules |
| [Changelog](CHANGELOG.md) | What changed |

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [how it is built](docs/ARCHITECTURE.md). Report a missed redaction privately, as
[SECURITY.md](SECURITY.md) explains. **Never attach a real tax document to an issue.**

## License

[AGPL-3.0-or-later](LICENSE). Tax PDF Redactor uses [PyMuPDF](https://pymupdf.readthedocs.io/)
(AGPL-3.0) to read and write PDFs, and runs [Tesseract](https://github.com/tesseract-ocr/tesseract)
(Apache-2.0) to read scans.
