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

Run `doctools pdf <command> --help` for every option.

OCR needs the free [Tesseract](https://github.com/tesseract-ocr/tesseract) engine, installed once:

```powershell
winget install UB-Mannheim.TesseractOCR
```

doctools looks for `tesseract` on PATH and in the usual install folders; set `DOCTOOLS_TESSERACT`
to point at another `tesseract.exe`. Pages that already contain text are skipped unless `--redo`.

## Web UI

A Next.js app in `web/`. The home page lists every tool as a card, grouped by category, with search;
each tool has its own page at `/tools/<name>`, and the sidebar (press `/` to search) jumps between them.

| Tool | What it does |
|------|--------------|
| Merge PDFs | Drop several PDFs (each can have its own password), put pages in any order, leave pages out, save one PDF |
| Remove or keep pages | Click thumbnails (Shift-click for a range) or type pages; remove them or keep only them |
| Split into scans | One file per page as a `.zip`: original scan images (fastest, exact quality), JPG/PNG at 150–600 DPI, or one PDF per page |
| Make searchable (OCR) | Adds an invisible text layer to scanned pages and previews the recognised text |

Page grids are built for long documents: thumbnails load only as they scroll into view, an
S / M / L switch sets thumbnail size, and in Merge you can select pages (Shift-click for a range)
and move them to the start, the end or any position without dragging. Password-protected PDFs
prompt for the password. Everything runs on `localhost`; the server calls the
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
  cli.py          entry point; lists the supported formats
  common.py       page/range parsing and output-path rules shared by all formats
  errors.py
  pdf/
    operations.py PDF logic, no argument parsing (reusable from other code)
    ocr.py        OCR text layer via Tesseract
    cli.py        `doctools pdf ...` commands
web/
  app/api/pdf/    HTTP routes that run `python -m doctools pdf ...`
  app/tools/[slug] one page per tool
  components/     tool screens (PdfMerge, PdfPagePicker, PdfScanSplitter, PdfOcr), shared parts
                  (SortablePages, MultiFileDropzone, LazyThumb, TileSize), Sidebar, ToolGallery, ToolView
tests/            pytest suite
  lib/tools.ts    the list of tools: names, categories, search keywords
  lib/thumbs.ts   on-demand page thumbnails shared by every page grid
  lib/            doctools runner, page-range helpers, shared PDF preview hook
```

## Adding a tool to the web UI

1. Add the logic as a `doctools` command (so the terminal gets it too) and an HTTP route in `web/app/api/`.
2. Add an entry to `TOOLS` in `web/lib/tools.ts` (pick a category, or add one to `CATEGORIES`).
3. Map its slug to its component in `web/components/ToolView.tsx`.

The home page, sidebar, search and `/tools/<slug>` page pick it up automatically.

## Adding a format (e.g. Word)

1. Create `doctools/word/operations.py` with the document logic and `doctools/word/cli.py` with a `register(formats)` function, following `doctools/pdf`.
2. Export `register` from `doctools/word/__init__.py`.
3. Add the module to `FORMATS` in `doctools/cli.py`.
4. Its library is already declared as an optional extra: `pip install -e .[word]` (or `.[excel]`).
