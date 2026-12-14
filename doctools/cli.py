import argparse
import sys
from collections.abc import Sequence

from doctools import __version__, pdf, proc
from doctools.errors import DocToolsError

FORMATS = [pdf]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="doctools",
        description="Offline tools to read and modify documents. Files never leave this machine.",
    )
    parser.add_argument("--version", action="version", version=f"doctools {__version__}")
    formats = parser.add_subparsers(dest="format", metavar="FORMAT", required=True)
    for module in FORMATS:
        module.register(formats)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None:
        # Real command line (not a test or library call): stop child programs when we are stopped.
        proc.install()
    args = build_parser().parse_args(argv)
    try:
        args.handler(args)
        return 0
    except DocToolsError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        proc.terminate_children()
        print("Cancelled", file=sys.stderr)
        return 130
