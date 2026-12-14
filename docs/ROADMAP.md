# doctools roadmap

Work plan for growing doctools from 3 tools to a full offline document suite (~50 tools).
Everything stays offline: files are processed on this computer and never uploaded.

> Builds on [PR #1](https://github.com/maestroohk/doc-tools/pull/1) (scan splitting, OCR and the
> tool-gallery UI). The tool registry, `/tools/<slug>` pages and shared components referenced below
> come from that PR.

**Contents:** [How every tool is built](#how-every-tool-is-built) ·
[Phases at a glance](#phases-at-a-glance) · [Phase 0](#phase-0--foundations) ·
[Phase 1](#phase-1--quick-wins-on-existing-libraries) · [Phase 2](#phase-2--scans) ·
[Phase 3](#phase-3--edit--annotate) · [Phase 4](#phase-4--security--privacy) ·
[Phase 5](#phase-5--convert) · [Phase 6](#phase-6--word--excel) ·
[Phase 7](#phase-7--automation) · [Dependencies](#dependencies) · [Risks](#risks-and-open-questions)

---

## How every tool is built

Each tool is the same four pieces, so the terminal and the web UI always behave the same:

| # | Piece | Where |
|---|-------|-------|
| 1 | Logic, no argument parsing | `doctools/<format>/operations.py` (or its own module, like `ocr.py`) |
| 2 | Terminal command | `doctools/<format>/cli.py` → `doctools pdf <command>` |
| 3 | HTTP route that runs the command | `web/app/api/<format>/<name>/route.ts` |
| 4 | Registry entry + screen | `web/lib/tools.ts` (`TOOLS`) and `web/components/ToolView.tsx` |

**Definition of done for every tool**

- [ ] `--help` text and a README example
- [ ] Never modifies the source file; refuses to overwrite output without `--force`
- [ ] Works on password-protected PDFs (`-p`)
- [ ] pytest covering the happy path plus one error case (see Phase 0)
- [ ] Web screen uses the shared dropzone, password prompt and status line
- [ ] Clear message when an optional dependency is missing (as OCR does for Tesseract)
- [ ] Tried in the browser on a real scanned PDF and a text PDF

**Effort:** **S** ≈ half a day · **M** ≈ 1–2 days · **L** ≈ 3+ days (one person, including tests).

---

## Phases at a glance

| Phase | Theme | Tools | Effort | Needs installing |
|-------|-------|-------|--------|------------------|
| 0 | Foundations | tests, multi-file + sortable UI, job progress | M–L | — |
| 1 | Quick wins | 15 | mostly S | — |
| 2 | Scans | 7 | S–L | `opencv-python-headless`, `zxing-cpp` |
| 3 | Edit & annotate | 7 | M–L | — |
| 4 | Security & privacy | 5 | S–L | `pyHanko` |
| 5 | Convert | 8 | M–L | LibreOffice, `pdfplumber` (Ghostscript already present) |
| 6 | Word & Excel | 6 | S–M | `python-docx`, `openpyxl` (already declared extras) |
| 7 | Automation | 4 | M–L | — |

Phases 1–2 deliver the most value for scanned-document work and should come first. Phases 3–6 are
independent of each other and can run in any order or in parallel.

---

## Phase 0 — Foundations

Do these first; every later tool depends on them.

**Done:** pytest suite, CI, multi-file dropzone, sortable page grid (with multi-select, move to
position and lazy thumbnails for 100+ page files), registry badges. **Still to do:** job progress,
options form helpers, sample-file playground.

| Item | Why | Effort |
|------|-----|--------|
| **pytest suite** + small fixture PDFs in `tests/fixtures/` (text PDF, scanned PDF, rotated page, encrypted PDF) | No automated tests exist; 50 tools without them will regress | M |
| **CI on GitHub Actions**: pytest + `npm run typecheck` + `npm run build` | Catch breakage on every PR | S |
| **Multi-file dropzone** component (several PDFs/images, reorderable list) | Merge, Images → PDF, batch, compare | S |
| **Sortable thumbnail grid** (drag to reorder, select, rotate badge) | Reorder, rotate, insert, merge page picker | M |
| **Job progress**: long commands stream progress lines; route returns a job id; UI polls and shows a progress bar + cancel | OCR, shrink and batch jobs take minutes on big files ("Working…" isn't enough) | M |
| **Options form helpers** (number/select/checkbox rows with presets) | Most tools are "file + a few options" | S |
| **Registry additions**: `status: "new" \| "beta"`, `requires: ["tesseract"]` so the gallery can badge tools and explain missing dependencies | Discoverability as the list grows | S |
| **Sample-file playground**: a "try with a sample" link on each tool, using fixture files | Fast manual testing and demos | S |

---

> **Status (Dec 2026):** Phase 1 is complete, and so is most of Phase 2; Crop, Resize, Permissions, Tables
> and PDF/A from later phases are done too. Added beyond the plan: **Remove watermark** (Edit) and
> **Fix phone scans** (Scans: flattens photos of pages, evens out sizes, flags blurry pages).
> Second round: **Fill & sign**, **Fill PDF forms** (incl. one PDF per spreadsheet row), **Flatten**,
> **Compare PDFs**, **Redact** (real removal, verified), **PDF to Word** (built in, no `pdf2docx`),
> **Scans to Word or Markdown** (OCR to .docx/.md/.txt with copy buttons), and progress bars with
> Cancel on every slow tool.
> Tools now live in their own modules with plug-in commands (`doctools/pdf/commands/`); see
> [ADDING_A_TOOL.md](ADDING_A_TOOL.md).

## Phase 1 — Quick wins on existing libraries

Uses only `pypdf`, `pypdfium2` and `Pillow`, which are already dependencies.

| Tool | Slug / command | Category | What it does | Effort |
|------|----------------|----------|--------------|--------|
| ~~Merge PDFs~~ ✓ done | `merge` / `pdf merge` (exists) | Organize | Drop several PDFs, reorder files and pages, save one PDF | S (UI only) |
| ~~Reorder pages~~ ✓ done | `reorder` / `pdf reorder` (exists) | Organize | Drag thumbnails into a new order | S (UI only) |
| ~~Rotate pages~~ ✓ done | `rotate` / `pdf rotate` (exists) | Organize | Rotate one, some or all pages | S (UI only) |
| ~~Split PDF~~ ✓ done | `split` / `pdf split` (exists) | Organize | By ranges, every N pages, or at bookmarks (`--bookmarks`: new) | S |
| ~~Insert / duplicate pages~~ ✓ done | `insert` / `pdf insert` | Organize | Add blank pages or pages from another PDF at a position; duplicate pages | S |
| ~~Remove blank pages~~ ✓ done | `remove-blank` / `pdf remove-blank` | Scans | Detect near-empty pages (ink coverage threshold on a low-DPI render) and drop them; preview before saving | S |
| ~~Images → PDF~~ ✓ done | `images-to-pdf` / `pdf from-images` | Scans | JPG/PNG/HEIC* → one PDF; page size fit/A4/Letter; keep original JPEG bytes when possible | S |
| ~~PDF → text / Markdown~~ ✓ done | `to-text` / `pdf text` (exists) + `--markdown` | Convert | Text per page; Markdown keeps headings/paragraphs heuristically | S |
| ~~Watermark / stamp~~ ✓ done | `watermark` / `pdf watermark` | Edit | Text or image, opacity, angle, position, pages; presets "CONFIDENTIAL", "COPY", "PAID" | M |
| ~~Page numbers, headers, footers~~ ✓ done | `page-numbers` / `pdf number` | Edit | Position, format ("Page {n} of {total}"), start number, skip first page; Bates numbering (`ABC000123`) | M |
| ~~Add / remove password~~ ✓ done | `password` / `pdf protect`, `pdf unlock` (exist) | Security | UI for existing commands | S (UI only) |
| ~~Remove metadata~~ ✓ done | `clean-metadata` / `pdf strip` | Security | Remove author, producer, XMP, document info, thumbnails, JavaScript, attachments (each optional) | S |
| ~~Document info~~ ✓ done | `info` / `pdf info` (exists) + `--deep` | Inspect | Page sizes, fonts, images, which pages are scanned vs text, encryption, metadata | S |
| ~~Extract images / attachments / links~~ ✓ done | `extract` / `pdf extract` | Inspect | Embedded images (original bytes), file attachments, and a CSV of links; as a .zip | S |
| ~~Bookmarks / table of contents~~ ✓ done | `bookmarks` / `pdf bookmarks` | Inspect | View/edit outline; import/export as text; auto-create from headings | M |

\* HEIC needs `pillow-heif`; optional.

---

## Phase 2 — Scans

| Tool | Slug / command | What it does | Library | Effort |
|------|----------------|--------------|---------|--------|
| ~~Clean up scans~~ ✓ done | `clean-scan` / `pdf clean` | Deskew (straighten), crop dark scanner borders, despeckle, optional black-and-white; per-page before/after preview | `opencv-python-headless` | L |
| ~~Shrink scans~~ ✓ done | `compress` / `pdf compress` | Recompress embedded images to a target DPI and JPEG quality; presets (Email ~1 MB, Screen, Print); shows before/after size | `pypdfium2` + `Pillow` (+ Ghostscript option) | M |
| ~~Split book spreads~~ ✓ done | `split-spreads` / `pdf split-spreads` | Cut two-page landscape scans into single portrait pages, auto-detecting the gutter | `Pillow` / `opencv` | M |
| ~~Auto-split document stacks~~ ✓ done | `split-stack` / `pdf split-stack` | One long scan of many documents → separate PDFs, split at blank separator pages or barcode/QR cover sheets; name files from QR text | `zxing-cpp` | M |
| ~~Read barcodes & QR codes~~ ✓ done | `barcodes` / `pdf barcodes` | List every barcode/QR per page (type, value, position) as a table/CSV | `zxing-cpp` | S |
| OCR improvements | `ocr` (exists) | Language-pack manager in the UI; `--deskew` (uses Clean up); OCR to plain `.txt` / `.docx`; confidence report | Tesseract | M |
| Scan to PDF/A | `pdfa` (see Phase 5) | Archive-ready output after OCR, one click | Ghostscript | — |

---

## Phase 3 — Edit & annotate

| Tool | Slug / command | What it does | Effort |
|------|----------------|--------------|--------|
| ~~Add text / image / signature~~ ✓ done | `edit` / `pdf overlay` | Click on a page to place text boxes, images or a drawn/uploaded signature; save flattened | L |
| ~~Fill PDF forms~~ ✓ done | `fill-form` / `pdf form fill` | Show form fields as inputs; fill from the UI or a JSON/CSV file | M |
| ~~Flatten forms & annotations~~ ✓ done | `flatten` / `pdf flatten` | Bake fields and annotations into the page so they can't be edited | S |
| Highlight & comment | `annotate` / `pdf annotate` | Highlight text, sticky notes, list/remove existing comments | L |
| ~~Crop / trim margins~~ ✓ done | `crop` / `pdf crop` | Drag a crop box, or auto-trim white margins; apply to pages | M |
| ~~Resize pages~~ ✓ done | `resize` / `pdf resize` | Letter ↔ A4 ↔ custom, fit or fill | S |
| N-up & booklet | `n-up` / `pdf nup` | 2/4/6/9 pages per sheet; booklet imposition for fold-and-staple printing | M |
| ~~Compare PDFs~~ ✓ done | `compare` / `pdf compare` | Text diff per page plus visual overlay diff of renders; summary of changed pages | L |

---

## Phase 4 — Security & privacy

| Tool | Slug / command | What it does | Library | Effort |
|------|----------------|--------------|---------|--------|
| ~~Permissions~~ ✓ done | `permissions` / `pdf permissions` | Owner password with no-print / no-copy / no-edit flags | `pypdf` | S |
| ~~Redact~~ ✓ done | `redact` / `pdf redact` | Draw boxes or select text; **removes** the underlying text and image pixels (not just a black box), then verifies nothing remains | `pypdfium2` + rewrite | L |
| Auto-redact patterns | `redact` + `--patterns` | Find emails, phone numbers, ID/account numbers, custom regex; review list before applying | — | M |
| Check signatures | `verify-signature` / `pdf signatures` | List digital signatures, signer, time, whether the document changed after signing | `pyHanko` | M |
| Sign digitally | `sign` / `pdf sign` | Sign with a local certificate (.pfx); visible signature box optional | `pyHanko` | M |

Redaction needs the most care: test that extracted text, copied text and embedded images no
longer contain the redacted content.

---

## Phase 5 — Convert

| Tool | Slug / command | Direction | Library / program | Effort |
|------|----------------|-----------|-------------------|--------|
| Office → PDF | `office-to-pdf` / `convert to-pdf` | Word, Excel, PowerPoint, ODF → PDF | LibreOffice (headless) | M |
| Word → PDF | (same) | `.docx` → PDF | LibreOffice | — |
| ~~PDF → Word~~ ✓ done | `pdf-to-word` / `convert pdf-to-docx` | PDF → `.docx` (text PDFs; scans go through OCR first) | `pdf2docx` | L |
| ~~Tables → Excel / CSV~~ ✓ done | `tables` / `pdf tables` | Detect tables in a PDF and export each to a sheet | `pdfplumber` | M |
| Excel / CSV → PDF | (Office → PDF) | Sheets → PDF with fit-to-width | LibreOffice | — |
| HTML / Markdown → PDF | `html-to-pdf` / `convert html` | Pages or Markdown notes → PDF | headless Chromium (Playwright) or LibreOffice | M |
| ~~PDF → PDF/A~~ ✓ done | `pdfa` / `pdf pdfa` | Archive format (PDF/A-2b) with validation report | Ghostscript (installed) | M |
| PDF → images | (exists as Split into scans) | — | — | — |

LibreOffice is a large one-time install (`winget install TheDocumentFoundation.LibreOffice`); the
registry's `requires` field will explain this in the UI, as OCR does for Tesseract.

---

## Phase 6 — Word & Excel

Adds the `word` and `excel` formats described in the README (`doctools word ...`, `doctools excel ...`).

| Tool | Command | What it does | Effort |
|------|---------|--------------|--------|
| Find & replace across Word files | `word replace` | Replace text in many `.docx` files at once, keeping formatting; preview matches | M |
| Mail merge | `word merge` | Word template with `{{fields}}` + Excel/CSV rows → one document per row (or one combined), optional PDF output | M |
| Extract text from Word | `word text` | Text / Markdown from `.docx` | S |
| Merge / split workbooks | `excel merge`, `excel split` | Combine sheets from many files; split a sheet into files by a column value | M |
| Clean CSV | `excel clean` | Fix encodings, delimiters, header rows, blank rows, trimmed cells | S |
| Excel ↔ CSV | `excel convert` | Export sheets to CSV, import CSVs to one workbook | S |

---

## Phase 7 — Automation

| Item | What it does | Effort |
|------|--------------|--------|
| **Batch mode** | Run any tool on many files or a whole folder; results as a .zip with a summary | M |
| **Recipes** | Save a chain such as "Clean up → OCR → Shrink → Page numbers" and run it in one click (and as `doctools run recipe.json`) | L |
| **Watched folder** | Process whatever lands in a folder with a recipe, writing results to an output folder | M |
| **Windows integration** | "Send to doctools" in Explorer's right-click menu; desktop shortcut that starts the local server and opens the browser | M |

---

## Dependencies

| Dependency | Phase | Kind | Installed here? |
|------------|-------|------|-----------------|
| `pypdf[crypto]`, `pypdfium2`, `Pillow` | now | pip | yes |
| Tesseract | now (OCR) | program | yes |
| `opencv-python-headless` | 2 | pip | no |
| `zxing-cpp` | 2 | pip | no |
| `pillow-heif` (optional) | 1 | pip | no |
| `pyHanko` | 4 | pip | no |
| `pdfplumber`, `pdf2docx` | 5 | pip | no |
| Ghostscript | 2, 5 | program | yes |
| LibreOffice | 5 | program | no |
| Playwright + Chromium (optional) | 5 | pip + browser | no |
| `python-docx`, `openpyxl` | 6 | pip (declared extras) | no |

Optional dependencies go in `pyproject.toml` extras (`pip install -e .[scans]`, `.[convert]`, ...) so
the core install stays small; each tool fails with an install hint when its extra is missing.

---

## Risks and open questions

- **PDF → Word quality.** Complex layouts (columns, tables, forms) won't convert perfectly; set
  expectations in the UI and offer "OCR to plain .docx" as a fallback for scans.
- **Redaction must be real.** A visible black box over still-present text is a privacy leak. Ship
  only with automated checks that the content is gone.
- **Large files.** 200+ page scans can take minutes and lots of memory; Phase 0's job progress and
  page-by-page streaming are needed before Clean up / Shrink / batch.
- **Install footprint.** LibreOffice and Chromium are big; keep them optional and clearly labelled.
- **Licences.** `pyHanko` is MIT and zxing-cpp Apache-2.0. `pdf2docx` is GPL and depends on
  PyMuPDF (AGPL); Ghostscript is AGPL (used as an external program, not linked). Fine for personal
  and internal use; review before redistributing doctools.
- **Decide:** keep everything in one web app vs. a desktop wrapper later (Phase 7 Windows
  integration covers most of the need without one).

## Suggested order

1. Phase 0 (tests, CI, multi-file + sortable UI, job progress)
2. Phase 1 UI-only tools for commands that already exist: Merge, Reorder, Rotate, Split, Passwords
3. Images → PDF, Remove blank pages, Shrink scans, Clean up scans
4. Watermark, Page numbers, Remove metadata, Document info
5. Phases 3–6 by need; Phase 7 once ~20 tools exist
