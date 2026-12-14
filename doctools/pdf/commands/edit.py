"""`doctools pdf watermark | number | resize | crop`: edit what pages show."""

from pathlib import Path

from doctools.common import parse_ranges, require_file
from doctools.errors import DocToolsError
from doctools.pdf import edit as ops
from doctools.pdf.cliutil import PAGE_HELP, command, load, output


def _pages(args, reader):
    return parse_ranges(args.pages, len(reader.pages)) if args.pages else None


def _plural(count: int, word: str = "page") -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _size(value: str) -> float | None:
    if value.strip().lower() == "auto":
        return None
    try:
        return float(value)
    except ValueError:
        raise DocToolsError(f"Size must be a number or 'auto', not '{value}'") from None


def cmd_watermark(args):
    reader = load(args)
    if args.text is None and args.image is None:
        raise DocToolsError("Give --text or --image")
    image = require_file(args.image, ".png", ".jpg", ".jpeg") if args.image else None
    path = output(args, "watermarked")
    count = ops.watermark(
        reader, path, text=args.text, image=image, opacity=args.opacity, angle=args.angle,
        size=_size(args.size), color=args.color, position=args.position, behind=args.behind,
        pages=_pages(args, reader),
    )
    print(f"Saved {path} (watermarked {_plural(count)} of {len(reader.pages)})")


def cmd_number(args):
    reader = load(args)
    if args.digits is not None and args.bates is None:
        raise DocToolsError("--digits only applies with --bates")
    path = output(args, "numbered")
    count = ops.number_pages(
        reader, path, fmt=args.format, position=args.position or ("bottom-right" if args.bates else "bottom-center"),
        start=args.start, skip_first=args.skip_first, pages=_pages(args, reader), size=args.size,
        margin=args.margin, bates=args.bates, digits=args.digits or 6,
    )
    print(f"Saved {path} (numbered {_plural(count)} of {len(reader.pages)})")


def cmd_resize(args):
    reader = load(args)
    path = output(args, "resized")
    count = ops.resize(reader, path, size=args.size, fit=args.fit, orientation=args.orientation, pages=_pages(args, reader))
    print(f"Saved {path} (resized {_plural(count)} of {len(reader.pages)})")


def cmd_crop(args):
    reader = load(args)
    if args.auto == (args.margins is not None):
        raise DocToolsError("Give either --margins or --auto")
    path = output(args, "cropped")
    result = ops.crop(
        reader, path, margins=ops.parse_margins(args.margins) if args.margins else None, auto=args.auto,
        padding=args.padding, unit=args.unit, pages=_pages(args, reader), source=args.input, password=args.password,
    )
    note = f"; {_plural(len(result.blank))} left as is (blank)" if result.blank else ""
    print(f"Saved {path} (cropped {_plural(len(result.cropped))} of {len(reader.pages)}{note})")


def register(sub):
    p = command(sub, "watermark", "Stamp text (e.g. CONFIDENTIAL) or an image across pages", cmd_watermark)
    kind = p.add_mutually_exclusive_group()
    kind.add_argument("--text", help="Watermark text (Latin characters; drawn in Helvetica Bold)")
    kind.add_argument("--image", type=Path, help="PNG or JPG image to stamp (embedded once, reused on every page)")
    p.add_argument("--opacity", type=float, default=0.25, help="0-1 (default: 0.25)")
    p.add_argument("--angle", type=float, default=45, help="Degrees counter-clockwise (default: 45)")
    p.add_argument("--size", default="60", help="Text: points, or 'auto' to fit the page. Image: %% of page width (default: 60)")
    p.add_argument("--color", default="#c8102e", help="Text colour (default: #c8102e)")
    p.add_argument("--position", default="center", choices=ops.WATERMARK_POSITIONS, help="Where to stamp (default: center)")
    p.add_argument("--behind", action="store_true", help="Draw under the page content instead of on top")
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")

    p = command(sub, "number", "Add page numbers or Bates numbers", cmd_number)
    p.add_argument("--format", default="Page {n} of {total}",
                   help="Text with {n} (page number) and {total} (last page number) (default: 'Page {n} of {total}')")
    p.add_argument("--position", choices=ops.NUMBER_POSITIONS, help="Default: bottom-center (bottom-right for Bates)")
    p.add_argument("--start", type=int, default=1, help="Number of the first page (default: 1)")
    p.add_argument("--skip-first", action="store_true",
                   help="Leave page 1 unnumbered; it still counts, so page 2 shows the second number")
    p.add_argument("--pages", help=f"Pages to print numbers on; others are still counted. {PAGE_HELP} (default: all)")
    p.add_argument("--size", type=float, default=10, help="Font size in points (default: 10)")
    p.add_argument("--margin", type=float, default=36, help="Distance from the page edge in points (default: 36)")
    p.add_argument("--bates", metavar="PREFIX", help="Bates numbering: PREFIX plus a zero-padded number, e.g. ABC000123")
    p.add_argument("--digits", type=int, help="Digits in a Bates number (default: 6)")

    p = command(sub, "resize", "Change the page size (e.g. Letter to A4), scaling the content to fit", cmd_resize)
    p.add_argument("--size", required=True, help="a4, letter, legal, a3, a5, or WxH with mm/in/pt, e.g. 210x297mm")
    p.add_argument("--fit", default="contain", choices=ops.FITS,
                   help="contain: whole page fits; cover: fill the page, trimming edges; stretch: distort to fill (default: contain)")
    p.add_argument("--orientation", default="auto", choices=ops.ORIENTATIONS,
                   help="auto follows each page's own orientation (default: auto)")
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")

    p = command(sub, "crop", "Trim page margins, by hand or automatically to the content", cmd_crop)
    how = p.add_mutually_exclusive_group()
    how.add_argument("--margins", help="top,right,bottom,left to trim from the visible page (or one number for all)")
    how.add_argument("--auto", action="store_true", help="Crop each page to its content (blank pages are left as is)")
    p.add_argument("--padding", type=float, default=5, help="Space kept around the content with --auto (default: 5)")
    p.add_argument("--unit", default="mm", choices=list(ops.UNITS), help="Unit for --margins and --padding (default: mm)")
    p.add_argument("--pages", help=f"{PAGE_HELP} (default: all)")
