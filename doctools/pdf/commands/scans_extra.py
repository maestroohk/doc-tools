"""Commands: from-images, remove-blank, compress."""

import argparse
import json
from pathlib import Path

from doctools import progress
from doctools.common import require_file
from doctools.errors import DocToolsError
from doctools.pdf import operations as ops
from doctools.pdf import scans_extra as scans
from doctools.pdf.cliutil import command, load, output


def _progress(label: str, human: bool = True):
    # These callbacks run as each item starts, hence before=True.
    return progress.step("Step {done} of {total}" if human else None, label, before=True)


def _size(count: int) -> str:
    for unit in ("bytes", "KB", "MB"):
        if count < 1024 or unit == "MB":
            return f"{count} {unit}" if unit == "bytes" else f"{count:.1f} {unit}"
        count /= 1024
    return f"{count:.1f} GB"


def cmd_from_images(args: argparse.Namespace) -> None:
    paths = [require_file(Path(p)) for p in args.images]
    out: Path = args.output
    if out.exists() and not args.force:
        raise DocToolsError(f"{out} already exists; pass --force to overwrite")
    if any(out.resolve() == p.resolve() for p in paths):
        raise DocToolsError("Output must differ from the input files")
    pages = scans.images_to_pdf(
        paths, out, args.page_size, args.margin, args.dpi, _progress("Adding image {done} of {total}") if len(paths) > 1 else None
    )
    print(f"Saved {out} ({pages} page{'s' if pages != 1 else ''} from {len(paths)} image{'s' if len(paths) != 1 else ''})")


def _pages_text(pages: list[int]) -> str:
    return ", ".join(str(n) for n in pages) or "none"


def cmd_remove_blank(args: argparse.Namespace) -> None:
    reader = load(args)
    total = ops.page_count(reader)
    # People see steps only for longer files; the web UI always gets progress.
    results = scans.find_blank(args.input, args.threshold, args.password, _progress("Checking page {done} of {total}", total > 10))
    blank = [r.page for r in results if r.blank]
    if args.json:
        print(json.dumps({
            "threshold": args.threshold,
            "pages": [{"page": r.page, "ink": r.ink, "blank": r.blank, "empty": r.empty} for r in results],
            "blank": blank,
        }))
        return
    if args.list:
        for r in results:
            note = "blank (empty)" if r.empty else "blank" if r.blank else ""
            print(f"Page {r.page:>4}  ink {r.ink:6.3f}%  {note}".rstrip())
        print(f"{len(blank)} of {total} pages blank: {_pages_text(blank)}")
        return
    if len(blank) == total:
        raise DocToolsError("Every page looks blank; nothing to save (try a lower --threshold)")
    path = output(args, "no-blanks")
    kept = [n for n in range(1, total + 1) if n not in set(blank)]
    ops.write_pages(reader, kept, path)
    if blank:
        print(f"Saved {path} (removed {len(blank)} blank page{'s' if len(blank) != 1 else ''}: {_pages_text(blank)}; {len(kept)} of {total} pages left)")
    else:
        print(f"Saved {path} (no blank pages found; {total} pages kept)")


def cmd_compress(args: argparse.Namespace) -> None:
    load(args)  # checks the file and password before any work
    preset_dpi, preset_quality = scans.PRESETS[args.preset]
    path = output(args, "small")
    result = scans.compress(
        args.input, path,
        preset_dpi if args.dpi is None else args.dpi,
        preset_quality if args.quality is None else args.quality,
        args.grayscale,
        args.password, _progress("Shrinking page {done} of {total}"),
    )
    before, after = _size(result.before), _size(result.after)
    if result.kept_original:
        print(f"Saved {path} (already compact: {before}; could not make it smaller, kept the original)")
    else:
        print(f"Saved {path} ({before} -> {after}, {result.saved_percent:.0f}% smaller)")


def register(sub) -> None:
    images = sub.add_parser(
        "from-images", help="Turn images (JPG, PNG, TIFF...) into one PDF, one page per image",
        description="Turn images (JPG, PNG, TIFF...) into one PDF, one page per image. JPEGs are embedded unchanged.",
    )
    images.add_argument("images", nargs="+", help="Image files, in page order")
    images.add_argument("-o", "--output", type=Path, required=True, help="PDF to write")
    images.add_argument(
        "--page-size", choices=scans.PAGE_CHOICES, default="fit",
        help="fit = each page is exactly the image size; a4/letter = image centred on the page (default: fit)",
    )
    images.add_argument("--margin", type=float, help="Margin in mm (default: 0 for fit, 10 for a4/letter)")
    images.add_argument("--dpi", type=float, help=f"Image resolution for 'fit' (default: the image's own, else {scans.DEFAULT_DPI})")
    images.add_argument("--force", action="store_true", help="Overwrite existing output")
    images.set_defaults(handler=cmd_from_images)

    blank = command(sub, "remove-blank", "Find and remove blank pages (e.g. backs of single-sided scans)", cmd_remove_blank)
    blank.add_argument(
        "--threshold", type=float, default=scans.DEFAULT_BLANK_THRESHOLD,
        help=f"Most ink (percent of the page) a page may have and still count as blank (default: {scans.DEFAULT_BLANK_THRESHOLD})",
    )
    blank.add_argument("--list", action="store_true", help="Only list pages and their ink; save nothing")
    blank.add_argument("--json", action="store_true", help="Only report, as JSON; save nothing")

    shrink = command(sub, "compress", "Shrink a PDF by downsampling and recompressing its images", cmd_compress)
    shrink.add_argument(
        "--preset", choices=list(scans.PRESETS), default="screen",
        help="email = 100 DPI q60, screen = 150 DPI q70, print = 300 DPI q85 (default: screen)",
    )
    shrink.add_argument("--dpi", type=int, help="Downsample images above this resolution (overrides the preset)")
    shrink.add_argument("--quality", type=int, help="JPEG quality 1-95 (overrides the preset)")
    shrink.add_argument("--grayscale", action="store_true", help="Convert colour images to greyscale")
