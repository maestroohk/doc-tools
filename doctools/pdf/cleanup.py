"""Clean up scanned pages (straighten, crop dark edges, remove specks) and split two-page book spreads."""

import io
import os
import zlib
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    RectangleObject,
)

from doctools.errors import DocToolsError

# A page counts as a scan when one image covers this much of it ...
_FULL_PAGE = 0.85
# ... and it has less real text than this (more means an OCR layer we would throw away).
_HAS_TEXT = 20
# Straighten only tilts in this range (degrees); smaller is noise, larger is a misdetection.
MIN_SKEW, MAX_SKEW = 0.2, 10.0
# A page is a book spread when it is this much wider than tall.
SPREAD_RATIO = 1.15


def _cv2():
    try:
        import cv2
    except ImportError:
        raise DocToolsError("This tool needs OpenCV; install it with: pip install -e .[scans]") from None
    return cv2


def _new_writer(reader: PdfReader) -> PdfWriter:
    writer = PdfWriter()
    if reader.metadata:
        writer.add_metadata({k: v for k, v in reader.metadata.items() if isinstance(v, str)})
    return writer


def _open_pdfium(path: Path, password: str | None):
    import pypdfium2 as pdfium

    try:
        return pdfium.PdfDocument(str(path), password=password or None)
    except pdfium.PdfiumError as error:
        raise DocToolsError(f"Could not open {path.name}: {error}") from None


# ---------------------------------------------------------------- image processing


def estimate_skew(gray) -> float | None:
    """Tilt of the text lines in degrees (positive = turned counter-clockwise), or None if there is no text.

    Projection profile: the rows of a straight page alternate sharply between text and gaps, so the
    angle whose row histogram has the most energy (sum of squared row counts) is the text angle.
    """
    import numpy as np

    cv2 = _cv2()
    scale = min(1.0, 1400 / max(gray.shape))
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    _, ink = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # Ignore anything touching the image edge (borders, bars) and very large blobs (photos).
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    h, w = ink.shape
    keep = np.zeros(count, dtype=bool)
    for i in range(1, count):
        x, y, bw, bh, area = stats[i]
        touches = x == 0 or y == 0 or x + bw >= w or y + bh >= h
        keep[i] = not touches and area >= 2 and bh < h * 0.1
    ys, xs = np.nonzero(keep[labels])
    if len(xs) < 200:
        return None
    xs = xs.astype(np.float64) - w / 2
    ys = ys.astype(np.float64) - h / 2
    diagonal = int(np.hypot(w, h)) + 2

    def energy(angle: float) -> float:
        theta = np.deg2rad(angle)
        # Row of each ink pixel after turning the page clockwise by `angle` (y grows downwards).
        rows = np.round(ys * np.cos(theta) + xs * np.sin(theta)).astype(np.int64) + diagonal
        counts = np.bincount(rows, minlength=2 * diagonal + 1).astype(np.float64)
        return float(np.dot(counts, counts))

    def best(angles) -> float:
        scores = [energy(a) for a in angles]
        return float(angles[int(np.argmax(scores))])

    coarse = best(np.arange(-MAX_SKEW - 0.5, MAX_SKEW + 0.51, 0.5))
    fine = best(np.arange(coarse - 0.5, coarse + 0.501, 0.05))
    return round(fine, 2)


def _rotate(image, angle: float):
    """Turn the image clockwise by `angle` degrees about its centre, same size, white fill."""
    cv2 = _cv2()
    h, w = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), -angle, 1.0)
    fill = (255, 255, 255) if image.ndim == 3 else 255
    return cv2.warpAffine(image, matrix, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=fill)


