"""Command: to-word (a digital PDF to an editable Word document or Markdown)."""

import argparse
import json
import sys
from pathlib import Path

from doctools import progress
from doctools.errors import DocToolsError
from doctools.pdf import to_word as ops
from doctools.pdf.cliutil import PAGE_HELP

_progress = progress.step("Step {done} of {total}")


def cmd_to_word(args: argparse.Namespace) -> None:
    output: Path = args.output or args.input.with_suffix(".docx")
    fmt = ops.SUFFIX_FORMATS.get(output.suffix.lower())
    if fmt is None:
        raise DocToolsError(f"Can't tell the format from '{output.name}'; use .docx, .md or .zip (Markdown with its images)")
    if output.resolve() == args.input.resolve():
        raise DocToolsError("Output must differ from the input file")
    if output.exists() and not args.force:
        raise DocToolsError(f"{output} already exists; pass --force to overwrite")
    if args.preview_json and args.preview_json.exists() and not args.force:
        raise DocToolsError(f"{args.preview_json} already exists; pass --force to overwrite")

    conversion = ops.convert(
        args.input, pages=args.pages, password=args.password, images=args.images, ocr=args.ocr,
        lang=args.lang, progress=_progress,
    )
    written = ops.write(conversion, output, fmt, page_breaks=args.page_breaks, bundle=args.bundle)
    output = written[0]
    if args.preview_json:
        preview = {
            "title": conversion.title,
            "markdown": ops.to_markdown(conversion, args.page_breaks, output.stem),
            "blocks": ops.to_json(conversion),
            "text": ops.to_text(conversion),
            "pages": len(conversion.pages),
            "ocrPages": [p.number for p in conversion.pages if p.ocr],
            "skippedPages": [p.number for p in conversion.pages if p.skipped],
            "summary": conversion.summary(),
        }
        args.preview_json.write_text(json.dumps(preview, ensure_ascii=False) + "\n", encoding="utf-8")
    for note in conversion.notes:
        print(note, file=sys.stderr)
    print(f"Saved {output} ({conversion.summary()})")


def register(sub) -> None:
    help_text = "Turn a PDF into an editable Word document (or Markdown), keeping its formatting"
    parser = sub.add_parser(
        "to-word", help=help_text,
        description=f"{help_text}: headings, bold and italic text, lists, tables, links and pictures. "
        "Scanned pages are read with OCR (Tesseract).",
    )
    parser.add_argument("input", type=Path, help="Source PDF")
    parser.add_argument("-o", "--output", type=Path,
                        help="File to write: .docx, .md, or .zip (Markdown with its images). Default: the input name with .docx")
    parser.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    parser.add_argument("--images", action=argparse.BooleanOptionalAction, default=True,
                        help="Include the PDF's pictures (default: on)")
    parser.add_argument("--ocr", choices=ops.OCR_MODES, default="auto",
                        help="auto = read scanned pages with OCR; always = OCR every page; never = leave scanned pages "
                        "out (default: auto)")
    parser.add_argument("--lang", default="eng", help="OCR language(s), e.g. 'eng' or 'eng+fra' (default: eng)")
    parser.add_argument("--page-breaks", action=argparse.BooleanOptionalAction, default=True,
                        help="Start each source page on a new page (Markdown: a --- line) (default: on)")
    # For the web UI: the preview as JSON, and Markdown with pictures as one .zip.
    parser.add_argument("--preview-json", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--bundle", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("-p", "--password", help="Password to open an encrypted PDF")
    parser.add_argument("--force", action="store_true", help="Overwrite existing output")
    parser.set_defaults(handler=cmd_to_word)
