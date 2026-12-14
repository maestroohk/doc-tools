"""Read barcodes / QR codes from PDF pages, and split a scanned stack at blank pages or code cover sheets."""

import io
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path

from pypdf import PdfReader

from doctools.errors import DocToolsError

INSTALL_HINT = "Reading barcodes needs zxing-cpp: pip install -e .[scans]"

# Friendly names accepted by --formats, besides zxing-cpp's own names (QRCode, Code128, EAN13, ...).
_ALIASES = {
    "qr": "QRCode",
    "microqr": "MicroQRCode",
    "rmqr": "RMQRCode",
    "datamatrix": "DataMatrix",
    "dm": "DataMatrix",
    "pdf417": "PDF417",
    "ean": "EAN13",
    "upc": "UPCA",
    "itf": "ITF",
    "aztec": "Aztec",
}

# A rendered page is "scan-like" (worth a second, sharper look) when an image covers most of it.
_SCAN_COVER = 0.6
_RETRY_DPI = 300

Progress = Callable[[int, int], None]


@dataclass
class Code:
    page: int
    format: str
    text: str
    x: float
    y: float
    w: float
    h: float

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Part:
    name: str
    pages: list[int]
    separator: int | None = None
    code: str | None = None

    def as_dict(self) -> dict:
        return {**asdict(self), "ranges": page_ranges(self.pages)}


@dataclass
class StackPlan:
    pages: int
    separators: list[int] = field(default_factory=list)
    parts: list[Part] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"pages": self.pages, "separators": self.separators, "parts": [p.as_dict() for p in self.parts]}


def _zxing():
    try:
        import zxingcpp
    except ImportError:
        raise DocToolsError(INSTALL_HINT) from None
    return zxingcpp


def _norm(name: str) -> str:
    return re.sub(r"[\s_\-]", "", name).lower()


def parse_formats(spec: str | None):
    """'qr,code128' -> zxing-cpp BarcodeFormats (None = every format)."""
    if not spec or not spec.strip():
        return None
    zxingcpp = _zxing()
    known = {_norm(name): name for name in getattr(zxingcpp.BarcodeFormat, "__members__", {})}
    names = []
    for item in spec.split(","):
        if not item.strip():
            continue
        key = _norm(item)
        name = _ALIASES.get(key) or known.get(key)
        if not name or name in ("NONE",):
            choices = "qr, code128, code39, ean13, ean8, upca, itf, datamatrix, pdf417, aztec, ..."
            raise DocToolsError(f"Unknown barcode format '{item.strip()}' (try: {choices})")
        names.append(name)
    try:
        return zxingcpp.barcode_formats_from_str(",".join(names))
    except ValueError as error:
        raise DocToolsError(f"Unsupported barcode format list '{spec}': {error}") from None


def format_label(fmt) -> str:
    """Human name of a zxing-cpp format, e.g. 'QR Code', 'Code 128'."""
    text = str(fmt)
    return getattr(fmt, "name", text) if text.startswith("BarcodeFormat.") else text


def page_ranges(pages: list[int]) -> str:
    """[1,2,3,5] -> '1-3,5'."""
    out: list[str] = []
    start = prev = None
    for n in pages:
        if prev is not None and n == prev + 1:
            prev = n
            continue
        if start is not None:
            out.append(f"{start}" if start == prev else f"{start}-{prev}")
        start = prev = n
    if start is not None:
        out.append(f"{start}" if start == prev else f"{start}-{prev}")
    return ",".join(out)


def _open(path: Path, password: str | None):
    import pypdfium2 as pdfium

    try:
        return pdfium.PdfDocument(str(path), password=password or None)
    except pdfium.PdfiumError as error:
        raise DocToolsError(f"Could not open {path.name}: {error}") from None


def _looks_scanned(page) -> bool:
    import pypdfium2 as pdfium

    width, height = page.get_size()
    area = width * height or 1
    for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = image.get_bounds()
        if (right - left) * (top - bottom) >= _SCAN_COVER * area:
            return True
    return False


def _render(page, dpi: int):
    return page.render(scale=dpi / 72, grayscale=True).to_pil().convert("L")


