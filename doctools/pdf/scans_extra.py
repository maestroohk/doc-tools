"""Scan helpers: build a PDF from images, find blank pages, and shrink image-heavy PDFs."""

import io
import struct
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    IndirectObject,
    NameObject,
    NumberObject,
    StreamObject,
)

from doctools.errors import DocToolsError

Progress = Callable[[int, int], None] | None

# --------------------------------------------------------------------------------------------
# Images to PDF
# --------------------------------------------------------------------------------------------

PAGE_SIZES = {"a4": (595.276, 841.890), "letter": (612.0, 792.0)}
PAGE_CHOICES = ["fit", *PAGE_SIZES]
DEFAULT_DPI = 300
# Acrobat refuses pages larger than 200 inches.
_MAX_PAGE = 200 * 72


@dataclass
class _Picture:
    """One image ready to place: its XObject and the size it is shown at (in pixels, upright)."""

    xobject: StreamObject
    width: int
    height: int
    orientation: int
    dpi: float | None


def _exif_orientation(image) -> int:
    try:
        value = int(image.getexif().get(0x0112, 1))
    except Exception:  # noqa: BLE001 - broken EXIF is common; treat as upright
        return 1
    return value if 1 <= value <= 8 else 1


def _recorded_dpi(image) -> float | None:
    dpi = image.info.get("dpi")
    try:
        value = float(dpi[0]) if dpi else 0.0
    except (TypeError, ValueError, IndexError):
        return None
    return value if 10 <= value <= 5000 else None


def _stream(data: bytes, entries: dict) -> StreamObject:
    stream = StreamObject()
    stream._data = data  # already encoded: written as-is
    stream.update({NameObject(k): v for k, v in entries.items()})
    return stream


def _image_dict(width: int, height: int, colorspace: str, bits: int) -> dict:
    return {
        "/Type": NameObject("/XObject"),
        "/Subtype": NameObject("/Image"),
        "/Width": NumberObject(width),
        "/Height": NumberObject(height),
        "/ColorSpace": NameObject(colorspace),
        "/BitsPerComponent": NumberObject(bits),
    }


def _jpeg_xobject(data: bytes, image) -> StreamObject | None:
    """The JPEG file itself as a DCTDecode image (no re-encoding), when PDF can show it as-is."""
    spaces = {"L": "/DeviceGray", "RGB": "/DeviceRGB", "CMYK": "/DeviceCMYK"}
    if image.mode not in spaces:
        return None
    entries = _image_dict(image.width, image.height, spaces[image.mode], 8)
    entries["/Filter"] = NameObject("/DCTDecode")
    if image.mode == "CMYK" and "adobe" in image.info:
        # Photoshop-style CMYK JPEGs store inverted values.
        entries["/Decode"] = ArrayObject([FloatObject(v) for v in (1, 0, 1, 0, 1, 0, 1, 0)])
    return _stream(data, entries)


def _flatten(image):
    """Upright image in a mode PDF can hold losslessly; transparency is flattened onto white."""
    from PIL import Image

    if image.mode == "P":
        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
    if image.mode in ("LA", "La", "PA"):
        image = image.convert("RGBA")
    if image.mode in ("RGBA", "RGBa"):
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, mask=image.convert("RGBA").getchannel("A"))
        image = background
    if image.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        image = image.convert("I").point(lambda v: v / 256).convert("L") if image.mode.startswith("I;16") else image.convert("L")
    if image.mode not in ("1", "L", "RGB", "CMYK"):
        image = image.convert("RGB")
    return image


def _png_idat(image) -> bytes:
    """Compress with PNG predictors (much smaller than plain Flate) and return the zlib stream."""
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=6)
    data = buffer.getvalue()
    chunks, pos = [], 8
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        if kind == b"IDAT":
            chunks.append(data[pos + 8:pos + 8 + length])
        pos += 12 + length
    return b"".join(chunks)


