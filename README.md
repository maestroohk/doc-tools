# doc-tools

Offline command-line tools to read and modify documents. Files are processed locally and never uploaded.

| Format | Status    |
|--------|-----------|
| PDF    | Available |
| Word   | Planned   |
| Excel  | Planned   |

## Install

```powershell
pip install -e .
```

This adds a `doctools` command. Without installing, run `python -m doctools` from this folder instead.

## PDF

Page numbers are 1-based: `3`, `2,5`, `4-9`, `10-` (to the end), `-3` (pages 1 to 3).
The source file is never changed. Output defaults to `<name>-<action>.pdf` next to the source,
and an existing file is only overwritten with `--force`. Add `-p <password>` for encrypted PDFs.

```powershell
doctools pdf info report.pdf
doctools pdf text report.pdf --pages 1-2
doctools pdf text report.pdf -o report.txt

doctools pdf remove report.pdf "3,5-7"
doctools pdf keep report.pdf "1-4" -o summary.pdf
doctools pdf reorder report.pdf "3,1-2,4-"
doctools pdf rotate report.pdf 90 --pages 2

doctools pdf merge a.pdf b.pdf@1-3 c.pdf -o combined.pdf
doctools pdf split report.pdf                    # one file per page
doctools pdf split report.pdf --every 5
doctools pdf split report.pdf --ranges "1-3;4-8;9-"

doctools pdf protect report.pdf "s3cret"
doctools pdf unlock locked.pdf -p "s3cret"
```

Run `doctools pdf <command> --help` for every option.

## Layout

```
doctools/
  cli.py          entry point; lists the supported formats
  common.py       page/range parsing and output-path rules shared by all formats
  errors.py
  pdf/
    operations.py PDF logic, no argument parsing (reusable from other code)
    cli.py        `doctools pdf ...` commands
```

## Adding a format (e.g. Word)

1. Create `doctools/word/operations.py` with the document logic and `doctools/word/cli.py` with a `register(formats)` function, following `doctools/pdf`.
2. Export `register` from `doctools/word/__init__.py`.
3. Add the module to `FORMATS` in `doctools/cli.py`.
4. Its library is already declared as an optional extra: `pip install -e .[word]` (or `.[excel]`).