def find_borders(gray) -> tuple[int, int, int, int]:
    """Width in pixels of dark scanner edges on the (left, top, right, bottom) sides."""
    import numpy as np

    dark = gray < 110
    h, w = gray.shape

    def run(fractions, limit: int) -> int:
        # Rows/columns that are mostly dark, counted inward from the edge (a few light ones may interrupt).
        depth, last, misses = 0, 0, 0
        for i, fraction in enumerate(fractions[:limit]):
            if fraction > 0.5:
                last, misses = i + 1, 0
            else:
                misses += 1
                if misses > 3:
                    break
        depth = last
        # Take a few more pixels for the soft edge of the shadow.
        return depth + max(2, depth // 20) if depth else 0

    cols = dark.mean(axis=0)
    rows = dark.mean(axis=1)
    return (
        run(cols, int(w * 0.15)),
        run(rows, int(h * 0.15)),
        run(cols[::-1], int(w * 0.15)),
        run(rows[::-1], int(h * 0.15)),
    )


def _whiten_borders(image, gray, borders):
    left, top, right, bottom = borders
    h, w = gray.shape
    for target in (image, gray) if image is not gray else (image,):
        if left:
            target[:, :left] = 255
        if top:
            target[:top, :] = 255
        if right:
            target[:, w - right:] = 255
        if bottom:
            target[h - bottom:, :] = 255


def speck_mask(ink, dpi: float):
    """Pixels of small isolated ink blobs. `ink` is a 0/255 mask of dark pixels.

    A blob is a speck when it is small and nothing larger is nearby, so the dots of i and j,
    full stops and accents (which sit next to letters) survive.
    """
    import numpy as np

    cv2 = _cv2()
    max_area = max(4, int(30 * (dpi / 150) ** 2))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    small = np.zeros(count, dtype=bool)
    small[1:] = stats[1:, cv2.CC_STAT_AREA] <= max_area
    if not small.any():
        return np.zeros(ink.shape, dtype=bool)
    small_px = small[labels]
    big = (ink > 0) & ~small_px
    reach = max(3, int(dpi / 15)) | 1
    near_big = cv2.dilate(big.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach))) > 0
    # Keep a small blob if any of its pixels is near real ink.
    touching = np.unique(labels[small_px & near_big])
    isolated = small.copy()
    isolated[touching] = False
    return isolated[labels]


def _binarize(gray, dpi: float):
    cv2 = _cv2()
    block = max(15, int(dpi / 10)) | 1
    return cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block, 15)


@dataclass
class PageOptions:
    deskew: bool = True
    crop_borders: bool = True
    despeckle: bool = False
    bw: bool = False


@dataclass
class Cleaned:
    image: Image.Image          # mode "1", "L" or "RGB"
    skew: float | None = None   # angle corrected, if any
    detected: float | None = None
    borders: tuple[int, int, int, int] = (0, 0, 0, 0)
    specks: int = 0


def clean_image(image: Image.Image, dpi: float, options: PageOptions) -> Cleaned:
    """Apply the selected clean-up steps to one page image."""
    import numpy as np

    cv2 = _cv2()
    if image.mode not in ("L", "RGB"):
        image = image.convert("RGB")
    array = np.array(image)
    if array.ndim == 3:
        # Store colour only when the page really has colour.
        spread = array.max(axis=2).astype(np.int16) - array.min(axis=2)
        if np.percentile(spread, 99) < 30:
            array = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
    if options.bw and array.ndim == 3:
        array = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
    gray = array if array.ndim == 2 else cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
    result = Cleaned(image)

    if options.crop_borders:
        result.borders = find_borders(gray)
        if any(result.borders):
            _whiten_borders(array, gray, result.borders)

    if options.deskew:
        result.detected = estimate_skew(gray)
        if result.detected is not None and MIN_SKEW <= abs(result.detected) <= MAX_SKEW:
            result.skew = result.detected
            array = _rotate(array, result.skew)
            gray = array if array.ndim == 2 else cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)

    if options.bw:
        array = gray = _binarize(gray, dpi)

    if options.despeckle:
        ink = (gray == 0).astype(np.uint8) * 255 if options.bw else _invert_otsu(gray)
        mask = speck_mask(ink, dpi)
        result.specks = int(cv2.connectedComponents(mask.astype(np.uint8), connectivity=8)[0] - 1)
        if result.specks:
            if not options.bw:
                # Also take the faint JPEG halo around each speck.
                mask = cv2.dilate(mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
            array[mask] = 255

    if options.bw:
        result.image = Image.fromarray(array).convert("1", dither=Image.Dither.NONE)
    else:
        result.image = Image.fromarray(array)
    return result


def _invert_otsu(gray):
    cv2 = _cv2()
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # Otsu on a nearly blank page can call paper "ink"; only clearly dark pixels count.
    ink[gray > 160] = 0
    return ink


# ---------------------------------------------------------------- reading scans


@dataclass
class _Source:
    number: int
    image: Image.Image
    dpi: float
    size: tuple[float, float]    # visible page size in points (after /Rotate)


def _skip_reason(page, pdfium) -> str | None:
    """None if the page is a scan we can clean, otherwise why not."""
    width, height = page.get_size()
    covered = 0.0
    for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = obj.get_bounds()
        covered = max(covered, (right - left) * (top - bottom))
    if covered < _FULL_PAGE * width * height:
        return "not a scan"
    textpage = page.get_textpage()
    try:
        chars = len(textpage.get_text_range().strip())
    finally:
        textpage.close()
    return "has a text layer" if chars >= _HAS_TEXT else None


def _page_image(page, dpi: int) -> tuple[Image.Image, float, tuple[float, float]]:
    """The page as an upright image: the embedded scan at full resolution when possible, otherwise rendered."""
    from doctools.pdf.operations import _original_scan

    width, height = page.get_size()
    scan = _original_scan(page)
    if scan is not None:
        try:
            image = Image.open(io.BytesIO(scan[0]))
            image.load()
            if image.mode not in ("L", "RGB"):
                image = image.convert("RGB")
            return image, image.width * 72 / width, (width, height)
        except OSError:
            pass  # e.g. JPEG 2000 without a decoder: render instead
    image = page.render(scale=dpi / 72).to_pil()
    if (image.width > image.height) != (width > height) and abs(width - height) > 1:
        width, height = height, width
    return image.convert("RGB"), dpi, (width, height)


# ---------------------------------------------------------------- writing image pages


def _encode(image: Image.Image) -> DecodedStreamObject:
    """An image XObject: 1-bit Flate for black and white, JPEG otherwise."""
    stream = DecodedStreamObject()
    if image.mode == "1":
        stream.set_data(zlib.compress(image.tobytes(), 9))
        filter_name, colour, bits = "/FlateDecode", "/DeviceGray", 1
    else:
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=85, optimize=True)
        stream.set_data(buffer.getvalue())
        filter_name, colour, bits = "/DCTDecode", "/DeviceRGB" if image.mode == "RGB" else "/DeviceGray", 8
    stream.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(image.width),
        NameObject("/Height"): NumberObject(image.height),
        NameObject("/ColorSpace"): NameObject(colour),
        NameObject("/BitsPerComponent"): NumberObject(bits),
        NameObject("/Filter"): NameObject(filter_name),
    })
    return stream