def _lossless_xobject(image) -> StreamObject:
    image = _flatten(image)
    spaces = {"1": ("/DeviceGray", 1, 1), "L": ("/DeviceGray", 8, 1), "RGB": ("/DeviceRGB", 8, 3), "CMYK": ("/DeviceCMYK", 8, 4)}
    space, bits, colors = spaces[image.mode]
    entries = _image_dict(image.width, image.height, space, bits)
    entries["/Filter"] = NameObject("/FlateDecode")
    if image.mode == "CMYK":
        return _stream(zlib.compress(image.tobytes(), 6), entries)
    entries["/DecodeParms"] = DictionaryObject({
        NameObject("/Predictor"): NumberObject(15),
        NameObject("/Colors"): NumberObject(colors),
        NameObject("/BitsPerComponent"): NumberObject(bits),
        NameObject("/Columns"): NumberObject(image.width),
    })
    return _stream(_png_idat(image), entries)


def _load_pictures(path: Path) -> list[_Picture]:
    from PIL import Image, ImageSequence, UnidentifiedImageError

    try:
        image = Image.open(path)
        image.load()
    except (UnidentifiedImageError, OSError) as error:
        raise DocToolsError(f"Could not read {path.name} as an image: {error}") from None

    if image.format == "JPEG":
        data = path.read_bytes()
        xobject = _jpeg_xobject(data, image)
        if xobject is not None:
            # EXIF rotation is applied when placing the image, so the JPEG stays untouched.
            return [_Picture(xobject, image.width, image.height, _exif_orientation(image), _recorded_dpi(image))]

    frames = ImageSequence.Iterator(image) if image.format in ("TIFF", "MPO") and getattr(image, "n_frames", 1) > 1 else [image]
    pictures = []
    for frame in frames:
        from PIL import ImageOps

        upright = ImageOps.exif_transpose(frame.copy())
        pictures.append(_Picture(_lossless_xobject(upright), upright.width, upright.height, 1, _recorded_dpi(image)))
    return pictures


def _placement(orientation: int, x: float, y: float, w: float, h: float) -> list[float]:
    """The cm matrix that draws a stored image with EXIF `orientation` upright in the box (x, y, w, h)."""
    # Stored pixel position (sx, sy) in 0..1 (y down) -> displayed position (dx, dy) in 0..1 (y down).
    maps = {
        1: lambda sx, sy: (sx, sy),
        2: lambda sx, sy: (1 - sx, sy),
        3: lambda sx, sy: (1 - sx, 1 - sy),
        4: lambda sx, sy: (sx, 1 - sy),
        5: lambda sx, sy: (sy, sx),
        6: lambda sx, sy: (1 - sy, sx),
        7: lambda sx, sy: (1 - sy, 1 - sx),
        8: lambda sx, sy: (sy, 1 - sx),
    }
    shown = maps[orientation]

    def point(u: float, v: float) -> tuple[float, float]:
        # PDF image space: u to the right, v up, with the first row at v = 1.
        dx, dy = shown(u, 1 - v)
        return x + dx * w, y + (1 - dy) * h

    e, f = point(0, 0)
    a, b = (p - q for p, q in zip(point(1, 0), (e, f)))
    c, d = (p - q for p, q in zip(point(0, 1), (e, f)))
    return [a, b, c, d, e, f]


