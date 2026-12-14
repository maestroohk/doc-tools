"""rotate-each, split-bookmarks and insert: page organisation beyond the built-in commands."""

import json
from pathlib import Path

from doctools.common import parse_ranges, parse_sequence, require_file
from doctools.errors import DocToolsError
from doctools.pdf import operations as ops
from doctools.pdf import organize
from doctools.pdf.cliutil import PAGE_HELP, command, load, output, parts_output, report_parts


def cmd_rotate_each(args):
    reader = load(args)
    angles = organize.parse_angles(args.angles, ops.page_count(reader))
    path = output(args, "rotated")
    organize.rotate_each(reader, angles, path)
    turned = sum(1 for angle in angles.values() if angle)
    print(f"Saved {path} (rotated {turned} of {ops.page_count(reader)} pages)")


def cmd_split_bookmarks(args):
    reader = load(args)
    parts = organize.bookmark_parts(reader, args.level)
    if args.list:
        if args.json:
            print(json.dumps([{"title": p.title, "name": p.name, "first": p.pages[0], "last": p.pages[-1]} for p in parts]))
        else:
            for part in parts:
                print(f"{part.name}  (pages {part.pages[0]}-{part.pages[-1]})")
        return
    path = parts_output(args, "bookmarks")
    report_parts(ops.save_parts(organize.bookmark_files(reader, parts), path), path, "PDFs")


def cmd_insert(args):
    reader = load(args)
    total = ops.page_count(reader)
    if args.duplicate:
        if args.at is not None:
            raise DocToolsError("--at is not used with --duplicate (copies go right after each page)")
        pages = set(parse_ranges(args.duplicate, total))
        path = output(args, "inserted")
        organize.duplicate(reader, pages, path)
        print(f"Saved {path} (duplicated {len(pages)} pages; {total + len(pages)} pages in all)")
        return
    if args.at is None:
        raise DocToolsError("Say where to insert with --at (a page number, 0 for the start, or 'end')")
    position = organize.parse_position(args.at, total)
    where = "at the start" if position == 0 else "at the end" if position == total else f"after page {position}"
    if args.blank is not None:
        path = output(args, "inserted")
        organize.insert_blank(reader, args.blank, position, path)
        print(f"Saved {path} (added {args.blank} blank page{'s' if args.blank != 1 else ''} {where})")
        return
    other_path = require_file(args.source, ".pdf")
    other = ops.open_pdf(other_path, args.from_password)
    pages = parse_sequence(args.from_pages, ops.page_count(other)) if args.from_pages else list(range(1, ops.page_count(other) + 1))
    path = output(args, "inserted")
    organize.insert_from(reader, other, pages, position, path)
    print(f"Saved {path} (added {len(pages)} page{'s' if len(pages) != 1 else ''} from {other_path.name} {where})")


def register(sub):
    rotate = command(sub, "rotate-each", "Rotate pages by different angles in one go", cmd_rotate_each)
    rotate.add_argument(
        "--angles", required=True,
        help="pages:degrees separated by commas, e.g. '1-3:90,5:180,7:270' (clockwise; added to the current rotation)",
    )

    split = command(
        sub, "split-bookmarks", "Split into one PDF per bookmark (chapter)", cmd_split_bookmarks,
        "Folder (or .zip) for the parts",
    )
    split.add_argument("--level", type=int, default=1, help="Bookmark depth that starts a part: 1 = top level only (default: 1)")
    split.add_argument("--zip", action="store_true", help="Save the parts in one .zip instead of a folder")
    split.add_argument("--list", action="store_true", help="Only list the parts that would be made")
    split.add_argument("--json", action="store_true", help="With --list, print the parts as JSON")

    insert = command(sub, "insert", "Insert blank pages or pages from another PDF, or duplicate pages", cmd_insert)
    what = insert.add_mutually_exclusive_group(required=True)
    what.add_argument("--blank", type=int, metavar="N", help="Insert N blank pages (same size as the neighbouring page)")
    what.add_argument("--from", dest="source", type=Path, metavar="OTHER.pdf", help="Insert pages from another PDF")
    what.add_argument("--duplicate", metavar="PAGES", help=f"Copy each of these pages right after itself; {PAGE_HELP}")
    insert.add_argument("--at", help="Insert after this page: 0 = before page 1, 'end' = after the last page")
    insert.add_argument("--from-pages", help=f"Pages of the other PDF to insert (default: all); {PAGE_HELP}")
    insert.add_argument("--from-password", help="Password for the other PDF")
