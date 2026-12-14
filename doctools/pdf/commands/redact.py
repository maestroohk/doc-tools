"""`doctools pdf find-sensitive` and `doctools pdf redact`: find personal data and remove it for real."""

import argparse
import json
import sys
from pathlib import Path

from doctools.common import parse_ranges
from doctools.errors import DocToolsError
from doctools.pdf import redact as ops
from doctools.pdf.cliutil import PAGE_HELP, command, load, output


def _add_find_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--patterns", help=f"Comma-separated kinds to look for: {', '.join(ops.PATTERN_KINDS)}, "
                                      f"or custom for only --terms/--regex (default: {','.join(ops.DEFAULT_KINDS)})")
    p.add_argument("--terms", nargs="+", action="extend", metavar="TERM",
                   help="Words or phrases to find, whole words, any case (e.g. \"Jane Doe\")")
    p.add_argument("--regex", nargs="+", action="extend", metavar="REGEX", help="Custom regular expressions to find")
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")


def _find(args, reader):
    pages = parse_ranges(args.pages, len(reader.pages)) if args.pages else None
    return ops.find_sensitive(
        reader, args.input, args.password,
        kinds=ops.parse_kinds(args.patterns), regexes=args.regex, terms=args.terms, pages=pages,
    )


def _print_find(result: ops.FindResult) -> None:
    try:  # a console that can't show some characters shouldn't stop the report
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    if result.matches:
        for match in result.matches:
            print(f"Page {match.page}  {match.kind:<6} {match.text}")
        counts = ", ".join(f"{n} {kind}" for kind, n in result.counts().items())
        pages = len({m.page for m in result.matches})
        print(f"Found {len(result.matches)} match{'es' if len(result.matches) != 1 else ''} on "
              f"{pages} page{'s' if pages != 1 else ''} ({counts})")
    else:
        print("No matches found")
    if result.no_text_pages:
        print(f"Page{'s' if len(result.no_text_pages) != 1 else ''} {ops._ranges(result.no_text_pages)} "
              "have no text layer (scans?), so they could not be searched: run OCR first, or draw boxes by hand")


def cmd_find_sensitive(args):
    reader = load(args)
    result = _find(args, reader)
    if args.json:
        print(json.dumps(result.as_dict(), ensure_ascii=False))
    else:
        _print_find(result)


def cmd_redact(args):
    reader = load(args)
    boxes: list = []
    if args.boxes:
        boxes.extend(ops.load_boxes(args.boxes))
    if args.find:
        if not args.all_matches:
            raise DocToolsError("--find redacts every match only with --all-matches; to choose matches, run "
                                "find-sensitive --json and pass the boxes you want with --boxes")
        found = _find(args, reader)
        boxes.extend(found.all_boxes())
        if found.no_text_pages:
            print(f"Note: page{'s' if len(found.no_text_pages) != 1 else ''} {ops._ranges(found.no_text_pages)} "
                  "have no text layer and were not searched")
        if not boxes:
            raise DocToolsError("Nothing matched, so nothing was redacted")
    elif args.all_matches:
        raise DocToolsError("--all-matches goes with --find")
    if not args.boxes and not args.find:
        raise DocToolsError("Say what to redact: --boxes boxes.json, or --find ... --all-matches")
    path = output(args, "redacted")
    result = ops.redact(
        reader, args.input, path, boxes,
        password=args.password, fill=args.fill, label=args.label, scrub=args.scrub,
        rasterize=args.rasterize, dpi=args.dpi, progress=ops.progress_printer(),
    )
    print(f"Saved {path} ({result.summary()})")


def register(sub):
    p = command(sub, "find-sensitive", "Find emails, phone numbers, card numbers and other personal data in a PDF",
                cmd_find_sensitive)
    _add_find_options(p)
    p.add_argument("--json", action="store_true", help="Print matches with their boxes as JSON")

    p = command(sub, "redact", "Black out areas of a PDF and permanently delete the text and images under them",
                cmd_redact)
    p.add_argument("--boxes", type=Path, help="JSON list of boxes: [{\"page\": 1, \"x\": .., \"y\": .., \"w\": .., \"h\": ..}] "
                                               "as fractions of the visible page, from the top left")
    p.add_argument("--find", action="store_true", help="Find what to redact (with --patterns/--terms/--regex)")
    p.add_argument("--all-matches", action="store_true", help="With --find: redact every match")
    _add_find_options(p)
    p.add_argument("--fill", choices=("black", "white"), default="black", help="Colour of the boxes (default: black)")
    p.add_argument("--label", help="Short text to print in each box, e.g. \"REDACTED\"")
    p.add_argument("--scrub", action=argparse.BooleanOptionalAction, default=True,
                   help="Also remove metadata, XMP, attachments and scripts (default: on)")
    p.add_argument("--rasterize", action="store_true",
                   help="Also turn redacted pages into images (their text is no longer selectable)")
    p.add_argument("--dpi", type=int, default=200, help="Resolution for --rasterize (default: 200)")
