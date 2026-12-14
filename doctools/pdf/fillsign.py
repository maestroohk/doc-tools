"""Fill & sign: place text, dates, ticks, crosses, lines and images (signatures) on pages.

Items are positioned in fractions of the page *as the viewer shows it* (crop box after /Rotate) with
a top-left origin, which is what a browser preview gives: x/y is the top-left corner of the item's
box, w/h its size. Everything is drawn as ordinary page content (flattened), never as annotations,
so it prints and can't be moved afterwards.

Text uses the standard 14 PDF fonts (see doctools.pdf.draw): Latin-1 / Windows-1252 only.
"""

import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

from doctools.errors import DocToolsError
from doctools.pdf import draw
from doctools.pdf import operations as ops

TYPES = ("text", "date", "check", "cross", "line", "image")
FONTS = {
    "helvetica": ("Helvetica", "Helvetica-Bold"),
    "times": ("Times-Roman", "Times-Bold"),
    "courier": ("Courier", "Courier-Bold"),
}
# Text layout, in units of the font size, matching a browser box with `line-height: 1.2` in Arial,
# Times New Roman or Courier New (what the web preview uses): the first baseline sits BASELINE below
# the top of the box, later lines LINE_HEIGHT apart.
LINE_HEIGHT = 1.2
BASELINE = {"Helvetica": 0.95, "Times": 0.94, "Courier": 0.87}
TOLERANCE = 0.01
MAX_ITEMS = 5000
MAX_TEXT = 5000


@dataclass
class Item:
    number: int  # 1-based position in the list, for error messages
    page: int
    kind: str
    x: float
    y: float
    w: float
    h: float
    text: str = ""
    size: float = 12.0
    font: str = "Helvetica"
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    width: float = 1.5
    path: Path | None = None
    extra: dict = field(default_factory=dict)


# ---------- Reading and validating items ----------

def _number(raw: dict, key: str, label: str, default: float | None = None) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        if value is None:
            raise DocToolsError(f"{label}: '{key}' is missing")
        raise DocToolsError(f"{label}: '{key}' must be a number")
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        raise DocToolsError(f"{label}: '{key}' must be a number")
    return value


def _fraction(raw: dict, key: str, label: str, low: float = 0.0, default: float | None = None) -> float:
    value = _number(raw, key, label, default)
    if not low - TOLERANCE <= value <= 1 + TOLERANCE:
        raise DocToolsError(f"{label}: '{key}' must be between {low:g} and 1 (a fraction of the page), not {value:g}")
    return value


def _font(raw: dict, label: str) -> str:
    name = str(raw.get("font", "helvetica") or "helvetica").strip().lower()
    bold = bool(raw.get("bold", False))
    if name.endswith("-bold"):
        name, bold = name[:-5], True
    if name not in FONTS:
        raise DocToolsError(f"{label}: font must be one of {', '.join(FONTS)} (optionally with '-bold')")
    return FONTS[name][1 if bold else 0]


