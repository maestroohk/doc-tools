"""Page editing: watermarks, page numbers, page size and crop.

All drawing is vector text in the standard PDF fonts (see doctools.pdf.draw): only Latin-1 /
Windows-1252 characters are supported, and anything else is refused with a clear message.
Positions are always relative to the page as it is displayed (its crop box after /Rotate).
"""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader
from pypdf.generic import ArrayObject, FloatObject, NameObject, RectangleObject

from doctools.errors import DocToolsError
from doctools.pdf import draw
from doctools.pdf import operations as ops

MM = 72 / 25.4
UNITS = {"pt": 1.0, "mm": MM, "in": 72.0}

WATERMARK_POSITIONS = ["center", "top", "bottom", "top-left", "top-right", "bottom-left", "bottom-right", "tile"]
NUMBER_POSITIONS = ["bottom-center", "bottom-right", "bottom-left", "top-center", "top-right", "top-left"]
PAPER = {
    "a3": (297 * MM, 420 * MM),
    "a4": (210 * MM, 297 * MM),
    "a5": (148 * MM, 210 * MM),
    "letter": (612.0, 792.0),
    "legal": (612.0, 1008.0),
}
FITS = ["contain", "cover", "stretch"]
ORIENTATIONS = ["auto", "portrait", "landscape"]

# Marked-content tag Acrobat uses for watermarks; `doctools pdf unwatermark` removes these blocks.
WATERMARK_BDC = "/Artifact <</Type /Pagination /Subtype /Watermark>> BDC"

_BOLD = "Helvetica-Bold"
_REGULAR = "Helvetica"


def _selected(reader: PdfReader, pages: Iterable[int] | None) -> set[int]:
    return set(pages) if pages is not None else set(range(1, len(reader.pages) + 1))


# ---------- Watermark ----------

def _anchor(position: str, width: float, height: float, box_w: float, box_h: float) -> tuple[float, float]:
    """Centre point for a box of box_w x box_h placed at `position` on a width x height page."""
    margin = 0.05 * min(width, height)
    vertical, _, horizontal = position.partition("-")
    if position in ("top", "bottom"):
        vertical, horizontal = position, "center"
    elif position == "center":
        vertical = horizontal = "center"
    x = {"left": margin + box_w / 2, "right": width - margin - box_w / 2}.get(horizontal, width / 2)
    y = {"bottom": margin + box_h / 2, "top": height - margin - box_h / 2}.get(vertical, height / 2)
    return x, y


def _rotated_size(w: float, h: float, angle: float) -> tuple[float, float]:
    r = math.radians(angle)
    c, s = abs(math.cos(r)), abs(math.sin(r))
    return w * c + h * s, w * s + h * c


