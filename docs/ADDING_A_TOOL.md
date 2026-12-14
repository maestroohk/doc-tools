# Adding a tool

Every tool is built the same way so the terminal and the web UI behave identically, and so several
tools can be built at the same time without editing the same files.

## Files a tool owns

| Piece | File (new, owned by this tool) |
|-------|--------------------------------|
| Logic (no argument parsing) | `doctools/pdf/<area>.py` |
| Command(s) | `doctools/pdf/commands/<area>.py` with `register(sub)`; loaded automatically |
| Tests | `tests/test_<area>.py` |
| HTTP route | `web/app/api/pdf/<slug>/route.ts` |
| Screen | `web/components/tools/<slug>.tsx` (already exists as a placeholder) |
| Screen styles (if needed) | `web/components/tools/<slug>.module.css` |

## Shared files: one-line changes only

- `web/lib/tools.ts`: the tool's entry already exists. When it works, delete its `status: "soon",`
  line (or change it to `status: "new",`). You may adjust its summary or keywords.
- Do **not** edit `web/components/ToolView.tsx`, `README.md`, `docs/ROADMAP.md`, `web/app/globals.css`,
  `pyproject.toml`, `requirements.txt` or `.github/` from a tool branch. If you need a shared change,
  say so in your report instead.
- Avoid editing `doctools/pdf/cli.py` and `doctools/pdf/operations.py`; if you must extend a built-in
  command, keep the edit small and in one place.

## Python conventions

```python
# doctools/pdf/commands/example.py
from doctools.pdf.cliutil import PAGE_HELP, command, load, output
from doctools.pdf import example as ops   # your logic module

def cmd_example(args):
    reader = load(args)                    # handles -p/--password and bad files
    path = output(args, "example")         # <input>-example.pdf, refuses overwrite without --force
    ...
    print(f"Saved {path} (...short summary...)")

def register(sub):
    p = command(sub, "example", "One-line help shown in `doctools pdf --help`", cmd_example)
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
```

- Raise `doctools.errors.DocToolsError("plain message")` for user errors; never print tracebacks.
- Never modify the input file. Output defaults next to the input; `--force` to overwrite.
- Optional libraries (`cv2`, `zxingcpp`, `pdfplumber`, `openpyxl`) are imported inside functions and
  raise a `DocToolsError` with the pip extra to install if missing (`pip install -e .[scans]`).
- External programs (Tesseract, Ghostscript) are found like `doctools/pdf/ocr.py` does, with an
  install hint when missing.
- Long commands report progress with `doctools.progress.step(...)` (a `progress(done, total)` callback):
  it prints the friendly `Step 3 of 10` line to **stderr** plus a machine line
  (`@@progress {"done": 3, "total": 10, "label": "..."}`) that the web UI turns into a progress bar.
- Run external programs through `doctools.proc.run(...)` so Cancel also stops them.
- Use `encoding="utf-8"` for every text file you read or write.

## Tests

- Build fixture PDFs with the helpers in `tests/conftest.py` (`make_text_pdf`, `make_scanned_pdf`,
  `run`, `page_texts`); add new helpers to your own test file, not conftest.
- Cover the happy path, one or two edge cases, and one user error. Skip tests that need an external
  program when it is missing (see `needs_tesseract` in `tests/test_scans.py`).
- `python -m pytest -q` must pass.

## Web conventions

- Route: use `web/lib/route.ts` (`problem`, `fileResponse`, `handleError`, `pdfField`, `text`,
  `isPageSpec`, `stemOf`) and `web/lib/doctools.ts` (`doctools`, `withWorkspace`, `saveUpload`).
  Validate every form field before passing it to the command.
- Screen: reuse the shared parts.
  - One PDF: `usePdfPreview` + `PdfDropzone` + `StatusLine` (`web/lib/usePdfPreview.ts`,
    `web/components/PdfDropzone.tsx`), thumbnails via `LazyThumb` + `useTileSize`/`TileSizeControl`.
  - Several files: `MultiFileDropzone` + `usePdfFiles`; orderable pages via `SortablePages`.
  - Download with `download(response, name)` from `web/lib/usePdfPreview.ts`.
  - Existing class names: `picker`, `toolbar`, `spec`, `summary`, `segmented`, `primary`,
    `link-button`, `grid`, `page`, `status`, `notice`. Look at `components/PdfScanSplitter.tsx` and
    `components/PdfMerge.tsx` as examples.
- Design: flat, calm, no emoji icons, no coloured pills or stripes, no uppercase labels. Use the CSS
  variables in `globals.css` (`--ink`, `--muted`, `--line`, `--surface`, `--accent` for the one main
  action). Sentence case everywhere.
- `npx tsc --noEmit` in `web/` must pass. In a fresh worktree, copy `web/next-env.d.ts` from the main
  checkout first (it is gitignored) or CSS-module imports won't typecheck; don't commit it.
- Summaries: commands print `Saved <path> (<summary>)`; routes read it with `summaryOf(stdout)` from
  `web/lib/route.ts` (summaries may contain brackets) and send it in the `X-Doctools-Summary` header.
  Client screens can't import from `web/lib/route.ts` (it uses Node modules); use the header name as a string.
- Pass passwords to commands as `--password=<pw>` so a password starting with "-" isn't read as an option.
- Slow tools: wrap the route's work in `job(form, request.signal, async ({ dir, run }) => ...)` from
  `web/lib/jobs.ts` (return `{ file, name, summary }` or `{ data }`), and on the screen use `useJob()` +
  `<JobProgress job={job} />`; `job.start(form, url)` resolves with the same Response as before (null if
  cancelled). See `components/tools/compress.tsx`.