def _add_image_page(writer: PdfWriter, xobject: DecodedStreamObject, size: tuple[float, float]) -> None:
    width, height = size
    page = writer.add_blank_page(width=width, height=height)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): writer._add_object(xobject)})
    })
    content = DecodedStreamObject()
    content.set_data(f"q {width:.4f} 0 0 {height:.4f} 0 0 cm /Im0 Do Q".encode())
    page[NameObject("/Contents")] = writer._add_object(content)


# ---------------------------------------------------------------- clean


@dataclass
class CleanResult:
    output: Path
    cleaned: list[int] = field(default_factory=list)
    skipped: dict[int, str] = field(default_factory=dict)
    skews: dict[int, float] = field(default_factory=dict)
    cropped: list[int] = field(default_factory=list)
    specks: int = 0

    def summary(self) -> str:
        parts = [f"cleaned {len(self.cleaned)} page{'' if len(self.cleaned) == 1 else 's'}"]
        if self.skews:
            angles = [abs(a) for a in self.skews.values()]
            parts.append(
                f"straightened {len(angles)} (average {sum(angles) / len(angles):.1f}°, max {max(angles):.1f}°)"
            )
        if self.cropped:
            parts.append(f"cropped edges on {len(self.cropped)}")
        if self.specks:
            parts.append(f"removed {self.specks} specks")
        if self.skipped:
            parts.append(f"skipped {len(self.skipped)} that are not scans")
        return "; ".join(parts)


def _workers(count: int) -> int:
    return max(1, min(count, (os.cpu_count() or 2) - 1, 6))