def _decode(image, number: int, formats) -> list[Code]:
    zxingcpp = _zxing()
    options = {"formats": formats} if formats is not None else {}
    width, height = image.size
    found = []
    for result in zxingcpp.read_barcodes(image, **options):
        if hasattr(result, "valid") and not result.valid:
            continue
        pos = result.position
        points = [pos.top_left, pos.top_right, pos.bottom_right, pos.bottom_left]
        xs = [min(max(p.x, 0), width) for p in points]
        ys = [min(max(p.y, 0), height) for p in points]
        left, top = min(xs), min(ys)
        found.append(Code(
            page=number,
            format=format_label(result.format),
            text=result.text,
            x=round(left / width, 4),
            y=round(top / height, 4),
            w=round((max(xs) - left) / width, 4),
            h=round((max(ys) - top) / height, 4),
        ))
    found.sort(key=lambda c: (round(c.y, 2), c.x))
    return found


def _page_codes(page, number: int, dpi: int, formats) -> list[Code]:
    codes = _decode(_render(page, dpi), number, formats)
    if not codes and dpi < _RETRY_DPI and _looks_scanned(page):
        codes = _decode(_render(page, _RETRY_DPI), number, formats)
    return codes


def find_codes(
    path: Path,
    pages: Iterable[int] | None = None,
    dpi: int = 200,
    formats=None,
    password: str | None = None,
    progress: Progress | None = None,
) -> list[Code]:
    """Every barcode / QR code on the given pages, in reading order."""
    if not 72 <= dpi <= 600:
        raise DocToolsError("DPI must be between 72 and 600")
    _zxing()
    document = _open(path, password)
    try:
        wanted = list(pages) if pages is not None else list(range(1, len(document) + 1))
        found: list[Code] = []
        for index, number in enumerate(wanted, start=1):
            page = document[number - 1]
            try:
                found.extend(_page_codes(page, number, dpi, formats))
            finally:
                page.close()
            if progress:
                progress(index, len(wanted))
        return found
    finally:
        document.close()


# ---------- Splitting a scanned stack ----------

_BLANK_DPI = 40
_MARGIN = 0.06  # ignore this fraction of each edge (punch holes, scanner shadows)


def ink_fraction(page) -> float:
    """Share of the page (in %, border margin ignored) that is noticeably darker than the paper."""
    import numpy as np

    image = np.asarray(_render(page, _BLANK_DPI), dtype=np.float32)
    h, w = image.shape
    my, mx = int(h * _MARGIN), int(w * _MARGIN)
    core = image[my:h - my or None, mx:w - mx or None]
    if not core.size:
        return 0.0
    paper = float(np.percentile(core, 90))
    dark = core < min(paper - 40, paper * 0.8)
    return float(dark.mean() * 100)


def blank_pages(path: Path, threshold: float = 0.1, password: str | None = None,
                progress: Progress | None = None) -> list[int]:
    if threshold < 0 or threshold > 100:
        raise DocToolsError("Threshold must be a percentage between 0 and 100")
    document = _open(path, password)
    try:
        blanks = []
        total = len(document)
        for number in range(1, total + 1):
            page = document[number - 1]
            try:
                if ink_fraction(page) < threshold:
                    blanks.append(number)
            finally:
                page.close()
            if progress:
                progress(number, total)
        return blanks
    finally:
        document.close()


def code_pages(path: Path, pattern: str | None = None, dpi: int = 200, formats=None,
               password: str | None = None, progress: Progress | None = None) -> dict[int, str]:
    """Page -> decoded text of the first code on it (matching pattern, if given)."""
    try:
        regex = re.compile(pattern) if pattern else None
    except re.error as error:
        raise DocToolsError(f"Invalid pattern '{pattern}': {error}") from None
    found: dict[int, str] = {}
    for code in find_codes(path, dpi=dpi, formats=formats, password=password, progress=progress):
        if code.page in found:
            continue
        if regex is None or regex.search(code.text):
            found[code.page] = code.text
    return found


_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def safe_name(text: str, limit: int = 80) -> str:
    """Text made safe as a file name (no extension)."""
    name = _UNSAFE.sub("_", text).strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    name = re.sub(r"_+", "_", name).strip(" _")
    return name[:limit].rstrip(" ._") or ""


