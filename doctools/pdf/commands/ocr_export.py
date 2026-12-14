"""Command: ocr-export (scanned PDFs or images of pages to Word, Markdown, plain text or JSON)."""

import argparse
import json
import sys
from pathlib import Path

from doctools import progress
from doctools.errors import DocToolsError
from doctools.pdf import ocr_export as ops
from doctools.pdf.cliutil import PAGE_HELP


# Friendly "Step n of N" lines for people, and the machine lines the web progress bar reads.
_progress = progress.step("Step {done} of {total}")


def _format(args: argparse.Namespace) -> str:
    if args.format:
        return args.format
    if args.output and str(args.output) != "-":
        suffix = args.output.suffix.lower()
        if suffix not in ops.SUFFIX_FORMATS:
            raise DocToolsError(f"Can't tell the format from '{args.output.name}'; use .docx, .md, .txt or .json, or pass --format")
        return ops.SUFFIX_FORMATS[suffix]
    return "txt" if args.output is not None else "docx"


def cmd_ocr_export(args: argparse.Namespace) -> None:
    fmt = _format(args)
    to_stdout = args.output is not None and str(args.output) == "-"
    output: Path | None = None
    if not to_stdout:
        output = args.output or args.inputs[0].with_suffix(f".{fmt}")
        if output.suffix.lower() == ".zip" and fmt != "md":
            raise DocToolsError("A .zip output is only for Markdown with its pictures")
        if any(output.resolve() == path.resolve() for path in args.inputs):
            raise DocToolsError("Output must differ from the input file")
        if output.exists() and not args.force:
            raise DocToolsError(f"{output} already exists; pass --force to overwrite")
    if args.preview_json and args.preview_json.exists() and not args.force:
        raise DocToolsError(f"{args.preview_json} already exists; pass --force to overwrite")

    document = ops.recognise(
        args.inputs, pages=args.pages, lang=args.lang, dpi=args.dpi, images=args.images,
        password=args.password, force_ocr=args.force_ocr, progress=_progress,
    )
    ops.write(document, output, fmt, page_breaks=args.page_breaks)
    if args.preview_json:
        args.preview_json.write_text(json.dumps(ops.to_json(document), ensure_ascii=False) + "\n", encoding="utf-8")

    ocr_note = ""
    if document.ocr_pages and len(document.ocr_pages) < len(document.pages):
        ocr_note = f"OCR'd pages: {', '.join(map(str, document.ocr_pages))}"
    if to_stdout:
        print(f"Done ({document.summary()})", file=sys.stderr)
    else:
        if ocr_note:
            print(ocr_note, file=sys.stderr)
        print(f"Saved {output} ({document.summary()})")


def register(sub) -> None:
    help_text = "Turn a scanned PDF or images of pages into Word, Markdown or text (OCR)"
    parser = sub.add_parser(
        "ocr-export", help=help_text,
        description=f"{help_text}. Headings, paragraphs and lists are rebuilt from the page layout; "
        "pages that already have real text are read without OCR.",
    )
    parser.add_argument("inputs", nargs="+", type=Path, metavar="INPUT",
                        help="One PDF, or one or more images (PNG, JPEG, TIFF, BMP, WebP) in page order")
    parser.add_argument("-o", "--output", type=Path,
                        help="File to write: .docx, .md, .txt or .json ('-' for standard output; .zip = Markdown with "
                        "its pictures). Default: the input name with .docx")
    parser.add_argument("--format", choices=ops.FORMATS, help="Output format (default: from the -o extension)")
    parser.add_argument("--lang", default="eng", help="Tesseract language(s), e.g. 'eng' or 'eng+fra' (default: eng)")
    parser.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    parser.add_argument("--dpi", type=int, default=300, help="Resolution used for reading PDF pages (default: 300)")
    parser.add_argument("--page-breaks", action=argparse.BooleanOptionalAction, default=True,
                        help="Mark where each source page ends (default: on)")
    parser.add_argument("--images", choices=ops.IMAGE_MODES, default="none",
                        help="none; figures = pictures cut from the page, placed with the text; "
                        "pages = each whole page image after its text (default: none)")
    parser.add_argument("--force-ocr", action="store_true", help="OCR pages even if they already have a text layer")
    parser.add_argument("--preview-json", type=Path, help="Also write the recognised text as JSON to this file")
    parser.add_argument("-p", "--password", help="Password to open an encrypted PDF")
    parser.add_argument("--force", action="store_true", help="Overwrite existing output")
    parser.set_defaults(handler=cmd_ocr_export)
