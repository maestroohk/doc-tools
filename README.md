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

Some tools need optional extras:

| Extra | Install | Used by |
|-------|---------|---------|
| scans | `pip install -e .[scans]` (OpenCV, zxing-cpp) | clean up scans, barcodes, split a scanned stack |
| convert | `pip install -e .[convert]` (pdfplumber, openpyxl) | tables to Excel, Markdown output |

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
doctools pdf split report.pdf --zip              # parts in one report-split.zip

# Scanned PDF -> individual scans (one image per page)
doctools pdf images scan.pdf                     # original scan images, untouched, in scan-scans/
doctools pdf images scan.pdf --format jpg --dpi 200 --pages 2-5
doctools pdf images scan.pdf --zip               # all images in scan-scans.zip

# Make a scanned PDF searchable (OCR): adds an invisible text layer, the scan is untouched
doctools pdf ocr scan.pdf                        # -> scan-searchable.pdf
doctools pdf ocr scan.pdf --lang eng+fra --pages 1-3
doctools pdf ocr-langs                           # installed OCR languages

doctools pdf protect report.pdf "s3cret"
doctools pdf unlock locked.pdf -p "s3cret"
```

More commands, grouped as in the web UI:

```powershell
# Organize
doctools pdf rotate-each report.pdf --angles "1-3:90,5:180"
doctools pdf split-bookmarks book.pdf --zip            # one PDF per chapter
doctools pdf insert report.pdf --blank 1 --at 0        # also --from other.pdf, --duplicate 2,5

# Scans
doctools pdf from-images p1.jpg p2.png -o out.pdf --page-size a4
doctools pdf remove-blank scan.pdf                     # --json to only list them
doctools pdf compress scan.pdf --preset email          # also screen, print
doctools pdf clean scan.pdf --despeckle                # straighten, crop dark edges, remove specks
doctools pdf split-spreads book.pdf --order ltr
doctools pdf barcodes scan.pdf --csv -o codes.csv
doctools pdf split-stack stack.pdf --at code --name-from-code --zip
doctools pdf phone-scan IMG_1.jpg IMG_2.jpg -o scans.pdf --size a4   # flatten, straighten, even page sizes
doctools pdf ocr-export scan.pdf -o scan.docx          # scans or photos -> Word, Markdown (.md) or text

# Edit
doctools pdf watermark report.pdf --text CONFIDENTIAL --opacity 0.25
doctools pdf unwatermark report.pdf                    # --scan to only list what it finds
doctools pdf number report.pdf --format "Page {n} of {total}"
doctools pdf number report.pdf --bates ACME --digits 6
doctools pdf resize report.pdf --size a4
doctools pdf crop report.pdf --auto
doctools pdf place contract.pdf --items items.json     # text, dates, ticks, signature images (Fill & sign)
doctools pdf form-fields form.pdf                      # list form fields; fill with:
doctools pdf fill-form form.pdf --data values.json     # or --csv people.csv for one PDF per row; --flatten
doctools pdf flatten form.pdf                          # bake form fields and comments into the page

# Convert
doctools pdf to-word report.pdf                        # editable .docx (or -o report.md); scanned pages via OCR
doctools pdf to-text report.pdf --format md
doctools pdf tables report.pdf --format xlsx
doctools pdf pdfa report.pdf --level 2b                # needs Ghostscript

# Security
doctools pdf permissions report.pdf --owner-password X --no-print --no-copy
doctools pdf strip report.pdf                          # remove metadata, attachments, scripts...
doctools pdf find-sensitive report.pdf --terms "Jane Doe"   # emails, phones, cards, IBANs, names...
doctools pdf redact report.pdf --find --terms "Jane Doe" --all-matches   # truly removes, then verifies

