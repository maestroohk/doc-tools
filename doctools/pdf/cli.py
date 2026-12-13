import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from doctools.common import parse_ranges, parse_sequence, require_file, resolve_output
from doctools.errors import DocToolsError
from doctools.pdf import ocr
from doctools.pdf import operations as ops

PAGE_HELP = "1-based pages: '3', '2,5', '4-9', '10-' (to end), '-3' (up to 3)"


def _load(args: argparse.Namespace):
    return ops.open_pdf(require_file(args.input, ".pdf"), args.password)


def _output(args: argparse.Namespace, suffix: str) -> Path:
    return resolve_output(args.output, args.input, suffix, args.force)


def _report(path: Path, reader, kept: int) -> None:
    total = ops.page_count(reader)
    print(f"Saved {path} ({kept} of {total} pages)")


def cmd_info(args: argparse.Namespace) -> None:
    details = ops.info(require_file(args.input, ".pdf"), args.password)
    if args.json:
        print(json.dumps({**asdict(details), "path": str(details.path)}))
        return
    print(f"File:      {details.path}")
    print(f"Pages:     {details.pages}")
    print(f"Encrypted: {'yes' if details.encrypted else 'no'}")
    for key, value in details.metadata.items():
        print(f"{key + ':':<11}{value}")


def cmd_text(args: argparse.Namespace) -> None:
    reader = _load(args)
    pages = parse_ranges(args.pages, ops.page_count(reader)) if args.pages else range(1, ops.page_count(reader) + 1)
    text = ops.extract_text(reader, pages)
    if args.output:
        resolve_output(args.output, args.input, "text", args.force).write_text(text, encoding="utf-8")
        print(f"Saved {args.output}")
    else:
        print(text)


def cmd_remove(args: argparse.Namespace) -> None:
    reader = _load(args)
    total = ops.page_count(reader)
    removed = set(parse_ranges(args.pages, total))
    kept = [n for n in range(1, total + 1) if n not in removed]
    _report(ops.write_pages(reader, kept, _output(args, "trimmed")), reader, len(kept))


def cmd_keep(args: argparse.Namespace) -> None:
    reader = _load(args)
    kept = parse_ranges(args.pages, ops.page_count(reader))
    _report(ops.write_pages(reader, kept, _output(args, "trimmed")), reader, len(kept))


def cmd_reorder(args: argparse.Namespace) -> None:
    reader = _load(args)
    order = parse_sequence(args.order, ops.page_count(reader))
    _report(ops.write_pages(reader, order, _output(args, "reordered")), reader, len(order))


def cmd_rotate(args: argparse.Namespace) -> None:
    reader = _load(args)
    total = ops.page_count(reader)
    pages = set(parse_ranges(args.pages, total)) if args.pages else set(range(1, total + 1))
    _report(ops.rotate(reader, pages, args.degrees, _output(args, "rotated")), reader, total)


def cmd_merge(args: argparse.Namespace) -> None:
    sources = []
    for item in args.inputs:
        path_text, spec = item, ""
        if "@" in item and not Path(item).is_file():
            path_text, spec = item.rsplit("@", 1)
        reader = ops.open_pdf(require_file(Path(path_text), ".pdf"), args.password)
        total = ops.page_count(reader)
        sources.append((reader, parse_sequence(spec, total) if spec else list(range(1, total + 1))))
    if len(sources) < 2:
        raise DocToolsError("Merge needs at least two inputs")
    if args.output.exists() and not args.force:
        raise DocToolsError(f"{args.output} already exists; pass --force to overwrite")
    path = ops.merge(sources, args.output)
    print(f"Saved {path} ({sum(len(p) for _, p in sources)} pages from {len(sources)} files)")


def _parts_output(args: argparse.Namespace, suffix: str) -> Path:
    output = args.output or args.input.with_name(f"{args.input.stem}-{suffix}")
    if args.zip and output.suffix.lower() != ".zip":
        output = output.with_name(f"{output.name}.zip")
    if output.suffix.lower() == ".zip" and output.exists() and not args.force:
        raise DocToolsError(f"{output} already exists; pass --force to overwrite")
    return output


def _report_parts(written: list[Path], output: Path, kind: str) -> None:
    if output.suffix.lower() == ".zip":
        print(f"Saved {output} ({len(written)} {kind})")
    else:
        for path in written:
            print(f"Saved {path}")


def cmd_split(args: argparse.Namespace) -> None:
    reader = _load(args)
    total = ops.page_count(reader)
    if args.ranges:
        groups = [parse_sequence(group, total) for group in args.ranges.split(";")]
    else:
        groups = [list(range(start, min(start + args.every, total + 1))) for start in range(1, total + 1, args.every)]
    output = _parts_output(args, "split")
    _report_parts(ops.split(reader, groups, output, args.input.stem), output, "PDFs")


def cmd_images(args: argparse.Namespace) -> None:
    reader = _load(args)
    total = ops.page_count(reader)
    pages = parse_ranges(args.pages, total) if args.pages else list(range(1, total + 1))
    output = _parts_output(args, "scans")
    written = ops.to_images(
        args.input, pages, output, args.input.stem,
        fmt=args.format, dpi=args.dpi, quality=args.quality, password=args.password,
    )
    _report_parts(written, output, "images")


