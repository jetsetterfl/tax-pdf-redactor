# Security

## Report a leak or vulnerability privately

A **missed redaction**, or any way for private data to leave the computer, is a security
problem. Please don't open a public issue for it. On GitHub, open the **Security** tab and
choose **Report a vulnerability**.

**Never send a real tax document, private list or saved report,** even privately. Describe
the layout instead, with invented values:

- the form and year, and the label printed beside or above the value
- whether the PDF was typed, filled in on screen, or scanned
- what the value looked like, such as "nine digits with spaces, one per box"
- your operating system and Tax PDF Redactor version

## What Tax PDF Redactor protects against

- Private text left in the saved PDF: hidden text, form fields, comments, attachments and
  document details. Each page is redrawn as a picture in a new file. The searchable text in
  it holds only words that can be seen in that picture, so text someone had already covered
  does not come back.
- Other websites reaching the local page. It listens only on `127.0.0.1`, checks the
  address it was called by, and needs a secret made fresh at each start.
- Losing files. The original is never written to, even through a link, and an earlier result
  is kept rather than replaced.
- Accidental copies. Documents stay in memory until you save, and nothing is logged.

## What it does not protect against

- **Details it does not recognise,** such as handwriting. People must check every page.
- **Indirect clues.** Income, employer, city, first letters of names and the last 4 digits
  of an SSN can identify someone when combined.
- **Other programs, or other people, using your account** on the same computer.
- **Files you already shared,** and backups or cloud folders that copy what you save.
- **Harmful PDFs.** Open only documents you trust, and keep the PDF library up to date.

## Reviews

Before the first release, a separate AI reviewer attacked the code using invented documents.
Another then read the finished code. Nearly all of their findings have tests, in
`tests/test_review.py`. No person or security firm has audited Tax PDF Redactor.

Only the latest version gets fixes.