def clean_pdf(
    path: Path,
    output: Path,
    pages: Iterable[int] | None = None,
    options: PageOptions | None = None,
    dpi: int = 300,
    password: str | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> CleanResult:
    import pypdfium2 as pdfium

    _cv2()
    if not 72 <= dpi <= 600:
        raise DocToolsError("DPI must be between 72 and 600")
    options = options or PageOptions()
    reader = PdfReader(str(path))
    if reader.is_encrypted and reader.decrypt(password or "") == 0:
        raise DocToolsError(f"{path.name} is password protected; pass --password")
    total = len(reader.pages)
    wanted = sorted(set(pages)) if pages is not None else list(range(1, total + 1))
    result = CleanResult(output)
    encoded: dict[int, tuple[DecodedStreamObject, tuple[float, float]]] = {}

    def work(source: _Source):
        cleaned = clean_image(source.image, source.dpi, options)
        return source, cleaned, _encode(cleaned.image)

    document = _open_pdfium(path, password)
    workers = _workers(len(wanted))
    pending: deque[Future] = deque()
    done = 0

    def collect(future: Future) -> None:
        nonlocal done
        source, cleaned, xobject = future.result()
        encoded[source.number] = (xobject, source.size)
        result.cleaned.append(source.number)
        if cleaned.skew is not None:
            result.skews[source.number] = cleaned.skew
        if any(cleaned.borders):
            result.cropped.append(source.number)
        result.specks += cleaned.specks
        done += 1
        if progress:
            progress(done, len(wanted))

    try:
        # pdfium is not thread-safe, so pages are read here and only the image work runs in the pool.
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for number in wanted:
                page = document[number - 1]
                try:
                    reason = _skip_reason(page, pdfium)
                    if reason is None:
                        image, image_dpi, size = _page_image(page, dpi)
                finally:
                    page.close()
                if reason:
                    result.skipped[number] = reason
                    done += 1
                    if progress:
                        progress(done, len(wanted))
                    continue
                pending.append(pool.submit(work, _Source(number, image, image_dpi, size)))
                del image
                # Keep only a few decoded pages in memory at once.
                while len(pending) > workers * 2:
                    collect(pending.popleft())
            while pending:
                collect(pending.popleft())
    finally:
        document.close()

    result.cleaned.sort()
    writer = _new_writer(reader)
    for number, page in enumerate(reader.pages, start=1):
        if number in encoded:
            _add_image_page(writer, *encoded[number])
        else:
            writer.add_page(page)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as handle:
        writer.write(handle)
    return result


def preview(
    path: Path,
    number: int,
    output: Path,
    options: PageOptions | None = None,
    dpi: int = 300,
    password: str | None = None,
    height: int = 1400,
) -> Cleaned:
    """Write a side-by-side before/after JPEG of one page."""
    import pypdfium2 as pdfium

    _cv2()
    options = options or PageOptions()
    document = _open_pdfium(path, password)
    try:
        if not 1 <= number <= len(document):
            raise DocToolsError(f"Page {number} is outside 1-{len(document)}")
        page = document[number - 1]
        try:
            reason = _skip_reason(page, pdfium)
            if reason:
                raise DocToolsError(f"Page {number} is {reason}; only scanned pages are cleaned")
            image, image_dpi, _ = _page_image(page, dpi)
        finally:
            page.close()
    finally:
        document.close()

    cleaned = clean_image(image, image_dpi, options)
    before = image.convert("RGB")
    after = cleaned.image.convert("RGB")
    scale = min(1.0, height / before.height)
    size = (max(1, round(before.width * scale)), max(1, round(before.height * scale)))
    before = before.resize(size, Image.Resampling.LANCZOS)
    after = after.resize(size, Image.Resampling.LANCZOS)
    gap = max(8, size[0] // 40)
    canvas = Image.new("RGB", (size[0] * 2 + gap, size[1]), (205, 205, 205))
    canvas.paste(before, (0, 0))
    canvas.paste(after, (size[0] + gap, 0))
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, "JPEG", quality=85)
    return cleaned


# ---------------------------------------------------------------- book spreads


def is_spread(width: float, height: float) -> bool:
    return width > height * SPREAD_RATIO


def find_gutter(gray) -> float | None:
    """Where the fold of a two-page spread is, as a fraction of the width, or None if unclear.

    Looks at the middle 30% of the page for the column band that stands out most from its
    surroundings: the dark shadow of the binding or the light gap between two pages.
    """
    import numpy as np

    h, w = gray.shape
    if w < 20:
        return None
    rows = gray[int(h * 0.1): max(int(h * 0.9), int(h * 0.1) + 1)].astype(np.float64)
    profile = rows.mean(axis=0)
    window = max(1, w // 100)
    if window > 1:
        profile = np.convolve(profile, np.ones(window) / window, mode="same")
    lo, hi = int(w * 0.35), int(np.ceil(w * 0.65))
    band = profile[lo:hi]
    median = float(np.median(band))
    darkest, lightest = float(band.min()), float(band.max())
    if median - darkest >= lightest - median:
        depth, target, sign = median - darkest, darkest, -1
    else:
        depth, target, sign = lightest - median, lightest, 1
    if depth < 8:
        return None
    # Centre of the plateau around the extreme (a white gap can be wide).
    tolerance = max(2.0, depth * 0.1)
    near = np.abs(band - target) <= tolerance
    index = int(np.argmin(band) if sign < 0 else np.argmax(band))
    start = end = index
    while start > 0 and near[start - 1]:
        start -= 1
    while end < len(band) - 1 and near[end + 1]:
        end += 1
    return (lo + (start + end) / 2 + 0.5) / w


def _visible_size(page) -> tuple[float, float, int]:
    box = page.cropbox
    rotation = page.rotation % 360
    width, height = float(box.width), float(box.height)
    if rotation in (90, 270):
        width, height = height, width
    return width, height, rotation


def detect_spreads(
    path: Path, pages: Iterable[int] | None = None, gutter: str = "auto", password: str | None = None
) -> dict[int, float | None]:
    """Cut position (fraction of the visible width from the left) for each spread page; None for single pages."""
    if gutter not in ("auto", "middle"):
        raise DocToolsError("Gutter must be 'auto' or 'middle'")
    reader = PdfReader(str(path))
    if reader.is_encrypted and reader.decrypt(password or "") == 0:
        raise DocToolsError(f"{path.name} is password protected; pass --password")
    total = len(reader.pages)
    wanted = sorted(set(pages)) if pages is not None else list(range(1, total + 1))
    cuts: dict[int, float | None] = {}
    spreads = [n for n in wanted if is_spread(*_visible_size(reader.pages[n - 1])[:2])]
    for n in wanted:
        cuts[n] = 0.5 if n in spreads else None
    if gutter == "auto" and spreads:
        import numpy as np

        document = _open_pdfium(path, password)
        try:
            for n in spreads:
                page = document[n - 1]
                try:
                    width, height = page.get_size()
                    scale = min(40 / 72, 600 / max(width, height, 1))
                    gray = np.array(page.render(scale=scale, grayscale=True).to_pil().convert("L"))
                finally:
                    page.close()
                found = find_gutter(gray)
                if found is not None:
                    cuts[n] = round(found, 4)
        finally:
            document.close()
    return cuts


def _half_box(box: RectangleObject, rotation: int, cut: float, left: bool, overlap: float) -> RectangleObject:
    """The part of `box` to the visible left (or right) of `cut`, widened by `overlap` (fractions of the visible width)."""
    x0, y0, x1, y1 = (float(v) for v in (box.left, box.bottom, box.right, box.top))
    start, end = (0.0, min(1.0, cut + overlap)) if left else (max(0.0, cut - overlap), 1.0)
    if rotation == 0:
        return RectangleObject([x0 + start * (x1 - x0), y0, x0 + end * (x1 - x0), y1])
    if rotation == 180:
        return RectangleObject([x1 - end * (x1 - x0), y0, x1 - start * (x1 - x0), y1])
    if rotation == 90:  # turned clockwise: the visible left edge is the bottom of the page
        return RectangleObject([x0, y0 + start * (y1 - y0), x1, y0 + end * (y1 - y0)])
    return RectangleObject([x0, y1 - end * (y1 - y0), x1, y1 - start * (y1 - y0)])


@dataclass
class SplitResult:
    output: Path
    split: list[int] = field(default_factory=list)
    cuts: dict[int, float] = field(default_factory=dict)
    pages_out: int = 0


def split_spreads(
    path: Path,
    output: Path,
    pages: Iterable[int] | None = None,
    gutter: str = "auto",
    order: str = "ltr",
    overlap: float = 0.0,
    password: str | None = None,
) -> SplitResult:
    """Each wide (two-page) page becomes two pages by cropping, without re-rendering anything."""
    if order not in ("ltr", "rtl"):
        raise DocToolsError("Order must be 'ltr' or 'rtl'")
    if not 0 <= overlap <= 20:
        raise DocToolsError("Overlap must be between 0 and 20 percent")
    cuts = detect_spreads(path, pages, gutter, password)
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        reader.decrypt(password or "")
    writer = _new_writer(reader)
    result = SplitResult(output)
    for number, page in enumerate(reader.pages, start=1):
        cut = cuts.get(number)
        if cut is None:
            writer.add_page(page)
            continue
        _, _, rotation = _visible_size(page)
        box = RectangleObject(page.cropbox)
        halves = [True, False] if order == "ltr" else [False, True]
        for left in halves:
            # Each add_page makes its own page dictionary; the content stream and images stay shared.
            added = writer.add_page(page)
            half = _half_box(box, rotation, cut, left, overlap / 100)
            added.mediabox = half
            added.cropbox = half
            for name in ("/TrimBox", "/BleedBox", "/ArtBox"):
                if name in added:
                    added[NameObject(name)] = ArrayObject(FloatObject(v) for v in half)
        result.split.append(number)
        result.cuts[number] = cut
    result.pages_out = len(writer.pages)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as handle:
        writer.write(handle)
    return result