def cmd_ocr(args: argparse.Namespace) -> None:
    reader = _load(args)
    pages = parse_ranges(args.pages, ops.page_count(reader)) if args.pages else None
    output = _output(args, "searchable")

    def progress(done: int, total: int) -> None:
        print(f"Read page {done} of {total}", file=sys.stderr, flush=True)

    result = ocr.make_searchable(
        args.input, output, pages, lang=args.lang, dpi=args.dpi, redo=args.redo,
        password=args.password, progress=progress,
    )
    note = f"; skipped {len(result.skipped)} that already had text" if result.skipped else ""
    print(f"Saved {output} (read text on {len(result.read)} pages{note})")


def cmd_ocr_langs(args: argparse.Namespace) -> None:
    langs = ocr.languages()
    print(json.dumps(langs) if args.json else "\n".join(langs))


def cmd_protect(args: argparse.Namespace) -> None:
    reader = _load(args)
    path = ops.set_password(reader, args.new_password, _output(args, "protected"))
    print(f"Saved {path} (password protected)")


def cmd_unlock(args: argparse.Namespace) -> None:
    reader = _load(args)
    path = ops.set_password(reader, None, _output(args, "unlocked"))
    print(f"Saved {path} (no password)")


def _command(sub, name: str, help_text: str, handler, output_help: str = "Output file") -> argparse.ArgumentParser:
    parser = sub.add_parser(name, help=help_text, description=help_text)
    parser.add_argument("input", type=Path, help="Source PDF")
    parser.add_argument("-o", "--output", type=Path, help=output_help)
    parser.add_argument("-p", "--password", help="Password to open an encrypted PDF")
    parser.add_argument("--force", action="store_true", help="Overwrite existing output")
    parser.set_defaults(handler=handler)
    return parser


def register(formats: argparse._SubParsersAction) -> None:
    parser = formats.add_parser("pdf", help="Read and modify PDF files", description="Read and modify PDF files.")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    _command(sub, "info", "Show page count, encryption and metadata", cmd_info).add_argument(
        "--json", action="store_true", help="Print as JSON"
    )

    _command(sub, "text", "Extract text (to screen, or a file with -o)", cmd_text, "Text file to write").add_argument(
        "--pages", help=PAGE_HELP
    )

    _command(sub, "remove", "Remove pages and save", cmd_remove).add_argument("pages", help=PAGE_HELP)

    _command(sub, "keep", "Keep only these pages and save", cmd_keep).add_argument("pages", help=PAGE_HELP)

    _command(sub, "reorder", "Save pages in a new order (pages may repeat)", cmd_reorder).add_argument(
        "order", help="New order, e.g. '3,1-2,4-'"
    )

    rotate = _command(sub, "rotate", "Rotate pages and save", cmd_rotate)
    rotate.add_argument("degrees", type=int, help="90, 180, 270 or negative")
    rotate.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")

    merge = sub.add_parser("merge", help="Join several PDFs into one", description="Join several PDFs into one.")
    merge.add_argument("inputs", nargs="+", help="PDFs in order; append @pages to take only some, e.g. a.pdf@1-3")
    merge.add_argument("-o", "--output", type=Path, required=True, help="Merged PDF")
    merge.add_argument("-p", "--password", help="Password shared by encrypted inputs")
    merge.add_argument("--force", action="store_true", help="Overwrite existing output")
    merge.set_defaults(handler=cmd_merge)

    split = _command(sub, "split", "Split into several PDFs", cmd_split, "Folder for the parts")
    how = split.add_mutually_exclusive_group()
    how.add_argument("--every", type=int, default=1, help="Pages per part (default: 1)")
    how.add_argument("--ranges", help="Parts separated by ';', e.g. '1-3;4-8;9-'")
    split.add_argument("--zip", action="store_true", help="Save the parts in one .zip instead of a folder")

    images = _command(
        sub, "images", "Save each page as an image (turn a scanned PDF into individual scans)",
        cmd_images, "Folder (or .zip) for the images",
    )
    images.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    images.add_argument(
        "--format", choices=ops.EXPORT_FORMATS, default="original",
        help="original = copy each page's scan out untouched (fast; other pages become JPG); or jpg/png (default: original)",
    )
    images.add_argument("--dpi", type=int, default=300, help="Resolution when rendering (default: 300)")
    images.add_argument("--quality", type=int, default=90, help="JPEG quality 1-95 (default: 90)")
    images.add_argument("--zip", action="store_true", help="Save the images in one .zip instead of a folder")

    ocr_cmd = _command(sub, "ocr", "Make a scanned PDF searchable (adds an invisible text layer)", cmd_ocr)
    ocr_cmd.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
    ocr_cmd.add_argument("--lang", default="eng", help="Tesseract language(s), e.g. 'eng' or 'eng+fra' (default: eng)")
    ocr_cmd.add_argument("--dpi", type=int, default=300, help="Resolution used for reading (default: 300)")
    ocr_cmd.add_argument("--redo", action="store_true", help="Also read pages that already have text")

    langs = sub.add_parser("ocr-langs", help="List installed OCR languages", description="List installed OCR languages.")
    langs.add_argument("--json", action="store_true", help="Print as JSON")
    langs.set_defaults(handler=cmd_ocr_langs)

    _command(sub, "protect", "Save a password-protected copy", cmd_protect).add_argument(
        "new_password", help="Password required to open the new file"
    )

    _command(sub, "unlock", "Save a copy without a password (needs -p)", cmd_unlock)