def watermark(
    reader: PdfReader,
    output: Path,
    *,
    text: str | None = None,
    image: Path | None = None,
    opacity: float = 0.25,
    angle: float = 45,
    size: float | None = 60,
    color: str = "#c8102e",
    position: str = "center",
    behind: bool = False,
    pages: Iterable[int] | None = None,
) -> int:
    """Stamp text (Helvetica-Bold, `size` in points, None = fit the page) or an image (`size` in % of
    page width, None = 50%) on the selected pages. Returns the number of pages stamped."""
    if (text is None) == (image is None):
        raise DocToolsError("Give either a watermark text or an image")
    if text is not None and not text.strip():
        raise DocToolsError("Watermark text is empty")
    if not 0 < opacity <= 1:
        raise DocToolsError("Opacity must be between 0 and 1 (e.g. 0.25)")
    if position not in WATERMARK_POSITIONS:
        raise DocToolsError(f"Position must be one of: {', '.join(WATERMARK_POSITIONS)}")
    if size is not None and size <= 0:
        raise DocToolsError("Size must be positive")
    rgb = draw.parse_color(color)
    if text is not None:
        text = " ".join(text.split())
        draw.encode(text)

    writer = ops._new_writer(reader)
    font_ref = writer._add_object(draw.font_dict(_BOLD)) if text is not None else None
    gs_ref = writer._add_object(draw.ext_gstate(opacity))
    image_ref, pixel_w, pixel_h = draw.image_xobject(writer, image) if image is not None else (None, 1, 1)
    selected = _selected(reader, pages)

    for number, source in enumerate(reader.pages, start=1):
        page = writer.add_page(source)
        if number not in selected:
            continue
        width, height, to_user = draw.visual_box(page)
        gs = draw.add_resource(page, "/ExtGState", "DTWmGS", gs_ref)
        if text is not None:
            font = draw.add_resource(page, "/Font", "DTWmF", font_ref)
            body = _text_mark(text, font, size, angle, position, width, height)
            content = f"{draw.cm(to_user)}\n/{gs} gs\n{draw.fill_color(rgb)}\n{body}"
        else:
            name = draw.add_resource(page, "/XObject", "DTWmIm", image_ref)
            body = _image_mark(name, pixel_w / pixel_h, size, angle, position, width, height)
            content = f"{draw.cm(to_user)}\n/{gs} gs\n{body}"
        draw.add_content(writer, page, f"{WATERMARK_BDC}\nq\n{content}\nQ\nEMC", behind=behind)
    ops._write(writer, output)
    return len(selected)


def _text_mark(text: str, font: str, size: float | None, angle: float, position: str, width: float, height: float) -> str:
    unit_w = draw.text_width(text, _BOLD, 1)
    unit_h = draw.ascent(_BOLD, 1)
    if size is None:
        if position == "tile":
            size = 0.3 * width / unit_w
        else:
            box_w, box_h = _rotated_size(unit_w, unit_h, angle)
            size = 0.9 * min(width / box_w, height / box_h)
    text_w, text_h = unit_w * size, unit_h * size
    if position == "tile":
        step_x, step_y = text_w + 2 * size, 3 * size
        reach = math.hypot(width, height) / 2 + max(step_x, step_y)
        cols, rows = int(reach / step_x) + 1, int(reach / step_y) + 1
        items = []
        for row in range(-rows, rows + 1):
            shift = step_x / 2 if row % 2 else 0
            for col in range(-cols, cols + 1):
                items.append((col * step_x + shift - text_w / 2, row * step_y - text_h / 2, text))
        place = draw.multiply(draw.rotate(angle), draw.translate(width / 2, height / 2))
    else:
        box_w, box_h = _rotated_size(text_w, text_h, angle)
        cx, cy = _anchor(position, width, height, box_w, box_h)
        items = [(-text_w / 2, -text_h / 2, text)]
        place = draw.multiply(draw.rotate(angle), draw.translate(cx, cy))
    return f"{draw.cm(place)}\n{draw.show_text(font, size, items)}"


def _image_mark(name: str, aspect: float, size: float | None, angle: float, position: str, width: float, height: float) -> str:
    image_w = width * (size if size is not None else 50) / 100
    image_h = image_w / aspect
    draw_one = draw.multiply(draw.translate(-0.5, -0.5), draw.scale(image_w, image_h))
    if position == "tile":
        step_x, step_y = image_w * 1.5, image_h * 1.5
        reach = math.hypot(width, height) / 2 + max(step_x, step_y)
        cols, rows = int(reach / step_x) + 1, int(reach / step_y) + 1
        place = draw.multiply(draw.rotate(angle), draw.translate(width / 2, height / 2))
        parts = [draw.cm(place)]
        for row in range(-rows, rows + 1):
            shift = step_x / 2 if row % 2 else 0
            for col in range(-cols, cols + 1):
                cell = draw.multiply(draw_one, draw.translate(col * step_x + shift, row * step_y))
                parts.append(f"q {draw.cm(cell)} /{name} Do Q")
        return "\n".join(parts)
    box_w, box_h = _rotated_size(image_w, image_h, angle)
    cx, cy = _anchor(position, width, height, box_w, box_h)
    place = draw.multiply(draw.multiply(draw_one, draw.rotate(angle)), draw.translate(cx, cy))
    return f"{draw.cm(place)} /{name} Do"


