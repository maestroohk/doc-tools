"""`doctools pdf clean` (straighten and tidy scanned pages) and `doctools pdf split-spreads`."""

import argparse
import json

from doctools import progress as progress_lines
from doctools.common import parse_ranges
from doctools.errors import DocToolsError
from doctools.pdf import cleanup
from doctools.pdf import operations as ops
from doctools.pdf.cliutil import PAGE_HELP, command, load, output


def _pages(args, reader):
    return parse_ranges(args.pages, ops.page_count(reader)) if args.pages else None


def cmd_clean(args: argparse.Namespace) -> None:
    reader = load(args)
    options = cleanup.PageOptions(
        deskew=args.deskew, crop_borders=args.crop_borders, despeckle=args.despeckle, bw=args.bw
    )
    if args.preview is not None:
        path = output(args, f"preview-p{args.preview}", ".jpg")
        cleaned = cleanup.preview(args.input, args.preview, path, options, dpi=args.dpi, password=args.password)
        notes = []
        if cleaned.skew is not None:
            notes.append(f"straightened {abs(cleaned.skew):.1f}°")
        elif options.deskew:
            notes.append("already straight")
        if any(cleaned.borders):
            notes.append("cropped dark edges")
        if cleaned.specks:
            notes.append(f"removed {cleaned.specks} specks")
        print(f"Saved {path} (page {args.preview}: {', '.join(notes) or 'no changes needed'})")
        return

    if not any((args.deskew, args.crop_borders, args.despeckle, args.bw)):
        raise DocToolsError("Nothing to do: choose at least one of --deskew, --crop-borders, --despeckle, --bw")
    path = output(args, "clean")

    progress = progress_lines.step("Step {done} of {total}", "Cleaned page {done} of {total}")
    result = cleanup.clean_pdf(
        args.input, path, _pages(args, reader), options, dpi=args.dpi, password=args.password, progress=progress
    )
    print(f"Saved {path} ({result.summary()})")


def cmd_split_spreads(args: argparse.Namespace) -> None:
    reader = load(args)
    pages = _pages(args, reader)
    if args.detect:
        cuts = cleanup.detect_spreads(args.input, pages, args.gutter, args.password)
        if args.json:
            print(json.dumps([{"page": n, "cut": cut} for n, cut in cuts.items()]))
        else:
            for n, cut in cuts.items():
                print(f"Page {n}: " + (f"cut at {cut:.1%} of the width" if cut is not None else "single page"))
        return
    path = output(args, "split")
    result = cleanup.split_spreads(
        args.input, path, pages, gutter=args.gutter, order=args.order, overlap=args.overlap, password=args.password
    )
    count = len(result.split)
    print(f"Saved {path} (split {count} spread{'' if count == 1 else 's'}; {result.pages_out} pages)")


def register(sub) -> None:
    p = command(sub, "clean", "Clean up scanned pages: straighten, crop dark edges, remove specks", cmd_clean)
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    p.add_argument("--deskew", action=argparse.BooleanOptionalAction, default=True, help="Straighten tilted pages (default: on)")
    p.add_argument(
        "--crop-borders", action=argparse.BooleanOptionalAction, default=True,
        help="Whiten dark scanner edges and bars (default: on)",
    )
    p.add_argument("--despeckle", action="store_true", help="Remove small isolated specks")
    p.add_argument("--bw", action="store_true", help="Convert to clean black and white")
    p.add_argument("--dpi", type=int, default=300, help="Resolution for pages that must be rendered (default: 300)")
    p.add_argument("--preview", type=int, metavar="PAGE", help="Write a before/after JPEG of this page instead of a PDF")

    s = command(sub, "split-spreads", "Split two-page book spreads into single pages (lossless)", cmd_split_spreads)
    s.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    s.add_argument("--gutter", choices=["auto", "middle"], default="auto", help="Find the fold, or cut in the middle (default: auto)")
    s.add_argument("--order", choices=["ltr", "rtl"], default="ltr", help="Reading order; rtl puts the right half first (default: ltr)")
    s.add_argument("--overlap", type=float, default=0.0, metavar="PCT", help="Extend each half past the cut by this %% of the width")
    s.add_argument("--detect", action="store_true", help="Only print where each page would be cut")
    s.add_argument("--json", action="store_true", help="With --detect, print JSON")
