"""Helpers shared by every `doctools pdf` command (built-in ones in cli.py and plug-ins in commands/)."""

import argparse
from pathlib import Path

from doctools.common import require_file, resolve_output
from doctools.errors import DocToolsError
from doctools.pdf import operations as ops

PAGE_HELP = "1-based pages: '3', '2,5', '4-9', '10-' (to end), '-3' (up to 3)"


def load(args: argparse.Namespace):
    """Open args.input (with args.password) as a pypdf reader."""
    return ops.open_pdf(require_file(args.input, ".pdf"), args.password)


def output(args: argparse.Namespace, suffix: str, extension: str | None = None) -> Path:
    """Output path from -o, or '<input>-<suffix>.pdf' next to the input; refuses to overwrite without --force."""
    source = args.input if extension is None else args.input.with_suffix(extension)
    path = resolve_output(args.output, source, suffix, args.force)
    if path.resolve() == args.input.resolve():
        raise DocToolsError("Output must differ from the input file")
    return path


def report(path: Path, reader, kept: int) -> None:
    print(f"Saved {path} ({kept} of {ops.page_count(reader)} pages)")


def parts_output(args: argparse.Namespace, suffix: str) -> Path:
    """Folder (or .zip with --zip) for multi-file results."""
    path = args.output or args.input.with_name(f"{args.input.stem}-{suffix}")
    if getattr(args, "zip", False) and path.suffix.lower() != ".zip":
        path = path.with_name(f"{path.name}.zip")
    if path.suffix.lower() == ".zip" and path.exists() and not args.force:
        raise DocToolsError(f"{path} already exists; pass --force to overwrite")
    return path


def report_parts(written: list[Path], path: Path, kind: str) -> None:
    if path.suffix.lower() == ".zip":
        print(f"Saved {path} ({len(written)} {kind})")
    else:
        for item in written:
            print(f"Saved {item}")


def command(sub, name: str, help_text: str, handler, output_help: str = "Output file") -> argparse.ArgumentParser:
    """A subcommand with the standard input / -o / -p / --force arguments."""
    parser = sub.add_parser(name, help=help_text, description=help_text)
    parser.add_argument("input", type=Path, help="Source PDF")
    parser.add_argument("-o", "--output", type=Path, help=output_help)
    parser.add_argument("-p", "--password", help="Password to open an encrypted PDF")
    parser.add_argument("--force", action="store_true", help="Overwrite existing output")
    parser.set_defaults(handler=handler)
    return parser