def images_to_pdf(
    paths: list[Path],
    output: Path,
    page_size: str = "fit",
    margin_mm: float | None = None,
    dpi: float | None = None,
    progress: Progress = None,
) -> int:
    """Put each image on its own page; returns the number of pages written."""
    if page_size not in PAGE_CHOICES:
        raise DocToolsError(f"Page size must be one of: {', '.join(PAGE_CHOICES)}")
    if dpi is not None and not 10 <= dpi <= 5000:
        raise DocToolsError("DPI must be between 10 and 5000")
    margin_mm = (0.0 if page_size == "fit" else 10.0) if margin_mm is None else margin_mm
    if not 0 <= margin_mm <= 100:
        raise DocToolsError("Margin must be between 0 and 100 mm")
    margin = margin_mm * 72 / 25.4

    writer = PdfWriter()
    for index, path in enumerate(paths, start=1):
        if progress:
            progress(index, len(paths))
        for picture in _load_pictures(path):
            upright = (picture.height, picture.width) if picture.orientation >= 5 else (picture.width, picture.height)
            if page_size == "fit":
                resolution = dpi or picture.dpi or DEFAULT_DPI
                w, h = (v * 72 / resolution for v in upright)
                shrink = min(1.0, (_MAX_PAGE - 2 * margin) / max(w, h))
                w, h = w * shrink, h * shrink
                page_w, page_h = w + 2 * margin, h + 2 * margin
                x, y = margin, margin
            else:
                page_w, page_h = PAGE_SIZES[page_size]
                if upright[0] > upright[1]:
                    page_w, page_h = page_h, page_w
                room_w, room_h = page_w - 2 * margin, page_h - 2 * margin
                if room_w <= 1 or room_h <= 1:
                    raise DocToolsError("Margin is too large for the page")
                scale = min(room_w / upright[0], room_h / upright[1])
                w, h = upright[0] * scale, upright[1] * scale
                x, y = (page_w - w) / 2, (page_h - h) / 2

            page = writer.add_blank_page(width=page_w, height=page_h)
            ref = writer._add_object(picture.xobject)
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): ref}),
                NameObject("/ProcSet"): ArrayObject([NameObject("/PDF"), NameObject("/ImageC"), NameObject("/ImageB")]),
            })
            matrix = " ".join(f"{v:.4f}".rstrip("0").rstrip(".") or "0" for v in _placement(picture.orientation, x, y, w, h))
            content = DecodedStreamObject()
            content.set_data(f"q {matrix} cm /Im0 Do Q".encode("ascii"))
            page[NameObject("/Contents")] = writer._add_object(content)
    if not writer.pages:
        raise DocToolsError("No images to convert")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as handle:
        writer.write(handle)
    return len(writer.pages)


# --------------------------------------------------------------------------------------------
# Blank pages
# --------------------------------------------------------------------------------------------

# A single line of body text is ~0.3% ink at this resolution; dust and scanner noise ~0.02%.
DEFAULT_BLANK_THRESHOLD = 0.1
_BLANK_DPI = 50
_INK_LEVEL = 200  # grey values below this count as ink
_BORDER = 0.04  # ignore this fraction of each edge (scanner shadows, punch holes)


@dataclass
class PageInk:
    page: int
    ink: float  # percent of the page area (inside the border) that is ink
    blank: bool
    empty: bool = False  # nothing on the page at all


def page_ink(path: Path, password: str | None = None, progress: Progress = None) -> list[tuple[int, float, bool]]:
    """(page, ink %, empty) for every page, rendered small in greyscale."""
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(str(path), password=password or None)
    except pdfium.PdfiumError as error:
        raise DocToolsError(f"Could not open {path.name}: {error}") from None
    results = []
    try:
        total = len(document)
        for number in range(1, total + 1):
            if progress:
                progress(number, total)
            page = document[number - 1]
            try:
                if next(iter(page.get_objects()), None) is None and not _has_annotations(page):
                    results.append((number, 0.0, True))
                    continue
                image = page.render(scale=_BLANK_DPI / 72, grayscale=True).to_pil().convert("L")
            finally:
                page.close()
            width, height = image.size
            dx, dy = int(width * _BORDER), int(height * _BORDER)
            if width - 2 * dx > 4 and height - 2 * dy > 4:
                image = image.crop((dx, dy, width - dx, height - dy))
            histogram = image.histogram()
            dark = sum(histogram[:_INK_LEVEL])
            results.append((number, 100.0 * dark / (image.width * image.height), False))
    finally:
        document.close()
    return results


def _has_annotations(page) -> bool:
    try:
        import pypdfium2.raw as raw

        return raw.FPDFPage_GetAnnotCount(page) > 0
    except Exception:  # noqa: BLE001 - be safe: render the page
        return True


def find_blank(path: Path, threshold: float = DEFAULT_BLANK_THRESHOLD, password: str | None = None,
               progress: Progress = None) -> list[PageInk]:
    if not 0 <= threshold <= 100:
        raise DocToolsError("Threshold must be a percentage between 0 and 100")
    return [PageInk(n, round(ink, 3), empty or ink <= threshold, empty) for n, ink, empty in page_ink(path, password, progress)]


# --------------------------------------------------------------------------------------------
# Compress
# --------------------------------------------------------------------------------------------