# ---------- Page numbers ----------

def number_label(index: int, total_pages: int, fmt: str, start: int, bates: str | None, digits: int) -> str:
    """Label for the page at 0-based `index`: '{n}' / '{total}' filled in, or a Bates number."""
    n = start + index
    if bates is not None:
        return f"{bates}{n:0{digits}d}"
    last = start + total_pages - 1
    return fmt.replace("{n}", str(n)).replace("{total}", str(last))


def number_pages(
    reader: PdfReader,
    output: Path,
    *,
    fmt: str = "Page {n} of {total}",
    position: str = "bottom-center",
    start: int = 1,
    skip_first: bool = False,
    pages: Iterable[int] | None = None,
    size: float = 10,
    margin: float = 36,
    bates: str | None = None,
    digits: int = 6,
    color: str = "#000000",
) -> int:
    """Print a page number on the selected pages. Every page is counted (page 1 is number `start`),
    including pages that are skipped or not selected; '{total}' is the number of the last page."""
    if position not in NUMBER_POSITIONS:
        raise DocToolsError(f"Position must be one of: {', '.join(NUMBER_POSITIONS)}")
    if bates is None and "{n}" not in fmt:
        raise DocToolsError("The format needs a {n} placeholder, e.g. 'Page {n} of {total}'")
    if not 4 <= size <= 72:
        raise DocToolsError("Font size must be between 4 and 72 points")
    if margin < 0:
        raise DocToolsError("Margin can't be negative")
    if start < 0:
        raise DocToolsError("Start number can't be negative")
    if not 1 <= digits <= 12:
        raise DocToolsError("Bates digits must be between 1 and 12")
    rgb = draw.parse_color(color)
    total = len(reader.pages)
    selected = _selected(reader, pages)
    if skip_first:
        selected.discard(1)
    labels = {n: number_label(n - 1, total, fmt, start, bates, digits) for n in selected}
    for label in labels.values():
        draw.encode(label)

    writer = ops._new_writer(reader)
    font_ref = writer._add_object(draw.font_dict(_REGULAR))
    vertical, horizontal = position.split("-")
    for number, source in enumerate(reader.pages, start=1):
        page = writer.add_page(source)
        if number not in labels:
            continue
        label = labels[number]
        width, height, to_user = draw.visual_box(page)
        text_w = draw.text_width(label, _REGULAR, size)
        cap, low = draw.ascent(_REGULAR, size), draw.descent(_REGULAR, size)
        # Keep the text inside the visible page even on tiny pages or with a large margin.
        mx = min(margin, max(0.0, (width - text_w) / 2))
        my = min(margin, max(0.0, (height - cap - low) / 2))
        if text_w > width or cap + low > height:
            raise DocToolsError(f"'{label}' doesn't fit on page {number}; use a smaller font size")
        x = {"left": mx, "right": width - mx - text_w}.get(horizontal, (width - text_w) / 2)
        y = height - my - cap if vertical == "top" else my + low
        font = draw.add_resource(page, "/Font", "DTNumF", font_ref)
        content = f"{draw.cm(to_user)}\n{draw.fill_color(rgb)}\n{draw.show_text(font, size, [(x, y, label)])}"
        draw.add_content(writer, page, content)
    ops._write(writer, output)
    return len(labels)


# ---------- Resize ----------

def parse_size(value: str) -> tuple[float, float]:
    """'a4', 'letter', … or 'WxH' with a unit: '210x297mm', '8.5x11in', '600x800pt'."""
    key = value.strip().lower()
    if key in PAPER:
        return PAPER[key]
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(mm|in|pt)", key)
    if not match:
        raise DocToolsError(f"Size must be one of {', '.join(PAPER)} or like 210x297mm, 8.5x11in, 600x800pt; not '{value}'")
    w, h = float(match[1]) * UNITS[match[3]], float(match[2]) * UNITS[match[3]]
    if not (36 <= w <= 14400 and 36 <= h <= 14400):
        raise DocToolsError("Page size must be between 0.5 in and 200 in on each side")
    return w, h