def parse_items(data, page_count: int, base: Path | None = None) -> list[Item]:
    """Validate raw items (a list of dicts, e.g. from JSON). Image paths are resolved against `base`."""
    if not isinstance(data, list):
        raise DocToolsError("Items must be a JSON list of objects")
    if not data:
        raise DocToolsError("There are no items to place")
    if len(data) > MAX_ITEMS:
        raise DocToolsError(f"Too many items (at most {MAX_ITEMS})")
    items = []
    for number, raw in enumerate(data, start=1):
        label = f"Item {number}"
        if not isinstance(raw, dict):
            raise DocToolsError(f"{label}: must be an object")
        kind = raw.get("type")
        if kind not in TYPES:
            raise DocToolsError(f"{label}: type must be one of {', '.join(TYPES)}, not {kind!r}")
        page = raw.get("page")
        if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= page_count:
            raise DocToolsError(f"{label}: page must be a whole number from 1 to {page_count}, not {page!r}")
        x = _fraction(raw, "x", label)
        y = _fraction(raw, "y", label)
        if kind == "line":
            # A line runs from (x, y) to (x + w, y + h), in any direction.
            w = _fraction(raw, "w", label, low=-1, default=0)
            h = _fraction(raw, "h", label, low=-1, default=0)
            if not (-TOLERANCE <= x + w <= 1 + TOLERANCE and -TOLERANCE <= y + h <= 1 + TOLERANCE):
                raise DocToolsError(f"{label}: the line's end point is outside the page")
        else:
            optional = 0 if kind in ("text", "date") else None
            w = _fraction(raw, "w", label, default=optional)
            h = _fraction(raw, "h", label, default=optional)
            if x + w > 1 + TOLERANCE or y + h > 1 + TOLERANCE:
                raise DocToolsError(f"{label}: the box runs off the page (x + w and y + h must be at most 1)")
            if kind not in ("text", "date") and (w <= 0 or h <= 0):
                raise DocToolsError(f"{label}: w and h must be greater than 0")
        item = Item(number, page, kind, x, y, w, h)
        try:
            item.color = draw.parse_color(str(raw.get("color", "#000000")))
        except DocToolsError as error:
            raise DocToolsError(f"{label}: {error}") from None

        if kind in ("text", "date"):
            text = raw.get("text")
            if not isinstance(text, str) or not text.strip():
                raise DocToolsError(f"{label}: 'text' is missing or empty")
            if len(text) > MAX_TEXT:
                raise DocToolsError(f"{label}: text is too long (at most {MAX_TEXT} characters)")
            text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
            try:
                draw.encode(text.replace("\n", ""))
            except DocToolsError as error:
                raise DocToolsError(f"{label}: {error}") from None
            item.text = text
            item.size = _number(raw, "size", label, 12)
            if not 1 <= item.size <= 400:
                raise DocToolsError(f"{label}: size must be between 1 and 400 points")
            item.font = _font(raw, label)
        elif kind in ("check", "cross", "line"):
            default = 1.5 if kind == "line" else 0
            item.width = _number(raw, "width", label, default)
            if not 0 <= item.width <= 50:
                raise DocToolsError(f"{label}: width must be between 0 and 50 points")
            if kind == "line" and item.width == 0:
                raise DocToolsError(f"{label}: width must be greater than 0")
        elif kind == "image":
            path = raw.get("path")
            if not isinstance(path, str) or not path.strip():
                raise DocToolsError(f"{label}: 'path' to a PNG or JPG image is missing")
            resolved = Path(path)
            if not resolved.is_absolute() and base is not None:
                resolved = base / resolved
            if not resolved.is_file():
                raise DocToolsError(f"{label}: image not found: {path}")
            if resolved.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                raise DocToolsError(f"{label}: {resolved.name} is not a PNG or JPG image")
            item.path = resolved
        items.append(item)
    return items


def load_items(path: Path, page_count: int) -> list[Item]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise DocToolsError(f"File not found: {path}") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise DocToolsError(f"{path.name} is not valid JSON: {error}") from None
    return parse_items(data, page_count, base=path.parent)


# ---------- Drawing ----------

def _box(item: Item, width: float, height: float) -> tuple[float, float, float, float]:
    """(left, bottom, right, top) of the item in visual points, y up."""
    left = item.x * width
    top = height - item.y * height
    return left, top - item.h * height, left + item.w * width, top


def _stroke_color(rgb) -> str:
    return " ".join(draw.num(v) for v in rgb) + " RG"


def _text(item: Item, font_name: str, width: float, height: float) -> str:
    left, _, _, top = _box(item, width, height)
    lines = item.text.split("\n")
    baseline = BASELINE[item.font.split("-")[0]]
    placed = [
        (left, top - item.size * (baseline + LINE_HEIGHT * i), line)
        for i, line in enumerate(lines)
        if line
    ]
    return f"{draw.fill_color(item.color)}\n{draw.show_text(font_name, item.size, placed)}"


