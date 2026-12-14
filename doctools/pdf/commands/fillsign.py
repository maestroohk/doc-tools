"""`doctools pdf place | signature-image`: fill in and sign pages."""

from pathlib import Path

from doctools.errors import DocToolsError
from doctools.pdf import fillsign as ops
from doctools.pdf.cliutil import command, load, output


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def cmd_place(args):
    reader = load(args)
    items = ops.load_items(args.items, len(reader.pages))
    path = output(args, "signed")
    placed, pages = ops.place(reader, path, items)
    print(f"Saved {path} (placed {_plural(placed, 'item')} on {_plural(pages, 'page')})")


def cmd_signature_image(args):
    path: Path = args.output
    if path.suffix.lower() != ".png":
        raise DocToolsError("The signature image must be saved as a .png file")
    if path.exists() and not args.force:
        raise DocToolsError(f"{path} already exists; pass --force to overwrite")
    path.parent.mkdir(parents=True, exist_ok=True)
    ops.signature_image(args.text, path, style=args.style, color=args.color)
    print(f"Saved {path} (signature style {args.style})")


def register(sub):
    p = command(sub, "place", "Fill in and sign: place text, dates, ticks, lines and images on pages", cmd_place)
    p.add_argument(
        "--items", type=Path, required=True,
        help="JSON list of items, e.g. [{\"page\": 1, \"type\": \"text\", \"x\": 0.1, \"y\": 0.2, \"text\": \"Jane\"}]. "
             "x/y/w/h are fractions of the page as displayed, from the top-left corner. Types: "
             "text and date (text, size, font helvetica|times|courier[-bold], color), check and cross (w, h, color), "
             "line (to x+w, y+h; width, color), image (path to a PNG/JPG, w, h)",
    )

    p = sub.add_parser(
        "signature-image",
        help="Turn a typed name into a signature-like PNG with a transparent background",
        description="Turn a typed name into a signature-like PNG with a transparent background, "
                    "using a handwriting font installed on this computer (italic serif if none is found).",
    )
    p.add_argument("--text", required=True, help="Name to write, e.g. 'Jane Doe'")
    p.add_argument("--style", type=int, default=1, choices=ops.SIGNATURE_STYLES, help="Handwriting style 1-3 (default: 1)")
    p.add_argument("--color", default="#000000", help="Ink colour (default: #000000)")
    p.add_argument("-o", "--output", type=Path, default=Path("signature.png"), help="PNG file (default: signature.png)")
    p.add_argument("--force", action="store_true", help="Overwrite existing output")
    p.set_defaults(handler=cmd_signature_image)
