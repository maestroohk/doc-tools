"""`doctools pdf flatten`: bake form fields and comments into the page so they can't be changed."""

import argparse
import json
import sys

from doctools.common import parse_ranges
from doctools.pdf import flatten as ops
from doctools.pdf.cliutil import PAGE_HELP, command, load, output


def _print_scan(found: ops.Scan) -> None:
    lines = []
    for kind, counts in found.fields.items():
        if counts["filled"] or counts["empty"]:
            lines.append(f"Form fields ({kind}): {counts['filled']} filled, {counts['empty']} empty")
    for page, counts in sorted(found.annotation_pages.items()):
        lines.append(f"Page {page}: " + ", ".join(f"{n} {kind}" for kind, n in sorted(counts.items())))
    if found.links:
        where = "page" if len(found.link_pages) == 1 else "pages"
        lines.append(f"Links: {found.links} ({where} {ops.ranges(found.link_pages)})")
    if found.fields_no_appearance:
        lines.append(f"Form fields without an appearance: {found.fields_no_appearance}")
    if found.annotations_no_appearance:
        lines.append(f"Comments without an appearance: {found.annotations_no_appearance}")
    if found.hidden:
        lines.append(f"Hidden comments: {found.hidden}")
    print("\n".join(lines) if lines else "No form fields, comments or links found")


def _progress(done: int, total: int) -> None:
    print(f"Step {done} of {total}", file=sys.stderr, flush=True)


def cmd_flatten(args: argparse.Namespace) -> None:
    reader = load(args)
    pages = parse_ranges(args.pages, len(reader.pages)) if args.pages else None
    if args.scan:
        found = ops.scan(reader, pages)
        if args.json:
            print(json.dumps(found.as_dict()))
        else:
            _print_scan(found)
        return
    forms, annotations = args.forms, args.annotations
    if not forms and not annotations:
        forms = annotations = True
    path = output(args, "flattened")
    result = ops.flatten(reader, path, pages=pages, forms=forms, annotations=annotations,
                         keep_links=args.keep_links, rasterize=args.rasterize, dpi=args.dpi,
                         path=args.input, password=args.password, progress=_progress)
    print(f"Saved {path} ({result.summary()})")


def register(sub) -> None:
    p = command(sub, "flatten", "Bake form fields and comments into the page so they can't be changed", cmd_flatten)
    p.add_argument("--forms", action="store_true", help="Flatten form fields (default: forms and comments)")
    p.add_argument("--annotations", action="store_true",
                   help="Flatten comments, highlights, stamps, drawings and other markup (default: forms and comments)")
    p.add_argument("--keep-links", action=argparse.BooleanOptionalAction, default=True,
                   help="Keep clickable links (default); --no-keep-links removes them")
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    p.add_argument("--scan", action="store_true", help="Only report the form fields, comments and links found")
    p.add_argument("--json", action="store_true", help="With --scan: print as JSON")
    p.add_argument("--rasterize", action="store_true",
                   help="Turn each page into an image instead (strongest; text is no longer selectable)")
    p.add_argument("--dpi", type=int, default=200, help="With --rasterize: image resolution (default: 200)")
