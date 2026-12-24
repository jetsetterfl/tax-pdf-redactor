# Contributing

Thank you for helping. One rule comes before everything else:

> **Never put a real tax document, private list, report or screenshot of one in an issue,
> pull request or test.** Git keeps every version, so a file deleted later is still public.

All people, businesses and numbers in the tests are invented. Keep it that way.

## Set up

Install [uv](https://docs.astral.sh/uv/) and Tesseract (see the
[How-To guide](docs/HOW-TO.md#set-up-once)), then:

```bash
uv sync
uv run pytest
```

## Adding a form or fixing a miss

1. Draw the layout with invented values in `tests/` (see `test_business.py`).
2. Assert that private values are gone **and** that amounts are still there.
3. Test it typed and scanned. OCR reads poor scans in surprising ways.
4. Watch the test fail, then change the code.

`tests/test_irs_forms.py` fills official blank IRS forms with invented values and checks every
box, typed and scanned. The forms are not in the project, so fetch them once (it skips without them):

```bash
uv run python tools/get_irs_forms.py
uv run pytest tests/test_irs_forms.py
```

When unsure, hide too much rather than too little, and tell the user about it in
`open_questions`. If a page can't be checked, no file should be produced.

## Where things are

[How Tax PDF Redactor is built](docs/ARCHITECTURE.md) explains the design and the rules the code must
keep.

| File | Job |
|---|---|
| `redactor.py` | Reads pages, finds private details, redraws the PDF; also the command line |
| `app.py`, `ui.html` | The local page |
| `dialogs.py` | The file window on Mac, Windows and Linux |
| `launch.py`, `scripts/` | Start and stop |

Before a pull request, run `uv run pytest` and `python tools/check_private_files.py`.
Contributions are accepted under the project's license, AGPL-3.0-or-later.
