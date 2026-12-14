"""`doctools pdf pdfa` and `doctools pdf tables`."""

import json
import sys

from doctools.common import parse_ranges, require_file
from doctools.errors import DocToolsError
from doctools.pdf import convert
from doctools.pdf import ghostscript
from doctools.pdf.cliutil import PAGE_HELP, command, load, output
from doctools.pdf import operations as ops


def _print_check(check: convert.PdfaCheck) -> None:
    for item in check.items:
        print(f"  {'ok  ' if item.ok else 'warn'}  {item.message}")


def cmd_pdfa(args) -> None:
    source = require_file(args.input, ".pdf")
    if args.check:
        check = convert.check_pdfa(source, args.level, args.password)
        if args.json:
            print(json.dumps(check.as_dict()))
            return
        claimed = f"PDF/A-{check.part}{(check.conformance or '').lower()}" if check.part else "not PDF/A"
        print(f"{source.name}: {claimed}")
        _print_check(check)
        print("All checks passed" if check.passed else "Some checks need attention")
        return

    reader = load(args)  # refuses a locked PDF without the right password (Ghostscript would print blank pages)
    path = output(args, "pdfa")
    level = args.level or "2b"
    print(f"Converting to PDF/A-{level} with Ghostscript", file=sys.stderr, flush=True)
    check = convert.to_pdfa(source, path, level, args.color, args.password, ops.page_count(reader))
    if args.json:
        print(json.dumps({**check.as_dict(), "level": level}))
        return
    print("Self-check:")
    _print_check(check)
    warnings = sum(not item.ok for item in check.items)
    print(f"Saved {path} (PDF/A-{level}, {'all checks passed' if not warnings else f'{warnings} warning' + ('s' if warnings > 1 else '')})")


def cmd_pdfa_engine(args) -> None:
    version = ghostscript.version()
    path = ghostscript.find_ghostscript()
    print(json.dumps({"available": True, "version": version, "path": path}) if args.json else f"Ghostscript {version} ({path})")


def cmd_tables(args) -> None:
    reader = load(args)
    pages = parse_ranges(args.pages, ops.page_count(reader)) if args.pages else None

    def progress(done: int, total: int) -> None:
        print(f"Step {done} of {total}", file=sys.stderr, flush=True)

    # Resolve the output before the (slow) scan so a name clash fails fast.
    extension = ".xlsx" if args.format == "xlsx" else ".zip"
    path = None if args.preview else output(args, "tables", extension)
    scan = convert.find_tables(args.input, pages, args.strategy, args.password, progress)

    if args.preview:
        if args.json:
            print(json.dumps(scan.preview(args.rows)))
            return
        for warning in scan.warnings:
            print(f"Warning: {warning}", file=sys.stderr)
        if not scan.tables:
            print(scan.no_tables_message())
            return
        for table in scan.tables:
            rows, columns = table.size
            print(f"{table.name}: page {table.page}, {rows} rows x {columns} columns")
            for row in table.rows[: args.rows]:
                print("  " + " | ".join(row))
        return

    for warning in scan.warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    if not scan.tables:
        raise DocToolsError(scan.no_tables_message())
    if args.format == "xlsx":
        convert.write_xlsx(scan.tables, path, args.input.name)
    else:
        convert.write_csv_zip(scan.tables, path, args.input.stem)
    count = len(scan.tables)
    if args.json:
        print(json.dumps({"output": str(path), "tables": count, "warnings": scan.warnings}))
        return
    print(f"Saved {path} ({count} table{'s' if count != 1 else ''})")


def register(sub):
    p = command(sub, "pdfa", "Convert to PDF/A for long-term archiving (needs Ghostscript)", cmd_pdfa)
    p.add_argument("--level", choices=list(convert.PDFA_LEVELS), help="PDF/A level (default: 2b)")
    p.add_argument("--color", choices=list(convert.PDFA_COLORS), default="rgb", help="Colour model (default: rgb)")
    p.add_argument("--check", action="store_true", help="Only check an existing PDF; writes nothing")
    p.add_argument("--json", action="store_true", help="Print results as JSON")

    engine = sub.add_parser("pdfa-engine", help="Show whether Ghostscript (needed for PDF/A) is installed",
                            description="Show whether Ghostscript (needed for PDF/A) is installed.")
    engine.add_argument("--json", action="store_true", help="Print as JSON")
    engine.set_defaults(handler=cmd_pdfa_engine)

    t = command(sub, "tables", "Find tables and save them as Excel (.xlsx) or CSV files", cmd_tables)
    t.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    t.add_argument("--format", choices=["xlsx", "csv"], default="xlsx",
                   help="xlsx: one sheet per table; csv: a .zip with one CSV per table (default: xlsx)")
    t.add_argument("--strategy", choices=list(convert.STRATEGIES), default="lines",
                   help="lines: tables with ruling lines; text: tables aligned by whitespace (default: lines)")
    t.add_argument("--preview", action="store_true", help="List the tables found; writes nothing")
    t.add_argument("--rows", type=int, default=5, help="Rows shown per table with --preview (default: 5)")
    t.add_argument("--json", action="store_true", help="Print results as JSON")