PRESETS = {"email": (100, 60), "screen": (150, 70), "print": (300, 85)}


@dataclass
class CompressResult:
    before: int
    after: int
    images: int = 0  # images re-encoded
    downsampled: int = 0
    kept_original: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def saved_percent(self) -> float:
        return 100.0 * (self.before - self.after) / self.before if self.before else 0.0


def _multiply(m: list[float], n: list[float]) -> list[float]:
    """m then n (PDF row-vector convention)."""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return [a * a2 + b * c2, a * b2 + b * d2, c * a2 + d * c2, c * b2 + d * d2, e * a2 + f * c2 + e2, e * b2 + f * d2 + f2]


def _shown_sizes(writer: PdfWriter) -> dict[int, tuple[float, float]]:
    """Largest size (in points) each image XObject is drawn at, keyed by object number."""
    from pypdf.generic import ContentStream

    sizes: dict[int, tuple[float, float]] = {}

    def walk(contents, resources, ctm: list[float], seen: set[int]) -> None:
        if contents is None:
            return
        try:
            operations = ContentStream(contents, writer).operations
        except Exception:  # noqa: BLE001 - unreadable streams just aren't measured
            return
        xobjects = resources.get("/XObject", DictionaryObject()).get_object() if resources else DictionaryObject()
        stack: list[list[float]] = []
        for operands, operator in operations:
            if operator == b"q":
                stack.append(ctm)
            elif operator == b"Q":
                ctm = stack.pop() if stack else ctm
            elif operator == b"cm" and len(operands) == 6:
                ctm = _multiply([float(v) for v in operands], ctm)
            elif operator == b"Do" and operands:
                ref = xobjects.get(operands[0])
                if not isinstance(ref, IndirectObject):
                    continue
                obj = ref.get_object()
                subtype = obj.get("/Subtype")
                if subtype == "/Image":
                    a, b, c, d, _, _ = ctm
                    w, h = (a * a + b * b) ** 0.5, (c * c + d * d) ** 0.5
                    old = sizes.get(ref.idnum, (0.0, 0.0))
                    sizes[ref.idnum] = (max(old[0], w), max(old[1], h))
                elif subtype == "/Form" and ref.idnum not in seen:
                    matrix = [float(v) for v in obj.get("/Matrix", [1, 0, 0, 1, 0, 0])]
                    inner = obj.get("/Resources")
                    walk(obj, inner.get_object() if inner else resources, _multiply(matrix, ctm), seen | {ref.idnum})

    for page in writer.pages:
        resources = page.get("/Resources")
        walk(page.get_contents(), resources.get_object() if resources else None, [1, 0, 0, 1, 0, 0], set())
    return sizes


def _decode_image(obj):
    """The image as a PIL image (L or RGB) plus its colour space to keep, or None to leave it alone."""
    from PIL import Image

    if obj.get("/ImageMask") or obj.get("/BitsPerComponent", 8) != 8 or "/Decode" in obj:
        return None
    if isinstance(obj.get("/Mask"), ArrayObject):  # colour-key masks refer to exact pixel values
        return None
    filters = obj.get("/Filter")
    filters = [filters] if isinstance(filters, str) else list(filters or [])
    space = obj.get("/ColorSpace")
    space_obj = space.get_object() if space is not None else None
    components = None
    if space_obj == "/DeviceGray":
        components = 1
    elif space_obj == "/DeviceRGB":
        components = 3
    elif isinstance(space_obj, ArrayObject) and space_obj and space_obj[0] == "/ICCBased":
        components = int(space_obj[1].get_object().get("/N", 0))
    if components not in (1, 3):
        return None  # CMYK, indexed, spot colours: leave them alone

    last = filters[-1] if filters else None
    try:
        if last in ("/DCTDecode", "/JPXDecode"):
            if len(filters) > 1:
                return None
            image = Image.open(io.BytesIO(obj._data))
            image.load()
        elif last in (None, "/FlateDecode", "/LZWDecode", "/RunLengthDecode", "/ASCII85Decode", "/ASCIIHexDecode"):
            image = Image.frombytes("L" if components == 1 else "RGB", (int(obj["/Width"]), int(obj["/Height"])), obj.get_data())
        else:
            return None  # CCITT, JBIG2 and the like
    except Exception:  # noqa: BLE001 - anything odd is kept as it is
        return None
    if image.mode not in ("L", "RGB"):
        return None
    if (image.mode == "L") != (components == 1):
        return None
    return image, space