# Inspect
doctools pdf inspect report.pdf
doctools pdf extract report.pdf --zip                  # images, attachments, links.csv
doctools pdf bookmarks report.pdf --list
doctools pdf compare old.pdf new.pdf --report changes.pdf
```

Run `doctools pdf <command> --help` for every option.

OCR needs the free [Tesseract](https://github.com/tesseract-ocr/tesseract) engine, installed once:

```powershell
winget install UB-Mannheim.TesseractOCR
```

doctools looks for `tesseract` on PATH and in the usual install folders; set `DOCTOOLS_TESSERACT`
to point at another `tesseract.exe`. Pages that already contain text are skipped unless `--redo`.

PDF/A needs [Ghostscript](https://ghostscript.com) (`winget install ArtifexSoftware.GhostScript`,
or `apt install ghostscript`); set `DOCTOOLS_GHOSTSCRIPT` to use a specific `gswin64c.exe`/`gs`.

## Web UI

A Next.js app in `web/`. The home page lists every tool as a card, grouped by category, with search;
each tool has its own page at `/tools/<name>`, and the sidebar (press `/` to search) jumps between them.

| Category | Tools |
|----------|-------|
| Organize pages | Merge PDFs, Remove or keep pages, Reorder pages, Rotate pages, Split PDF (every N pages, ranges, bookmarks), Insert or duplicate pages |
| Scans & OCR | Split into scans, Make searchable (OCR), Scans to Word or Markdown, Images to PDF, Remove blank pages, Shrink PDF, Clean up scans, Fix phone scans, Split book spreads, Read barcodes & QR codes, Split a scanned stack |
| Edit & annotate | Watermark or stamp, Remove watermark, Page numbers (incl. Bates), Resize pages, Crop pages, Fill & sign, Fill PDF forms, Flatten |
| Convert | PDF to Word, PDF to text (plain or Markdown), Tables to Excel/CSV, PDF to PDF/A |
| Security & privacy | Add or remove a password, Restrict printing & copying, Remove hidden data, Redact |
| Inspect | Document info, Extract images & attachments, Bookmarks, Compare PDFs |

Page grids are built for long documents: thumbnails load only as they scroll into view, an
S / M / L switch sets thumbnail size, and in Merge you can select pages (Shift-click for a range)
and move them to the start, the end or any position without dragging. Password-protected PDFs
prompt for the password. Slow tools (OCR, Shrink, scan clean-up, Scans to Word…) show a progress bar
with time left and a Cancel button that stops the work on the server. Recognised and converted text
can be copied straight from the page (all, per page or per paragraph, plain or Markdown). Everything runs on `localhost`; the server calls the
same Python `doctools` package, so the UI and terminal always behave the same.

```powershell
cd web
npm install          # needs npm registry access once; also copies the pdf.js worker into public/
npm run build
npm start            # http://localhost:3100
```

Use `npm run dev` while changing the UI. Python, `pypdf[crypto]`, `pypdfium2` and `Pillow` must be installed
(`pip install -r requirements.txt`). Optional environment variables:

| Variable          | Default                  | Purpose                                   |
|-------------------|--------------------------|-------------------------------------------|
| `DOCTOOLS_PYTHON` | `python`                 | Python executable used to run `doctools`  |
| `DOCTOOLS_ROOT`   | parent folder of `web/`  | Folder that contains the `doctools` package |

## Tests

```powershell
pip install -e .[dev]
python -m pytest
```

Test PDFs (text, scanned, rotated, encrypted) are generated on the fly in `tests/conftest.py`.
OCR tests are skipped when Tesseract is not installed. GitHub Actions runs the tests on Linux and
Windows plus the web typecheck and production build on every push (`.github/workflows/ci.yml`).

## Layout

```
doctools/
  cli.py            entry point; lists the supported formats
  common.py         page/range parsing and output-path rules shared by all formats
  errors.py
  pdf/
    operations.py   core PDF logic (no argument parsing)
    ocr.py, edit.py, cleanup.py, ...   logic for each group of tools
    cli.py          built-in `doctools pdf ...` commands
    cliutil.py      helpers shared by every command
    commands/       plug-in commands: each module registers its own (loaded automatically)
web/
  app/api/pdf/      HTTP routes that run `python -m doctools pdf ...`
  app/tools/[slug]  one page per tool
  components/tools/ one screen per tool; ToolView maps slugs to screens
  components/       shared parts (SortablePages, MultiFileDropzone, LazyThumb, TileSize), Sidebar, ToolGallery
  lib/tools.ts      the list of tools: names, categories, search keywords
  lib/route.ts      helpers for API routes (errors, downloads, field checks, summaries)
  lib/thumbs.ts     on-demand page thumbnails shared by every page grid
tests/              pytest suite, one file per group of tools
```

## Adding a tool

See [docs/ADDING_A_TOOL.md](docs/ADDING_A_TOOL.md): which files a tool owns, the Python and web
conventions, and how tests are written. In short: a logic module, a command module in
`doctools/pdf/commands/`, a test file, an API route, a screen in `web/components/tools/`, and an
entry in `web/lib/tools.ts`. The home page, sidebar, search and `/tools/<slug>` page pick it up automatically.

## Adding a format (e.g. Word)

1. Create `doctools/word/operations.py` with the document logic and `doctools/word/cli.py` with a `register(formats)` function, following `doctools/pdf`.
2. Export `register` from `doctools/word/__init__.py`.
3. Add the module to `FORMATS` in `doctools/cli.py`.
4. Its library is already declared as an optional extra: `pip install -e .[word]` (or `.[excel]`).