def _mark(item: Item, width: float, height: float) -> str:
    """A tick or a cross as stroked paths filling the item's box."""
    left, bottom, right, top = _box(item, width, height)
    bw, bh = right - left, top - bottom
    stroke = item.width or max(0.5, 0.12 * min(bw, bh))

    def point(fx: float, fy: float) -> str:  # fractions of the box, y up
        return f"{draw.num(left + fx * bw)} {draw.num(bottom + fy * bh)}"

    if item.kind == "check":
        path = f"{point(0.12, 0.52)} m {point(0.40, 0.18)} l {point(0.88, 0.85)} l S"
    else:
        path = f"{point(0.15, 0.15)} m {point(0.85, 0.85)} l S {point(0.15, 0.85)} m {point(0.85, 0.15)} l S"
    return f"{_stroke_color(item.color)} {draw.num(stroke)} w 1 J 1 j\n{path}"


def _line(item: Item, width: float, height: float) -> str:
    x0, y0 = item.x * width, height - item.y * height
    x1, y1 = (item.x + item.w) * width, height - (item.y + item.h) * height
    return (
        f"{_stroke_color(item.color)} {draw.num(item.width)} w 1 J\n"
        f"{draw.num(x0)} {draw.num(y0)} m {draw.num(x1)} {draw.num(y1)} l S"
    )


def _image(item: Item, name: str, width: float, height: float) -> str:
    left, bottom, right, top = _box(item, width, height)
    return f"q {draw.num(right - left)} 0 0 {draw.num(top - bottom)} {draw.num(left)} {draw.num(bottom)} cm /{name} Do Q"


def place(reader: PdfReader, output: Path, items: list[Item]) -> tuple[int, int]:
    """Draw every item on its page. Returns (items placed, pages changed)."""
    by_page: dict[int, list[Item]] = defaultdict(list)
    for item in items:
        by_page[item.page].append(item)

    writer = ops._new_writer(reader)
    fonts: dict[str, object] = {}
    images: dict[Path, object] = {}
    for item in items:
        if item.kind in ("text", "date") and item.font not in fonts:
            fonts[item.font] = writer._add_object(draw.font_dict(item.font))
        if item.kind == "image":
            key = item.path.resolve()
            if key not in images:
                try:
                    images[key] = draw.image_xobject(writer, key)[0]
                except DocToolsError as error:
                    raise DocToolsError(f"Item {item.number}: {error}") from None

    for number, source in enumerate(reader.pages, start=1):
        page = writer.add_page(source)
        if number not in by_page:
            continue
        width, height, to_user = draw.visual_box(page)
        names: dict[object, str] = {}

        def resource(category: str, base: str, ref) -> str:
            if id(ref) not in names:
                names[id(ref)] = draw.add_resource(page, category, base, ref)
            return names[id(ref)]

        parts = [draw.cm(to_user)]
        for item in by_page[number]:
            if item.kind in ("text", "date"):
                parts.append(_text(item, resource("/Font", "DTFsF", fonts[item.font]), width, height))
            elif item.kind in ("check", "cross"):
                parts.append(f"q\n{_mark(item, width, height)}\nQ")
            elif item.kind == "line":
                parts.append(f"q\n{_line(item, width, height)}\nQ")
            else:
                parts.append(_image(item, resource("/XObject", "DTFsIm", images[item.path.resolve()]), width, height))
        draw.add_content(writer, page, "\n".join(parts))
    ops._write(writer, output)
    return len(items), len(by_page)


# ---------- Signature image from a typed name ----------