def compress(
    path: Path,
    output: Path,
    dpi: int = 150,
    quality: int = 70,
    grayscale: bool = False,
    password: str | None = None,
    progress: Progress = None,
) -> CompressResult:
    from PIL import Image

    if not 36 <= dpi <= 1200:
        raise DocToolsError("DPI must be between 36 and 1200")
    if not 1 <= quality <= 95:
        raise DocToolsError("Quality must be between 1 and 95")
    original = path.read_bytes()
    from doctools.pdf.operations import open_pdf

    reader = open_pdf(path, password)
    writer = PdfWriter(clone_from=reader)
    result = CompressResult(before=len(original), after=len(original))

    shown = _shown_sizes(writer)
    total = len(writer.pages)
    done: set[int] = set()
    for number, page in enumerate(writer.pages, start=1):
        if progress:
            progress(number, total)
        for ref in _page_images(page):
            if ref.idnum in done:
                continue
            done.add(ref.idnum)
            obj = ref.get_object()
            decoded = _decode_image(obj)
            if decoded is None:
                continue
            image, space = decoded
            new_space = space
            if grayscale and image.mode != "L":
                image = image.convert("L")
                new_space = NameObject("/DeviceGray")
            resized = False
            if ref.idnum in shown:
                w_pt, h_pt = shown[ref.idnum]
                if w_pt > 0 and h_pt > 0:
                    effective = min(image.width / (w_pt / 72), image.height / (h_pt / 72))
                    if effective > dpi * 1.1:
                        factor = dpi / effective
                        size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
                        image = image.resize(size, Image.Resampling.LANCZOS)
                        resized = True
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=quality, optimize=True)
            data = buffer.getvalue()
            # Keep the old stream unless the new one is clearly smaller (or we had to change it).
            if len(data) >= len(obj._data) * 0.9 and not (grayscale and new_space is not space):
                continue
            obj._data = data
            for key in ("/DecodeParms", "/Filter", "/Length"):
                obj.pop(key, None)
            obj[NameObject("/Filter")] = NameObject("/DCTDecode")
            obj[NameObject("/Width")] = NumberObject(image.width)
            obj[NameObject("/Height")] = NumberObject(image.height)
            obj[NameObject("/BitsPerComponent")] = NumberObject(8)
            obj[NameObject("/ColorSpace")] = new_space
            result.images += 1
            result.downsampled += resized
        try:
            page.compress_content_streams()
        except Exception:  # noqa: BLE001 - leave odd content streams uncompressed
            pass
    _remove_duplicates(writer)

    buffer = io.BytesIO()
    writer.write(buffer)
    data = buffer.getvalue()
    output.parent.mkdir(parents=True, exist_ok=True)
    if len(data) < len(original):
        output.write_bytes(data)
        result.after = len(data)
    else:
        output.write_bytes(original)
        result.kept_original = True
    return result


def _remove_duplicates(writer: PdfWriter) -> None:
    """Merge identical objects and drop unused ones (both on by default; keyword names vary by pypdf version)."""
    if hasattr(writer, "compress_identical_objects"):
        writer.compress_identical_objects()


def _page_images(page) -> Iterable[IndirectObject]:
    """Image XObjects reachable from the page's resources, including inside forms."""
    found: list[IndirectObject] = []
    seen: set[int] = set()

    def visit(resources) -> None:
        if not resources:
            return
        xobjects = resources.get_object().get("/XObject")
        if not xobjects:
            return
        for ref in xobjects.get_object().values():
            if not isinstance(ref, IndirectObject) or ref.idnum in seen:
                continue
            seen.add(ref.idnum)
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Image":
                found.append(ref)
            elif obj.get("/Subtype") == "/Form":
                visit(obj.get("/Resources"))

    visit(page.get("/Resources"))
    return found