def _unique(names: list[str]) -> list[str]:
    """Add -2, -3, ... to repeated names (case-insensitive, like Windows file names)."""
    seen: dict[str, int] = {}
    taken = {n.lower() for n in names}
    out = []
    for name in names:
        key = name.lower()
        if key not in seen:
            seen[key] = 1
            out.append(name)
            continue
        count = seen[key]
        while True:
            count += 1
            candidate = f"{name}-{count}"
            if candidate.lower() not in taken:
                break
        seen[key] = count
        taken.add(candidate.lower())
        out.append(candidate)
    return out


def plan_stack(
    path: Path,
    stem: str,
    at: str = "blank",
    pattern: str | None = None,
    keep_separators: bool = False,
    name_from_code: bool = False,
    threshold: float = 0.1,
    password: str | None = None,
    progress: Progress | None = None,
) -> StackPlan:
    """Work out where each document in the stack starts and ends, without writing anything."""
    if at not in ("blank", "code"):
        raise DocToolsError("--at must be 'blank' or 'code'")
    if name_from_code and at != "code":
        raise DocToolsError("--name-from-code needs --at code")
    if pattern and at != "code":
        raise DocToolsError("--pattern needs --at code")
    document = _open(path, password)
    total = len(document)
    document.close()

    codes: dict[int, str] = {}
    if at == "blank":
        separators = blank_pages(path, threshold, password, progress)
        if not separators:
            raise DocToolsError(
                f"No blank pages found to split at (try a higher --threshold than {threshold:g})"
            )
        if len(separators) == total:
            raise DocToolsError("Every page looks blank; nothing to split")
    else:
        codes = code_pages(path, pattern, password=password, progress=progress)
        separators = sorted(codes)
        if not separators:
            what = f" matching '{pattern}'" if pattern else ""
            raise DocToolsError(f"No pages with a barcode or QR code{what} found to split at")

    sep_set = set(separators)
    # Each group: the separator run that opened it (may be empty for the first) + content pages.
    groups: list[tuple[list[int], list[int]]] = [([], [])]
    for number in range(1, total + 1):
        if number in sep_set:
            seps, content = groups[-1]
            # Consecutive blank pages count as one separator; each code page starts its own document.
            if at == "blank" and seps and not content:
                seps.append(number)
            else:
                groups.append(([number], []))
        else:
            groups[-1][1].append(number)

    plan = StackPlan(pages=total, separators=separators)
    raw_names: list[str] = []
    for seps, content in groups:
        if not content:
            continue
        separator = seps[0] if seps else None
        pages = (seps + content) if keep_separators else content
        code = codes.get(separator) if separator else None
        plan.parts.append(Part(name="", pages=pages, separator=separator, code=code))
        raw_names.append(safe_name(code) if (name_from_code and code) else "")
    if not plan.parts:
        raise DocToolsError("Every page is a separator; nothing to save")

    names = [n or f"{stem}-part{i:02d}" for i, n in enumerate(raw_names, start=1)]
    for part, name in zip(plan.parts, _unique(names)):
        part.name = f"{name}.pdf"
    return plan


def rename_parts(plan: StackPlan, names: list[str]) -> None:
    """Apply custom names (one per part, in order); sanitized and made unique."""
    if len(names) != len(plan.parts):
        raise DocToolsError(f"Got {len(names)} names for {len(plan.parts)} documents")
    cleaned = []
    for i, name in enumerate(names):
        base = re.sub(r"\.pdf$", "", str(name).strip(), flags=re.IGNORECASE)
        cleaned.append(safe_name(base) or plan.parts[i].name[:-4])
    for part, name in zip(plan.parts, _unique(cleaned)):
        part.name = f"{name}.pdf"


def stack_parts(reader: PdfReader, plan: StackPlan) -> Iterator[tuple[str, bytes]]:
    from pypdf import PdfWriter

    for part in plan.parts:
        writer = PdfWriter()
        if reader.metadata:
            writer.add_metadata({k: v for k, v in reader.metadata.items() if isinstance(v, str)})
        for number in part.pages:
            writer.add_page(reader.pages[number - 1])
        buffer = io.BytesIO()
        writer.write(buffer)
        yield part.name, buffer.getvalue()