_FONT_DIRS = [
    Path("C:/Windows/Fonts"),
    Path.home() / "AppData/Local/Microsoft/Windows/Fonts",
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path.home() / ".fonts",
    Path.home() / ".local/share/fonts",
    Path("/Library/Fonts"),
    Path("/System/Library/Fonts"),
]
# Cursive fonts in order of preference (file names, case-insensitive).
_SCRIPT_FONTS = [
    "segoesc.ttf",            # Segoe Script
    "BRUSHSCI.TTF",           # Brush Script MT
    "LHANDW.TTF",             # Lucida Handwriting
    "Inkfree.ttf",            # Ink Free
    "segoepr.ttf",            # Segoe Print
    "FREESCPT.TTF",           # Freestyle Script
    "MISTRAL.TTF",
    "Z003-MediumItalic.otf",  # URW Z003 (Linux, Zapf Chancery clone)
    "z003-mediumitalic.ttf",
    "URWChanceryL-MediItal.otf",
    "Brush Script.ttf",
    "Apple Chancery.ttf",
]
_ITALIC_SERIF = ["timesi.ttf", "georgiai.ttf", "DejaVuSerif-Italic.ttf", "LiberationSerif-Italic.ttf", "NimbusRoman-Italic.otf"]
SIGNATURE_STYLES = (1, 2, 3)


def _find_fonts(names: list[str]) -> list[Path]:
    wanted = {name.lower(): i for i, name in enumerate(names)}
    found: dict[int, Path] = {}
    for folder in _FONT_DIRS:
        if not folder.is_dir():
            continue
        try:
            candidates = folder.rglob("*") if folder.name == "fonts" or "share" in folder.parts else folder.iterdir()
            for path in candidates:
                index = wanted.get(path.name.lower())
                if index is not None and index not in found:
                    found[index] = path
        except OSError:
            continue
    return [found[i] for i in sorted(found)]


def signature_fonts() -> list[Path]:
    """Cursive fonts available on this system, best first, then italic serif fallbacks."""
    return _find_fonts(_SCRIPT_FONTS) + _find_fonts(_ITALIC_SERIF)


def signature_image(text: str, output: Path, style: int = 1, color: str = "#000000", height: int = 160) -> Path:
    """Render `text` as a signature-like PNG with a transparent background, trimmed to the ink."""
    from PIL import Image, ImageDraw, ImageFont

    text = " ".join(text.split())
    if not text:
        raise DocToolsError("Type the name to turn into a signature")
    if len(text) > 100:
        raise DocToolsError("The name is too long (at most 100 characters)")
    if style not in SIGNATURE_STYLES:
        raise DocToolsError("Style must be 1, 2 or 3")
    rgb = tuple(round(v * 255) for v in draw.parse_color(color))

    fonts = signature_fonts()
    font = None
    slant = 0.0
    if fonts:
        path = fonts[min(style, len(fonts)) - 1]
        try:
            font = ImageFont.truetype(str(path), height)
        except OSError:
            font = None
    if font is None:
        font = ImageFont.load_default(height)
        slant = 0.25  # fake an italic

    measure = ImageDraw.Draw(Image.new("L", (1, 1)))
    left, top, right, bottom = measure.textbbox((0, 0), text, font=font)
    pad = height // 2
    canvas = Image.new("RGBA", (right - left + 2 * pad, bottom - top + 2 * pad), rgb + (0,))
    ImageDraw.Draw(canvas).text((pad - left, pad - top), text, font=font, fill=rgb + (255,))
    if slant:
        w, h = canvas.size
        canvas = canvas.transform((w + int(slant * h), h), Image.Transform.AFFINE,
                                  (1, slant, -slant * h, 0, 1, 0), Image.Resampling.BICUBIC)
    box = canvas.getchannel("A").getbbox()
    if box is None:
        raise DocToolsError("The signature came out empty; try another style")
    margin = max(4, height // 20)
    box = (max(0, box[0] - margin), max(0, box[1] - margin),
           min(canvas.width, box[2] + margin), min(canvas.height, box[3] + margin))
    canvas.crop(box).save(output, "PNG")
    return output
