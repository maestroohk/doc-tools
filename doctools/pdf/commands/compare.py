"""`doctools pdf compare`: what changed between two versions of a PDF."""

import json
import sys
from pathlib import Path

from doctools.errors import DocToolsError
from doctools.pdf import compare as ops


def _write(text: str) -> None:
    """stdout that never fails on characters the console can't show (e.g. cp1252 on Windows)."""
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        sys.stdout.write(text.encode(encoding, "replace").decode(encoding))


def cmd_compare(args) -> None:
    report = args.report
    if report is not None:
        if report.suffix.lower() != ".pdf":
            raise DocToolsError("--report must be a .pdf file")
        if report.resolve() in (args.old.resolve(), args.new.resolve()):
            raise DocToolsError("--report must differ from the files being compared")
        if report.exists() and not args.force:
            raise DocToolsError(f"{report} already exists; pass --force to overwrite")

    def progress(done: int, total: int) -> None:
        # Only long comparisons report progress; about 20 lines at most.
        if total >= 20 and (done == total or done % max(1, total // 20) == 0):
            print(f"Step {done} of {total}", file=sys.stderr, flush=True)

    with ops.Comparison(args.old, args.new, args.password_old, args.password_new, args.mode, args.dpi,
                        progress=progress) as comparison:
        result = comparison.result
        if args.json:
            _write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        else:
            _write(ops.format_summary(result))
        if report is not None:
            report.parent.mkdir(parents=True, exist_ok=True)

            def report_progress(done: int, total: int) -> None:
                if total >= 20 and (done == total or done % max(1, total // 20) == 0):
                    print(f"Report page {done} of {total}", file=sys.stderr, flush=True)

            pages = ops.write_report(comparison, report, report_progress)
            message = f"Saved {report} ({ops.counts_text(result)}; report has {pages} page{'s' if pages != 1 else ''})"
            print(message, file=sys.stderr if args.json else sys.stdout)


def register(sub):
    help_text = "Compare two versions of a PDF: changed words, added or removed pages, visual changes"
    p = sub.add_parser("compare", help=help_text, description=help_text)
    p.add_argument("old", type=Path, help="Original PDF")
    p.add_argument("new", type=Path, help="Changed PDF")
    p.add_argument("--password-old", help="Password to open the original PDF")
    p.add_argument("--password-new", help="Password to open the changed PDF")
    p.add_argument("--mode", choices=ops.MODES, default="both",
                   help="text: changed words; visual: changed pixels (images, drawings, scans); both (default)")
    p.add_argument("--json", action="store_true", help="Print the differences as JSON")
    p.add_argument("--report", type=Path, help="Also write a PDF report showing the changed pages side by side")
    p.add_argument("--dpi", type=float, default=100, help="Resolution for the visual comparison (default: 100)")
    p.add_argument("--force", action="store_true", help="Overwrite an existing report")
    p.set_defaults(handler=cmd_compare)