def resize(
    reader: PdfReader,
    output: Path,
    *,
    size: str,
    fit: str = "contain",
    orientation: str = "auto",
    pages: Iterable[int] | None = None,
) -> int:
    """Scale and centre each selected page onto a new page size. Returns the number of pages resized."""
    if fit not in FITS:
        raise DocToolsError(f"Fit must be one of: {', '.join(FITS)}")
    if orientation not in ORIENTATIONS:
        raise DocToolsError(f"Orientation must be one of: {', '.join(ORIENTATIONS)}")
    base_w, base_h = parse_size(size)
    selected = _selected(reader, pages)
    writer = ops._new_writer(reader)
    for number, source in enumerate(reader.pages, start=1):
        page = writer.add_page(source)
        if number not in selected:
            continue
        width, height, to_user = draw.visual_box(page)
        short, long_ = sorted((base_w, base_h))
        if orientation == "portrait" or (orientation == "auto" and height > width):
            target_w, target_h = short, long_
        elif orientation == "landscape" or (orientation == "auto" and width > height):
            target_w, target_h = long_, short
        else:
            target_w, target_h = base_w, base_h
        if fit == "stretch":
            sx, sy = target_w / width, target_h / height
        else:
            sx = sy = (min if fit == "contain" else max)(target_w / width, target_h / height)
        place = draw.multiply(draw.scale(sx, sy), draw.translate((target_w - width * sx) / 2, (target_h - height * sy) / 2))
        # User space -> upright visible page -> scaled onto the new sheet; clip to the old visible area.
        to_visual = draw.invert(to_user)
        draw.wrap_content(writer, page, f"{draw.cm(place)}\n0 0 {draw.num(width)} {draw.num(height)} re W n\n{draw.cm(to_visual)}")
        _move_annotations(page, draw.multiply(to_visual, place))
        box = RectangleObject([0, 0, FloatObject(round(target_w, 4)), FloatObject(round(target_h, 4))])
        for key in ("/MediaBox", "/CropBox"):
            page[NameObject(key)] = box
        for key in ("/TrimBox", "/BleedBox", "/ArtBox", "/Rotate"):
            if key in page:
                del page[key]
    ops._write(writer, output)
    return len(selected)


def _move_annotations(page, m: draw.Matrix) -> None:
    annots = page.get("/Annots")
    if annots is None:
        return
    for ref in annots.get_object():
        annot = ref.get_object()
        rect = annot.get("/Rect")
        if rect is None:
            continue
        x0, y0, x1, y1 = (float(v) for v in rect)
        annot[NameObject("/Rect")] = ArrayObject([FloatObject(round(v, 4)) for v in draw.map_rect(m, x0, y0, x1, y1)])


# ---------- Crop ----------

@dataclass
class CropResult:
    cropped: list[int] = field(default_factory=list)
    blank: list[int] = field(default_factory=list)


def parse_margins(value: str) -> tuple[float, float, float, float]:
    """'10' (all sides), 'v,h', or 'top,right,bottom,left'."""
    try:
        parts = [float(p) for p in value.replace(" ", "").split(",") if p != ""]
    except ValueError:
        raise DocToolsError(f"Margins must be numbers like 10,10,10,10; not '{value}'") from None
    if len(parts) == 1:
        parts *= 4
    elif len(parts) == 2:
        parts = [parts[0], parts[1], parts[0], parts[1]]
    if len(parts) != 4:
        raise DocToolsError("Margins are top,right,bottom,left (or one number for all sides)")
    if any(p < 0 for p in parts):
        raise DocToolsError("Margins can't be negative")
    return tuple(parts)  # type: ignore[return-value]


