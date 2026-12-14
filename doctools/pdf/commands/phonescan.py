"""`doctools pdf phone-scan`: fix photos of pages taken with a phone (a PDF of photos, or image files)."""

import argparse
import json
import sys
from pathlib import Path

from doctools.common import parse_ranges, resolve_output
from doctools.errors import DocToolsError
from doctools.pdf import phonescan
from doctools.pdf.cliutil import PAGE_HELP


def _progress(done: int, total: int) -> None:
    print(f"Step {done} of {total}", file=sys.stderr, flush=True)


def _count(inputs: list[Path], password: str | None) -> int:
    source = phonescan._Inputs(inputs, password, 300)
    try:
        return source.count
    finally:
        source.close()


def cmd_phone_scan(args: argparse.Namespace) -> None:
    inputs: list[Path] = args.inputs
    options = phonescan.Options(
        size=args.size, margin_mm=args.margin, mode=args.mode,
        perspective=args.perspective, enhance=args.enhance, dpi=args.dpi,
    )
    options.check()
    total = _count(inputs, args.password)
    first = inputs[0]

    if args.preview is not None:
        path = resolve_output(args.output, first.with_suffix(".jpg"), f"preview-p{args.preview}", args.force)
        if any(path.resolve() == p.resolve() for p in inputs):
            raise DocToolsError("Output must differ from the input files")
        page = phonescan.preview(inputs, args.preview, path, options, password=args.password)
        if args.json_report:
            print(json.dumps(page.as_dict(), indent=2))
            return
        notes = ["flattened" if page.perspective else (page.note or "kept the whole photo")]
        if page.straightened:
            notes.append(f"straightened {abs(page.skew):.1f}°")
        if page.blurry:
            notes.append("blurry: retake if possible")
        print(f"Saved {path} (page {args.preview}: {'; '.join(notes)})")
        return

    pages = parse_ranges(args.pages, total) if args.pages else None
    path = resolve_output(args.output, first.with_suffix(".pdf"), "fixed", args.force)
    if any(path.resolve() == p.resolve() for p in inputs):
        raise DocToolsError("Output must differ from the input files")
    result = phonescan.fix_photos(inputs, path, pages, options, password=args.password, progress=_progress)
    if args.json_report:
        print(result.json())
    else:
        print(f"Saved {path} ({result.summary()})")


def register(sub) -> None:
    help_text = "Fix photos of pages taken with a phone: cut away the background, flatten, even out light and page sizes"
    p = sub.add_parser("phone-scan", help=help_text, description=help_text)
    p.add_argument("inputs", nargs="+", type=Path, metavar="INPUT", help="One PDF of photos, or image files (JPEG, PNG, ...)")
    p.add_argument("-o", "--output", type=Path, help="Output PDF (or JPEG with --preview)")
    p.add_argument("-p", "--password", help="Password to open an encrypted PDF")
    p.add_argument("--force", action="store_true", help="Overwrite existing output")
    p.add_argument(
        "--size", choices=phonescan.SIZE_CHOICES, default="auto",
        help="Page size for every page: auto (the standard size closest to most pages), a4, letter, legal, "
        "or first (page 1's shape) (default: auto)",
    )
    p.add_argument("--margin", type=float, default=0.0, metavar="MM", help="White margin around each page in mm (default: 0)")
    p.add_argument("--mode", choices=phonescan.MODES, default="color", help="Colour, grey or black and white (default: color)")
    p.add_argument(
        "--perspective", action=argparse.BooleanOptionalAction, default=True,
        help="Find the page and flatten it (default: on)",
    )
    p.add_argument(
        "--enhance", action=argparse.BooleanOptionalAction, default=True,
        help="Remove shadows and even out the lighting (default: on)",
    )
    p.add_argument("--pages", help=f"{PAGE_HELP}; for images, their position in the list (default: all)")
    p.add_argument("--dpi", type=int, default=300, help="Resolution for PDF pages that must be rendered (default: 300)")
    p.add_argument("--preview", type=int, metavar="PAGE", help="Write a before/after JPEG of this page instead of a PDF")
    p.add_argument("--json-report", action="store_true", help="Print a JSON report per page instead of the summary")
    p.set_defaults(handler=cmd_phone_scan)
