"""Low-level helpers for drawing on existing PDF pages: vector text in the standard fonts, images,
transparency, and the "visible page" coordinate system.

Everything is drawn in *visual* coordinates: (0, 0) is the bottom-left corner of the page as a
viewer shows it (inside the crop box, after /Rotate), x to the right, y up, in points. `visual_box`
returns the matrix that maps those coordinates into the page's own user space, so callers never
deal with rotation or odd mediabox origins themselves.

Text uses the standard 14 fonts with WinAnsiEncoding, so only Latin-1 / Windows-1252 characters can
be drawn; anything else raises a DocToolsError naming the character.
"""

import zlib
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    IndirectObject,
    NameObject,
    NumberObject,
    RectangleObject,
    StreamObject,
)

from doctools.errors import DocToolsError

Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

# Fallbacks if pypdf's bundled font metrics move: (ascent, average width) per 1000 units.
_FALLBACK = {"ascent": 718, "width": 600}


# ---------- Geometry ----------

def multiply(first: Matrix, second: Matrix) -> Matrix:
    """The matrix that applies `first`, then `second` (PDF row-vector convention)."""
    a1, b1, c1, d1, e1, f1 = first
    a2, b2, c2, d2, e2, f2 = second
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def invert(m: Matrix) -> Matrix:
    a, b, c, d, e, f = m
    det = a * d - b * c
    if abs(det) < 1e-12:
        raise DocToolsError("Page has a degenerate transformation")
    ia, ib, ic, id_ = d / det, -b / det, -c / det, a / det
    return (ia, ib, ic, id_, -(e * ia + f * ic), -(e * ib + f * id_))


def apply(m: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def translate(x: float, y: float) -> Matrix:
    return (1.0, 0.0, 0.0, 1.0, x, y)


def scale(sx: float, sy: float | None = None) -> Matrix:
    return (sx, 0.0, 0.0, sx if sy is None else sy, 0.0, 0.0)


def rotate(degrees: float) -> Matrix:
    import math

    r = math.radians(degrees)
    cos, sin = math.cos(r), math.sin(r)
    return (cos, sin, -sin, cos, 0.0, 0.0)


def map_rect(m: Matrix, x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float, float]:
    """Bounding box of a rectangle after transforming it."""
    points = [apply(m, x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def num(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def cm(m: Matrix) -> str:
    return " ".join(num(v) for v in m) + " cm"


def rotation_of(page) -> int:
    return int(page.get("/Rotate", 0) or 0) % 360


def visual_box(page) -> tuple[float, float, Matrix]:
    """(width, height, matrix) of the page as displayed: the crop box after /Rotate.

    The matrix maps visual coordinates (origin bottom-left of what the viewer shows) to user space.
    """
    box = page.cropbox
    x0, y0, x1, y1 = float(box.left), float(box.bottom), float(box.right), float(box.top)
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    rotation = rotation_of(page)
    if rotation == 90:
        return y1 - y0, x1 - x0, (0.0, 1.0, -1.0, 0.0, x1, y0)
    if rotation == 180:
        return x1 - x0, y1 - y0, (-1.0, 0.0, 0.0, -1.0, x1, y1)
    if rotation == 270:
        return y1 - y0, x1 - x0, (0.0, -1.0, 1.0, 0.0, x0, y1)
    return x1 - x0, y1 - y0, (1.0, 0.0, 0.0, 1.0, x0, y0)


def visual_to_user_rect(page, left: float, bottom: float, right: float, top: float) -> RectangleObject:
    """A rectangle in visual coordinates as a user-space RectangleObject."""
    _, _, m = visual_box(page)
    return RectangleObject([FloatObject(round(v, 4)) for v in map_rect(m, left, bottom, right, top)])


# ---------- Text ----------

def _metrics(font: str):
    try:
        from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS

        return CORE_FONT_METRICS.get(font)
    except Exception:  # pragma: no cover - only if pypdf reorganises its internals
        return None


def encode(text: str) -> bytes:
    """Text as WinAnsi bytes; the standard fonts cannot show other characters."""
    try:
        return text.encode("cp1252")
    except UnicodeEncodeError as error:
        bad = text[error.start]
        raise DocToolsError(
            f"The character '{bad}' (U+{ord(bad):04X}) can't be drawn with the built-in PDF fonts; "
            "use Latin letters, digits and common punctuation"
        ) from None


def text_width(text: str, font: str, size: float) -> float:
    encode(text)
    metrics = _metrics(font)
    if metrics is None:
        return len(text) * _FALLBACK["width"] * size / 1000
    widths = metrics.character_widths
    default = widths.get("default", _FALLBACK["width"])
    return sum(widths.get(ch, default) for ch in text) * size / 1000


def ascent(font: str, size: float) -> float:
    """Height of capital letters above the baseline."""
    metrics = _metrics(font)
    cap = metrics.font_descriptor.cap_height if metrics else _FALLBACK["ascent"]
    return (cap or _FALLBACK["ascent"]) * size / 1000


def descent(font: str, size: float) -> float:
    metrics = _metrics(font)
    return abs(metrics.font_descriptor.descent if metrics else 207) * size / 1000


def font_dict(font: str) -> DictionaryObject:
    return DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject(f"/{font}"),
        NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
    })


def show_text(font_name: str, size: float, items: list[tuple[float, float, str]]) -> str:
    """One text object drawing each (x, y, text) with its baseline starting at (x, y)."""
    parts = [f"BT /{font_name} {num(size)} Tf"]
    for x, y, text in items:
        parts.append(f"1 0 0 1 {num(x)} {num(y)} Tm <{encode(text).hex()}> Tj")
    parts.append("ET")
    return "\n".join(parts)


def parse_color(value: str) -> tuple[float, float, float]:
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in text):
        raise DocToolsError(f"Colour must look like #c8102e, not '{value}'")
    return tuple(int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def fill_color(rgb: tuple[float, float, float]) -> str:
    return " ".join(num(v) for v in rgb) + " rg"


# ---------- Graphics state and images ----------

def ext_gstate(opacity: float) -> DictionaryObject:
    return DictionaryObject({
        NameObject("/Type"): NameObject("/ExtGState"),
        NameObject("/ca"): FloatObject(round(opacity, 4)),
        NameObject("/CA"): FloatObject(round(opacity, 4)),
    })


def image_xobject(writer: PdfWriter, path: Path) -> tuple[IndirectObject, int, int]:
    """Embed an image file once; returns (reference, pixel width, pixel height)."""
    from PIL import Image, UnidentifiedImageError

    try:
        image = Image.open(path)
        image.load()
    except (OSError, UnidentifiedImageError):
        raise DocToolsError(f"{path.name} is not a readable image") from None
    alpha = None
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        image = image.convert("RGBA")
        alpha = image.getchannel("A")
        if alpha.getextrema() == (255, 255):
            alpha = None
    gray = image.mode in ("L", "LA", "1", "I", "I;16")
    image = image.convert("L" if gray else "RGB")

    def stream(img, colorspace: str) -> StreamObject:
        obj = StreamObject()
        obj._data = zlib.compress(img.tobytes())
        obj.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(img.width),
            NameObject("/Height"): NumberObject(img.height),
            NameObject("/ColorSpace"): NameObject(colorspace),
            NameObject("/BitsPerComponent"): NumberObject(8),
            NameObject("/Filter"): NameObject("/FlateDecode"),
        })
        return obj

    main = stream(image, "/DeviceGray" if gray else "/DeviceRGB")
    if alpha is not None:
        main[NameObject("/SMask")] = writer._add_object(stream(alpha, "/DeviceGray"))
    return writer._add_object(main), image.width, image.height