def _set_crop(page, left: float, bottom: float, right: float, top: float) -> None:
    box = draw.visual_to_user_rect(page, left, bottom, right, top)
    page[NameObject("/CropBox")] = box
    page[NameObject("/TrimBox")] = box
    for key in ("/BleedBox", "/ArtBox"):
        if key in page:
            del page[key]


def crop(
    reader: PdfReader,
    output: Path,
    *,
    margins: tuple[float, float, float, float] | None = None,
    auto: bool = False,
    padding: float = 5,
    unit: str = "mm",
    pages: Iterable[int] | None = None,
    source: Path | None = None,
    password: str | None = None,
) -> CropResult:
    """Trim margins (top, right, bottom, left, in `unit`) from the visible page, or with auto=True
    crop to the content found by rendering the page, plus `padding`. Sets /CropBox and /TrimBox;
    the media box is kept, so the crop can be undone. Blank pages are left as they are."""
    if unit not in UNITS:
        raise DocToolsError(f"Unit must be one of: {', '.join(UNITS)}")
    if auto == (margins is not None):
        raise DocToolsError("Choose either margins or auto crop")
    if padding < 0:
        raise DocToolsError("Padding can't be negative")
    factor = UNITS[unit]
    selected = _selected(reader, pages)
    if auto and source is None:
        raise DocToolsError("Auto crop needs the source file")
    boxes = _content_boxes(source, selected, password) if auto else {}

    result = CropResult()
    writer = ops._new_writer(reader)
    for number, original in enumerate(reader.pages, start=1):
        page = writer.add_page(original)
        if number not in selected:
            continue
        width, height, _ = draw.visual_box(page)
        if auto:
            found = boxes.get(number)
            if found is None:
                result.blank.append(number)
                continue
            pad = padding * factor
            left, bottom, right, top = found[0] * width, found[1] * height, found[2] * width, found[3] * height
            left, bottom = max(0.0, left - pad), max(0.0, bottom - pad)
            right, top = min(width, right + pad), min(height, top + pad)
        else:
            t, r, b, l = (v * factor for v in margins)  # type: ignore[union-attr]
            left, bottom, right, top = l, b, width - r, height - t
            if right - left < 1 or top - bottom < 1:
                raise DocToolsError(
                    f"Those margins remove all of page {number} "
                    f"({width / factor:.1f} x {height / factor:.1f} {unit})"
                )
        _set_crop(page, left, bottom, right, top)
        result.cropped.append(number)
    ops._write(writer, output)
    return result


# Pixels darker than this (0-255) count as content; paler ones are paper texture or scan noise.
_INK = 230
_AUTO_DPI = 72


def _content_boxes(path: Path, pages: set[int], password: str | None) -> dict[int, tuple[float, float, float, float]]:
    """Bounding box of the non-white content on each page as fractions of the visible page
    (left, bottom, right, top; origin bottom-left). Blank pages are missing."""
    import numpy as np
    import pypdfium2 as pdfium

    scale = _AUTO_DPI / 72
    boxes = {}
    document = pdfium.PdfDocument(str(path), password=password or None)
    try:
        for number in sorted(pages):
            page = document[number - 1]
            try:
                gray = np.asarray(page.render(scale=scale, grayscale=True, may_draw_forms=True).to_pil().convert("L"))
            finally:
                page.close()
            ink = gray < _INK
            # A row or column needs at least two dark pixels: single specks don't count.
            rows = np.flatnonzero(ink.sum(axis=1) >= 2)
            cols = np.flatnonzero(ink.sum(axis=0) >= 2)
            if not len(rows) or not len(cols):
                continue
            px_h, px_w = gray.shape
            boxes[number] = (cols[0] / px_w, 1 - (rows[-1] + 1) / px_h, (cols[-1] + 1) / px_w, 1 - rows[0] / px_h)
    finally:
        document.close()
    return boxes
