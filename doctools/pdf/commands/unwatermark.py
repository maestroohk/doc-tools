"""`doctools pdf unwatermark`: take out watermarks and stamps that were added to a PDF."""

import json

from doctools.common import parse_ranges
from doctools.pdf import unwatermark as ops
from doctools.pdf.cliutil import PAGE_HELP, command, load, output


def _print_scan(result: ops.Result) -> None:
    if not result.total:
        print("No removable watermark found")
        return
    for kind, hits in result.kinds.items():
        if not hits.count:
            continue
        one, many = ops.KINDS[kind]
        label = one if hits.count == 1 else many
        line = f"{hits.count} {label} on page{'' if len(hits.pages) == 1 else 's'} {ops.ranges(hits.pages)}"
        if kind == "layers" and result.layers:
            line += f" (layer {', '.join(repr(name) for name in result.layers)})"
        elif hits.samples:
            line += f": {', '.join(hits.samples)}"
        print(line)


def cmd_unwatermark(args):
    reader = load(args)
    pages = parse_ranges(args.pages, len(reader.pages)) if args.pages else None
    if args.scan:
        result = ops.unwatermark(reader, None, pages=pages, text=args.text)
        if args.json:
            print(json.dumps(result.as_dict()))
        else:
            _print_scan(result)
        return
    path = output(args, "unwatermarked")
    result = ops.unwatermark(reader, path, pages=pages, text=args.text)
    total = result.total
    print(f"Removed {total} watermark{'' if total == 1 else 's'} ({result.details()})")
    for name in result.dropped_layers:
        print(f"Dropped layer '{name}'")
    print(f"Saved {path}")


def register(sub):
    p = command(sub, "unwatermark", "Remove watermarks and stamps added to a PDF (DRAFT, CONFIDENTIAL...)", cmd_unwatermark)
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    p.add_argument("--scan", action="store_true", help="Only report the watermarks found; nothing is written")
    p.add_argument("--json", action="store_true", help="With --scan: print as JSON")
    p.add_argument("--text", help="Also remove untagged text that shows exactly this (e.g. \"DRAFT\"); case and spaces are ignored")
