# How Tax PDF Redactor is built

For contributors, and anyone who wants to check what the code does with their data. For
using it, see the [How-To guide](HOW-TO.md).

## The parts

```text
scripts/<system>/start, stop
        |
    launch.py ----- starts and stops ----> app.py  (local web server, 127.0.0.1 only)
                                             |  \
                         ui.html <-----------+   dialogs.py  (the system's file window)
                                             |
                                          redactor.py  (engine, and the command line)
                                             |  \
                                       PyMuPDF   Tesseract
```

There is no database, account, telemetry or build step. PyMuPDF is the only Python library
it needs, and `uv.lock` fixes its version.

## What happens to a document

| Step | Where | What it does |
|---|---|---|
| Read | `read_document` | Turns form fields and comments into page content, then collects words from the PDF's text and from OCR of the page picture. Turns sideways pages upright. Every page is read a second time with the lines of the form erased (`without_lines`), because Tesseract skips most text in tight boxes. Pages with pictures are also read turned each way and with pale text darkened |
| Draft | `make_draft` | Uses the labels printed on the forms to work out who and what the return is about |
| Review | `ui.html`, or a `.private.toml` file | A person corrects the list |
| Detect | `detect` | Finds what to hide, as rectangles on the page |
| Repeat | `redact_document` | Paints the rectangles, reads the painted page again with OCR, and paints anything still legible, until a pass finds nothing |
| Rebuild | `redact_document`, `add_text` | Makes a new PDF: one picture per page, plus an invisible layer of the words that can still be seen |
| Check | `redact_document` | Searches the finished PDF's text once more |
| Ask | `open_questions` | Lists what it couldn't do or is unsure about |

## Rules the code must keep

1. **Build a new file; never edit the original.** Drawing over a PDF leaves the text
   underneath. Copying nothing means nothing can be left behind.
2. **Paint pixels before compressing the picture,** never as a shape on top.
3. **No safe result, no file.** An error or a failed check produces nothing. A page that
   can't be read is blacked out completely.
4. **Both readings count.** A word is hidden if either the PDF text or the OCR shows it is
   private. A badly recognised hidden layer must not outvote what a person can see.
5. **The searchable layer holds only what can be seen.** The PDF's own text is used for exact
   spelling, but only where OCR of the redacted picture reads the same thing (`kept`). Text
   that was already under a black bar, or white on white, must not come back.
6. **Never write through a link or over someone else's file.** Files are written under a
   temporary name and moved into place (`write_private`), and a name that is taken gets a
   number (`free_name`).
7. **Hide too much rather than too little,** and tell the user when unsure.
8. **Never print, log or report the hidden text.** `Item` holds the replacement label only.

## How things are recognised

- **Patterns** (`PATTERNS`): SSN, EIN, phone, email, street and so on.
- **Labels** (`ADJACENT`): a value beside or just below "Routing number", "PIN" and others.
- **Digits in boxes** (`Row.tokens`, `boxed_noise`): one digit per box, including the noise
  OCR makes of the box lines.
- **People** (`name_hits`): whole names, and each first and last name on its own.
- **Businesses** (`entity_hits`): matched as phrases. Words such as "Partners" and "Capital"
  are printed all over tax forms, so they never match alone.
- **Slanted or sideways text** (`slanted_text`, `other_views`): read along its own direction.
- **Columns** (`Row`): two spaces mark a wide gap, which most patterns will not cross. That
  keeps a line number and an amount from looking like one long number.
- **Values found once** (`seeds`): an SSN, account number or PIN found on one page is
  searched for on all the others.

OCR confuses characters such as `0/O`, `1/l` and `8/B`. `FOLD` treats them as equal when
looking for text that is already known.

## Long returns

Python runs on one core at a time, so drawing and searching the pages one by one keeps Tesseract
waiting. From `MANY_PAGES` pages on, helper processes do that work (`Document.helped`):

- `ask` and `ask_page` give a helper a search or a page to draw. Without helpers they do the
  same work in place, so there is only one version of every step.
- Results are used in page order, and a page is searched again if a page before it taught us a
  number meanwhile. The result is the same as without helpers.
- Each helper holds a copy of the return in memory, and nothing on disk. Helpers end with each job,
  and by themselves if the program that started them is killed.
- If a helper dies, the job stops with an error. If helpers can't be started, the work goes on without.

## The local page

- Listens on `127.0.0.1` only, on a random port.
- Every request except the empty page itself needs a secret, made fresh at each start and
  sent in a header. It reaches the browser after the `#` in the address, a part that
  browsers don't send over the network.
- The `Host` header is checked, so another website can't reach it by pointing its own name
  at this computer.
- A strict content policy blocks anything from outside. The page loads no fonts, scripts or
  pictures from the internet.
- Each document gets its own code. A window showing an earlier one is refused, so its list
  can't be applied to another return.
- One document at a time, held in memory. A refresh keeps your edits; stopping clears all.
- `launch.py` stops the server by asking it to stop, using the secret. It doesn't end
  processes by number unless the server has first proved it is Tax PDF Redactor.

## Tests

| File | Covers |
|---|---|
| `test_redactor.py` | Redaction from start to finish, scans, patterns, hidden content |
| `test_draft.py` | Finding people and streets, the list, the report, file names |
| `test_business.py` | Schedule K-1 and business returns |
| `test_app.py` | The local page's server: access rules and the full flow |
| `test_review.py` | Every finding from the security review before release |
| `test_large_files.py` | Helper processes: same result, stopping, crashes and leftovers |
| `test_platforms.py` | Start and stop scripts, and each system's file window |
| `test_private_files.py` | The guard against committing real documents |

The tests check three things separately: the saved text, a fresh OCR of the result, and for
some cases the pixels themselves, because OCR can miss what a person can still read.
