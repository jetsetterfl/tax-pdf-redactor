# How to use Tax PDF Redactor

Tax PDF Redactor blacks out personal details in a tax return, so you can share the PDF with an
AI assistant (or anyone else) without giving away who you are. You don't need any
technical background to use it.

![The same page before and after redaction](images/before-after.png)

**Contents:** [What it does](#what-it-does) · [Is it safe?](#is-it-safe) ·
[Set up once](#set-up-once) · [Start and stop](#start-and-stop) ·
[Redact a return](#redact-a-return) · [Before you upload](#before-you-upload) ·
[How it works](#how-it-works) · [What it can miss](#what-it-can-miss) · [Problems](#problems)

## What it does

You give it a PDF. It finds the private details, shows you the list, and makes a new
PDF with them blacked out. Your original is never changed.

| Hidden | Left visible |
|---|---|
| Names of everyone on the return (the first two letters stay, unless you choose a label) | Income, tax and other dollar amounts |
| Social Security numbers (the last 4 digits stay, unless you choose to hide them) | Form names, line labels and tax years |
| Bank routing and account numbers | City, state and 5-digit ZIP |
| Street addresses, phone numbers, emails | Occupation and filing details |
| Dates of birth, PINs and signature areas | Employer, bank and firm names, unless you tick them |
| The business or trust a return or K-1 is about | Your share of income, capital and distributions |
| Employer ID numbers and preparer IDs | |

It handles personal returns (Form 1040, W-2, 1099), **Schedule K-1** from partnerships, S
corporations and trusts, and **business returns** (Forms 1065, 1120, 1120-S and 1041).

Each black box says what was there. Names show their first two letters, such as
`Ma*** Ok***`, so you can still tell whose return it is. Very short names show only one.

## Is it safe?

- **Your return stays on your computer.** The page opens in your web browser, but it is
  served by your own computer. Nothing is uploaded.
- **The internet is used only to set it up.** The first start downloads a PDF component, and
  Python if you don't have a suitable version. After that, only an update downloads anything.
- **Nothing is saved until you press Save.** Until then the return is only in memory, and
  stopping Tax PDF Redactor clears it.
- **Black boxes can't be lifted.** The new PDF holds pictures of the redacted pages, so
  there is no hidden text underneath to copy.

Tax PDF Redactor does the finding, but **you are the final check**. No tool catches everything.

## Set up once

You copy Tax PDF Redactor's files to your computer and run them there. You need three free
helpers: **Git** copies the files, **uv** runs the program, and **Tesseract** reads text from
scanned pages. Pick one way.

### Let an AI assistant set it up

An assistant that can run commands on your computer, such as Claude Code, Codex or Cursor, can
follow the steps below for you. Copy the [instructions to paste in](../README.md#let-an-ai-assistant-set-it-up)
from the README.

**Don't give the assistant your original return.** It may be able to read files on your computer.
Choose the PDF yourself on the Tax PDF Redactor page, and share only the redacted copy, after
checking every page.

### Set it up yourself

Follow the steps for your computer, then [copy the files](#copy-the-files).

#### Mac

These come from [Homebrew](https://brew.sh). If you don't have it, install it first with the
command on its page. It asks for your Mac's password, and sets up Git too. Follow what it says at
the end, then open a new **Terminal** window and run:

```bash
brew install uv tesseract
```

#### Windows

Open **PowerShell** from the Start menu and run these one at a time:

```powershell
winget install --id Git.Git
```

```powershell
winget install --id astral-sh.uv
```

```powershell
winget install --id UB-Mannheim.TesseractOCR
```

Then sign out of Windows and back in, so it notices the new programs.

#### Linux

Install uv from [its instructions](https://docs.astral.sh/uv/getting-started/installation/).
Then, on Debian or Ubuntu:

```bash
sudo apt install git tesseract-ocr zenity
```

On Fedora, use `sudo dnf install git tesseract zenity`. `zenity` shows the file window. It's
optional: without it, results go to your browser's download folder.

#### Copy the files

In a new Terminal or PowerShell window, run:

```bash
cd ~
git clone https://github.com/jetsetterfl/tax-pdf-redactor.git
```

This makes a folder called `tax-pdf-redactor` in your home folder.

**To update later,** stop Tax PDF Redactor, run `git pull` in that folder, and start it again.

## Start and stop

| | Start | Stop |
|---|---|---|
| **Mac** | `scripts/mac/start.sh` | `scripts/mac/stop.sh` |
| **Windows** | `scripts\windows\start.bat` | `scripts\windows\stop.bat` |
| **Linux** | `scripts/linux/start.sh` | `scripts/linux/stop.sh` |

In a new Terminal or PowerShell window, go to the folder first, then type the start command:

```bash
cd ~/tax-pdf-redactor
```

If you put it somewhere else, type `cd` and a space, drag the folder onto the window, and press Return.

**On Windows,** you can also open `scripts`, then `windows`, in the folder and double-click
`start.bat` or `stop.bat`. If a blue "Windows protected your PC" box appears, and you copied the
files from the official repository, press **More info**, then **Run anyway**.

The first start takes longer, because it downloads the PDF component, and Python if you don't have
a suitable version.

## Redact a return

**1. Start Tax PDF Redactor** as shown above. Your browser opens the Tax PDF Redactor page. If you close it
by accident, start it again to get the page back.

**2. Choose the PDF.** Press **Choose PDF** and pick the file in the window that opens. If
a Mac asks whether Terminal may access the folder, press Allow. You can also drop the
file on the page. Allow up to 5 seconds per page, or 12 for a
scan, and longer on a slow or busy computer. If the PDF is locked, you'll be asked for its password.

**3. Check the list.** The list is on the left and your return is on the right. Everything
marked yellow will be hidden. Page through the return and look for anything private that isn't
yellow. The full check afterwards looks harder, so it may hide more than you see here.

- *People:* is everyone there and spelled as printed? Click a name to see where it appears.
  Under it you see who the person is, such as the taxpayer, a dependent or the preparer. If it says
  **Not found on the return**, check the spelling. A name that runs over two lines can say this too, and
  is usually still hidden. The black label is what will be shown
  instead. Press **Change** and untick **Show the first letters** to use a label of your own,
  such as `Child A`. That is more private, and worth doing for children.
- *Businesses and trusts:* the business a return or K-1 is about. It's hidden wherever the
  name appears.
- **Don't hide** takes an entry off the list, so it may stay visible. **Undo** brings it back.
- *Something missing?* Add a person, a business or any other text, such as a username or an
  account nickname.
- *Employers, payers and firms:* tick **Hide** for any you don't want seen. When you click one that
  isn't ticked, a dashed outline on the return shows where it stays visible.
- *Hidden automatically:* SSNs, account numbers, phones and similar need nothing from you.
  Press **Change this** to leave a kind visible, or to choose **Hide every SSN digit** if you
  don't need the last 4 to tell people apart.

Then press **Redact this PDF**.

**4. Look through every page.** You see one redacted page at a time. Read it, and press
**This page looks right** to tick it off and go to the next. The numbers on the left show
which pages are checked, and a yellow number means there's something to look at closely.
Press **Larger** if the print is small.

- **This name is still showing**, in red, means a name on the return isn't on your list,
  often because of a spelling mistake. Press **Hide this name** to fix the list.
- **Look closely here** says what Tax PDF Redactor couldn't do or isn't sure about on this page.
- **Still see something?** Drag a box over it, or type it to hide it on every page.

Mark everything you find first, then press **Apply changes** once. That checks the return
again and brings you back to the same page. Pages that changed need another look. To remove
a box, press its ×, then apply again.

Open **All hidden items** for the full report. Click a page number to go there, or a column
heading to sort.

If you save before checking every page, you'll be told which ones are left. **Stop** ends
long work and keeps your last result.

**5. Save.** Press **Save redacted PDF**. It goes in the same folder as the original, with
`Redacted_` in front of its name: `2025 return.pdf` becomes `Redacted_2025 return.pdf`.
Any name or number in the file name itself is shortened or removed.

- If you dropped the file on the page, you'll be asked for a folder, because a web page
  isn't told where a dropped file came from.
- If you change something and save again before closing the return, the new copy replaces
  the last one. If an older copy was already there, it's kept and the new one gets a number,
  such as `Redacted_2025 return_2.pdf`. Delete old copies so you don't share the wrong one.
- The original is never touched.

**Save this report** puts a copy of the report in the same folder. It never contains the
hidden text, but it does show what was left visible: first letters of names, the last 4
digits of SSNs, and labels you typed. Keep it private too.

**6. Stop Tax PDF Redactor** when you're finished, with the stop script for your computer.

## Before you upload

- [ ] I opened the saved file and looked at every page.
- [ ] The file name starts with `Redacted_`. The original is right beside it, so it's easy
      to pick the wrong one.
- [ ] If there is more than one redacted copy, I picked the newest.
- [ ] No name, street, SSN, bank number or signature is showing.
- [ ] I checked handwriting, stamps and attached letters closely.
- [ ] I'm comfortable with what's left. First letters, last 4 SSN digits, and the
      employer, job, city and exact income together can still point to a person.

## How it works

1. **Read.** It takes the text stored in the PDF and also reads each page as a picture
   (OCR), which is how scans work. Sideways pages are turned upright, and pages with
   pictures are looked at more closely for sideways and pale text.
2. **Find.** It uses three kinds of clue:
   - *Shape:* `123-45-6789` looks like an SSN, `name@site.com` like an email.
   - *Labels:* the number beside "Routing number", or the name under "Your first name".
   - *The list:* each name or street found once is searched for on every page.
3. **Ask you.** You correct the list before anything is blacked out.
4. **Redraw.** Each page becomes a new picture with the private areas painted over. Form
   fields, comments, attachments and hidden details such as the author are left behind.
5. **Check.** It reads the redacted pages again and hides anything it still finds. If a
   page never comes out clean, it gives you no file rather than an unsafe one. A page it
   can't read at all is blacked out completely.

## What it can miss

- **Handwriting,** stamps, and very faint or blurry scans
- **Names that appear only in letters or statements,** away from a form's name boxes
- **Signatures** with no printed "signature" label nearby
- **Names that are also everyday words,** such as Will, Grant or An, when printed in small
  letters away from the rest of the name
- **Names that end in, or consist of, words from tax headings,** such as Royalty Holding. They look
  just like a heading, so check that anyone with such a name is on the list in full
- **A 4-digit PIN** printed again without the word "PIN" beside it
- **Unusual street names** with no "St" or "Ave", away from an address box

For any of these, add the text to the list or drag a box over it.

It is built for US tax forms. It has been tested on official 2026 IRS forms filled with
invented data: Form 1040 with Schedules B, C and E, W-2, 8879, 1065, 1120, 1120-S, 1041 and
their K-1s. (The blank Form 1120 was the 2025 one.) Form 1099 was tested on imitations. Tax
software prints its own layouts, and state returns and other forms look different, so check
extra carefully the first time you use it on each kind.

## Problems

| What you see | What to do |
|---|---|
| "uv is needed" or "Tesseract is needed" | Run the command in [Set up once](#set-up-once) |
| "Another PDF was opened in a different window" | Tax PDF Redactor handles one return at a time. Use the newest window, or choose the PDF again |
| "This window has expired" | Run the start script again |
| "Tax PDF Redactor was closed" | Run the start script and choose the PDF again |
| On a Mac: "macOS blocked access to that folder" | In System Settings, open Privacy & Security, then Files and Folders, and allow the folder for Terminal |
| "An older version of Tax PDF Redactor is still running" | Run the stop script, then start again |
| The file window doesn't appear | It may be behind your browser. Move the browser window aside |
| "Not a readable PDF" | Open the file in any PDF viewer, print or export it as a new PDF, and use that copy |
| "The replacement label … contains something on your list" | Change that person's black label to something neutral, such as `Child A`, or tick **Show the first letters** |
| "Pages … still show sensitive text" | No file was made. Save a copy of the PDF without that page and redact the copy |
| Too much is hidden | Edit the list, or untick a kind under *Hidden automatically* |

Prefer typing commands, or have a whole folder to do? See the [README](../README.md).
