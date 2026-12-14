"""`doctools pdf barcodes` and `doctools pdf split-stack`."""

import csv
import io
import json
import sys
from pathlib import Path

from doctools.common import parse_ranges
from doctools.errors import DocToolsError
from doctools.pdf import barcodes as ops
from doctools.pdf import operations
from doctools.pdf.cliutil import PAGE_HELP, command, load, parts_output, report_parts

CSV_FIELDS = ["page", "format", "text", "x", "y", "w", "h"]


def _progress(verb: str):
    def report(done: int, total: int) -> None:
        print(f"{verb} page {done} of {total}", file=sys.stderr, flush=True)

    return report


def _csv_text(codes: list[ops.Code]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for code in codes:
        writer.writerow(code.as_dict())
    return buffer.getvalue()


def _table(codes: list[ops.Code]) -> str:
    rows = [("Page", "Type", "Value", "Position (x, y, w, h)")]
    for c in codes:
        rows.append((str(c.page), c.format, c.text.replace("\n", " "), f"{c.x:.3f}, {c.y:.3f}, {c.w:.3f}, {c.h:.3f}"))
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    lines = []
    for row in rows:
        lines.append("  ".join(cell.ljust(widths[i]) if i < 3 else cell for i, cell in enumerate(row)).rstrip())
    return "\n".join(lines)


def cmd_barcodes(args) -> None:
    reader = load(args)
    total = len(reader.pages)
    pages = parse_ranges(args.pages, total) if args.pages else None
    if args.json and args.csv:
        raise DocToolsError("Choose either --json or --csv")
    if args.output and not args.csv:
        raise DocToolsError("-o is only used with --csv")
    formats = ops.parse_formats(args.formats)
    codes = ops.find_codes(
        args.input, pages, dpi=args.dpi, formats=formats, password=args.password, progress=_progress("Scanned"),
    )
    if args.json:
        print(json.dumps([c.as_dict() for c in codes], ensure_ascii=False))
    elif args.csv:
        data = _csv_text(codes)
        if args.output:
            path: Path = args.output
            if path.exists() and not args.force:
                raise DocToolsError(f"{path} already exists; pass --force to overwrite")
            path.parent.mkdir(parents=True, exist_ok=True)
            # utf-8-sig so Excel shows non-ASCII values correctly.
            path.write_text(data, encoding="utf-8-sig", newline="")
            print(f"Saved {path} ({len(codes)} codes)")
        else:
            sys.stdout.write(data)
    elif codes:
        print(_table(codes))
        scanned = len(pages) if pages else total
        print(f"\nFound {len(codes)} code{'s' if len(codes) != 1 else ''} on {scanned} page{'s' if scanned != 1 else ''}")
    else:
        print("No barcodes or QR codes found")


def cmd_split_stack(args) -> None:
    reader = load(args)
    plan = ops.plan_stack(
        args.input, args.input.stem, at=args.at, pattern=args.pattern, keep_separators=args.keep_separators,
        name_from_code=args.name_from_code, threshold=args.threshold, password=args.password,
        progress=_progress("Checked"),
    )
    if args.names:
        try:
            names = json.loads(Path(args.names).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise DocToolsError(f"Could not read names from {args.names}: {error}") from None
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise DocToolsError("--names must be a JSON list of strings")
        ops.rename_parts(plan, names)

    if args.dry_run:
        if args.json:
            print(json.dumps(plan.as_dict(), ensure_ascii=False))
            return
        for part in plan.parts:
            sep = f" (separator page {part.separator})" if part.separator else ""
            print(f"{part.name}: pages {ops.page_ranges(part.pages)}{sep}")
        print(f"\n{len(plan.parts)} documents from {plan.pages} pages")
        return

    output = parts_output(args, "documents")
    written = operations.save_parts(ops.stack_parts(reader, plan), output)
    if args.json:
        print(json.dumps({**plan.as_dict(), "output": str(output)}, ensure_ascii=False))
    else:
        report_parts(written, output, "documents")


def register(sub) -> None:
    p = command(sub, "barcodes", "List the barcodes and QR codes on each page", cmd_barcodes, "CSV file (with --csv)")
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    p.add_argument("--dpi", type=int, default=200, help="Resolution used for reading (default: 200; scans retry at 300)")
    p.add_argument("--formats", help="Only these types, e.g. 'qr,code128,ean13' (default: all)")
    p.add_argument("--json", action="store_true", help="Print a JSON list")
    p.add_argument("--csv", action="store_true", help="Write CSV to -o (or stdout)")

    s = command(
        sub, "split-stack", "Split a scanned stack of documents at blank pages or barcode/QR cover sheets",
        cmd_split_stack, "Folder (or .zip) for the documents",
    )
    s.add_argument("--at", choices=["blank", "code"], default="blank", help="What separates documents (default: blank)")
    s.add_argument("--pattern", help="With --at code: only codes whose text matches this regular expression")
    s.add_argument("--keep-separators", action="store_true", help="Keep separator pages as the first page of the next document")
    s.add_argument("--name-from-code", action="store_true", help="Name each document from its cover sheet's code text")
    s.add_argument("--threshold", type=float, default=0.1, help="With --at blank: a page with less ink than this %% of its area is blank (default: 0.1; one short line is about 0.3)")
    s.add_argument("--names", help="JSON file with a list of names, one per document, in order")
    s.add_argument("--zip", action="store_true", help="Save the documents in one .zip instead of a folder")
    s.add_argument("--dry-run", action="store_true", help="Only show the planned documents; write nothing")
    s.add_argument("--json", action="store_true", help="Print the plan as JSON")