# ---------- Page editing ----------

def add_resource(page, category: str, base: str, obj) -> str:
    """Add `obj` under /Resources/<category> with a name not already used; returns the name (no slash).

    The page gets its own copy of its resource dictionaries, so pages that shared them are unaffected.
    """
    resources = page.get("/Resources")
    resources = resources.get_object() if resources is not None else DictionaryObject()
    own = DictionaryObject({k: v for k, v in resources.items()})
    existing = own.get(category)
    existing = existing.get_object() if existing is not None else DictionaryObject()
    sub = DictionaryObject({k: v for k, v in existing.items()})
    name, n = base, 1
    while f"/{name}" in sub:
        n += 1
        name = f"{base}{n}"
    sub[NameObject(f"/{name}")] = obj
    own[NameObject(category)] = sub
    page[NameObject("/Resources")] = own
    return name


def _stream(writer: PdfWriter, data: str) -> IndirectObject:
    stream = DecodedStreamObject()
    stream.set_data(data.encode("latin-1"))
    return writer._add_object(stream)


def _contents(writer: PdfWriter, page) -> list:
    raw = page.get("/Contents")
    if raw is None:
        return []
    raw = page.raw_get("/Contents")
    resolved = raw.get_object()
    items = list(resolved) if isinstance(resolved, ArrayObject) else [raw]
    return [item if isinstance(item, IndirectObject) else writer._add_object(item) for item in items]


def add_content(writer: PdfWriter, page, content: str, behind: bool = False) -> None:
    """Draw `content` (already wrapped as needed) on top of the page, or underneath it with behind=True."""
    original = _contents(writer, page)
    overlay = _stream(writer, f"q\n{content}\nQ\n")
    if behind:
        streams = [overlay, *original]
    else:
        # Isolate the original drawing so a graphics state it leaves behind can't move the overlay.
        streams = [_stream(writer, "q\n"), *original, _stream(writer, "\nQ\n"), overlay]
    page[NameObject("/Contents")] = ArrayObject(streams)


def wrap_content(writer: PdfWriter, page, before: str, after: str = "") -> None:
    """Surround the page's existing content with `before` ... `after` inside q/Q."""
    original = _contents(writer, page)
    page[NameObject("/Contents")] = ArrayObject(
        [_stream(writer, f"q\n{before}\n"), *original, _stream(writer, f"\n{after}\nQ\n")]
    )

