"""Inspect commands: inspect (document info), extract, bookmarks and to-text."""

import json
import sys
from dataclasses import asdict
from pathlib import Path

from doctools.common import parse_ranges, require_file, resolve_output
from doctools.errors import DocToolsError
from doctools.pdf import inspect_pdf as ops
from doctools.pdf.cliutil import PAGE_HELP, command, load, output, parts_output, report_parts


def _pages(args, reader) -> list[int]:
    total = len(reader.pages)
    return parse_ranges(args.pages, total) if getattr(args, "pages", None) else list(range(1, total + 1))


def _write(text: str) -> None:
    """stdout that never fails on characters the console can't show (e.g. cp1252 on Windows)."""
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        sys.stdout.write(text.encode(encoding, "replace").decode(encoding))


def _emit(text: str, args) -> None:
    """Print, or write to -o when given."""
    if args.output:
        if str(args.output) == "-":
            _write(text)
            return
        path = resolve_output(args.output, args.input, "info", args.force)
        path.write_text(text, encoding="utf-8")
        print(f"Saved {path}")
    else:
        _write(text)


def _warn_no_text(empty: list[int], total: int) -> None:
    if empty:
        which = "No page has any text" if len(empty) == total else f"Pages {ops.ranges(empty)} have no text"
        print(f"Warning: {which} (likely scans); run the OCR tool first: doctools pdf ocr", file=sys.stderr)


# ---- inspect --------------------------------------------------------------------------------

def cmd_inspect(args) -> None:
    reader = load(args)
    info = ops.inspect(args.input, reader, args.password)
    _emit(json.dumps(info, indent=2) + "\n" if args.json else ops.format_report(info), args)


# ---- extract --------------------------------------------------------------------------------

def cmd_extract(args) -> None:
    reader = load(args)
    if args.min_size < 0:
        raise DocToolsError("--min-size cannot be negative")
    wanted = {"images": args.images, "attachments": args.attachments, "links": args.links}
    if not any(wanted.values()):
        wanted = dict.fromkeys(wanted, True)
    parts, counts = ops.extract_parts(reader, _pages(args, reader), min_size=args.min_size, **wanted)
    path = parts_output(args, "extracted")
    if not parts:
        if args.json:
            print(json.dumps({**asdict(counts), "output": None}))
        else:
            print(f"Nothing to extract ({counts.summary()})")
        return
    written = ops.save_tree(parts, path)
    if args.json:
        print(json.dumps({**asdict(counts), "output": str(path)}))
    elif path.suffix.lower() == ".zip":
        print(f"Saved {path} ({counts.summary()})")
    else:
        report_parts(written, path, "files")
        print(f"Extracted {counts.summary()}")


# ---- bookmarks ------------------------------------------------------------------------------

def cmd_bookmarks(args) -> None:
    reader = load(args)
    total = len(reader.pages)
    if args.set is not None:
        source = require_file(args.set)
        entries = ops.parse_outline(source.read_text(encoding="utf-8-sig"), total)
        if not entries:
            raise DocToolsError(f"{source.name} has no bookmarks; use --clear to remove them all")
    elif args.from_headings:
        if args.levels < 1:
            raise DocToolsError("--levels must be at least 1")
        entries = ops.suggest_outline(args.input, list(range(1, total + 1)), args.password, args.levels)
        if not entries and not args.list:
            raise DocToolsError("No headings found (no text in a notably larger font)")
    elif args.clear:
        entries = []
    else:
        entries = ops.read_outline(reader)
        args.list = True

    if args.list:
        if args.json:
            print(json.dumps([asdict(e) for e in entries]))
        elif entries:
            _write(ops.format_outline(entries))
        else:
            print("No bookmarks", file=sys.stderr)
        return

    path = output(args, "bookmarks")
    ops.write_outline(reader, entries, path)
    print(f"Saved {path} ({len(entries)} bookmarks)" if entries else f"Saved {path} (bookmarks removed)")


# ---- to-text --------------------------------------------------------------------------------

def cmd_to_text(args) -> None:
    reader = load(args)
    pages = _pages(args, reader)
    if args.format == "md":
        if args.layout:
            raise DocToolsError("--layout applies to plain text only")
        text, empty = ops.markdown(args.input, pages, args.password)
    else:
        text, empty = ops.plain_text(reader, pages, args.layout)
    _warn_no_text(empty, len(pages))
    if args.output is not None and str(args.output) == "-":
        _write(text)
        return
    path = output(args, "text", f".{args.format}")
    path.write_text(text, encoding="utf-8")
    print(f"Saved {path} ({len(pages) - len(empty)} of {len(pages)} pages had text)")


def register(sub) -> None:
    p = command(sub, "inspect", "Report page sizes, fonts, images, scans, attachments and more", cmd_inspect,
                "Write the report to this file instead of the screen")
    p.add_argument("--json", action="store_true", help="Structured output")

    p = command(sub, "extract", "Save embedded images, attached files and links", cmd_extract,
                "Folder (or .zip) for the results")
    p.add_argument("--images", action="store_true", help="Embedded images (JPEG/JPEG 2000 kept as-is, others PNG)")
    p.add_argument("--attachments", action="store_true", help="Attached files, into attachments/")
    p.add_argument("--links", action="store_true", help="links.csv with every link's page, target and rectangle")
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all; images and links only)")
    p.add_argument("--min-size", type=int, default=32, help="Skip images narrower or shorter than this (px, default 32)")
    p.add_argument("--zip", action="store_true", help="Save one .zip instead of a folder")
    p.add_argument("--json", action="store_true", help="Print counts as JSON")
    p.epilog = "With none of --images/--attachments/--links, all three are extracted."

    p = command(sub, "bookmarks", "List, replace, clear or create bookmarks", cmd_bookmarks)
    action = p.add_mutually_exclusive_group()
    action.add_argument("--set", type=Path, metavar="OUTLINE.TXT",
                        help="Replace bookmarks from a text file of 'Title | page' lines; indent 2 spaces or a tab per level")
    action.add_argument("--clear", action="store_true", help="Remove all bookmarks")
    action.add_argument("--from-headings", action="store_true",
                        help="Create bookmarks from lines in a larger font (best effort)")
    p.add_argument("--list", action="store_true",
                   help="Print the bookmarks (with --from-headings: the suggestions) instead of saving")
    p.add_argument("--levels", type=int, default=3, help="Heading levels for --from-headings (default 3)")
    p.add_argument("--json", action="store_true", help="With --list: JSON [{title, page, level}]")

    p = command(sub, "to-text", "Save the text as plain text or Markdown", cmd_to_text,
                "Text file to write ('-' prints it)")
    p.add_argument("--format", choices=["txt", "md"], default="txt", help="txt (default) or md (Markdown)")
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    p.add_argument("--layout", action="store_true", help="Keep the page layout with spaces (txt only)")
