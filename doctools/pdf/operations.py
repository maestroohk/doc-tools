import io
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from doctools.errors import DocToolsError


@dataclass
class PdfInfo:
    path: Path
    pages: int
    encrypted: bool
    metadata: dict[str, str]


def open_pdf(path: Path, password: str | None = None) -> PdfReader:
    try:
        reader = PdfReader(str(path))
    except PdfReadError as error:
        raise DocToolsError(f"{path.name} is not a readable PDF: {error}") from None
    if reader.is_encrypted and reader.decrypt(password or "") == 0:
        raise DocToolsError(f"{path.name} is password protected; pass --password")
    return reader


def _new_writer(reader: PdfReader) -> PdfWriter:
    writer = PdfWriter()
    if reader.metadata:
        writer.add_metadata({k: v for k, v in reader.metadata.items() if isinstance(v, str)})
    return writer


def _write(writer: PdfWriter, output: Path) -> Path:
    with output.open("wb") as handle:
        writer.write(handle)
    return output


IMAGE_FORMATS = {"jpg": "JPEG", "png": "PNG"}
# "original" copies a scanned page's embedded JPEG/JPEG 2000 out untouched; other pages fall back to JPG.
EXPORT_FORMATS = ["original", *IMAGE_FORMATS]
_DIRECT = {"DCTDecode": "jpg", "JPXDecode": "jp2"}


def save_parts(parts: Iterable[tuple[str, bytes]], output: Path) -> list[Path]:
    """Write named files into a folder, or into a .zip archive when output ends in .zip."""
    if output.suffix.lower() == ".zip":
        output.parent.mkdir(parents=True, exist_ok=True)
        names = []
        # Images and PDFs are already compressed; deflating them again only costs time.
        with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:
            for name, data in parts:
                archive.writestr(name, data)
                names.append(output / name)
        if not names:
            output.unlink()
        return names
    output.mkdir(parents=True, exist_ok=True)
    written = []
    for name, data in parts:
        (output / name).write_bytes(data)
        written.append(output / name)
    return written


def info(path: Path, password: str | None = None) -> PdfInfo:
    reader = open_pdf(path, password)
    metadata = {k.lstrip("/"): str(v) for k, v in (reader.metadata or {}).items()}
    return PdfInfo(path, len(reader.pages), reader.is_encrypted, metadata)


def page_count(reader: PdfReader) -> int:
    return len(reader.pages)


def extract_text(reader: PdfReader, pages: Iterable[int]) -> str:
    chunks = []
    for number in pages:
        text = reader.pages[number - 1].extract_text() or ""
        chunks.append(f"--- Page {number} ---\n{text.strip()}\n")
    return "\n".join(chunks)


def _pages_writer(reader: PdfReader, pages: Iterable[int]) -> PdfWriter:
    writer = _new_writer(reader)
    for number in pages:
        writer.add_page(reader.pages[number - 1])
    if not writer.pages:
        raise DocToolsError("That would leave no pages; nothing to save")
    return writer


def write_pages(reader: PdfReader, pages: Iterable[int], output: Path) -> Path:
    return _write(_pages_writer(reader, pages), output)


def rotate(reader: PdfReader, pages: set[int], degrees: int, output: Path) -> Path:
    if degrees % 90:
        raise DocToolsError("Rotation must be a multiple of 90 degrees")
    writer = _new_writer(reader)
    for number, page in enumerate(reader.pages, start=1):
        added = writer.add_page(page)
        if number in pages:
            added.rotate(degrees)
    return _write(writer, output)


def merge(sources: list[tuple[PdfReader, list[int]]], output: Path) -> Path:
    writer = _new_writer(sources[0][0])
    for reader, pages in sources:
        for number in pages:
            writer.add_page(reader.pages[number - 1])
    return _write(writer, output)


def split_parts(reader: PdfReader, groups: list[list[int]], stem: str) -> Iterator[tuple[str, bytes]]:
    for pages in groups:
        label = f"{pages[0]}" if len(pages) == 1 else f"{pages[0]}-{pages[-1]}"
        buffer = io.BytesIO()
        _pages_writer(reader, pages).write(buffer)
        yield f"{stem}-p{label}.pdf", buffer.getvalue()


def split(reader: PdfReader, groups: list[list[int]], output: Path, stem: str) -> list[Path]:
    """One PDF per group of pages, saved into a folder (or a .zip)."""
    return save_parts(split_parts(reader, groups, stem), output)


def _original_scan(page) -> tuple[bytes, str] | None:
    """The page's embedded scan, if the page is just one upright full-page JPEG/JPEG 2000 image."""
    import pypdfium2 as pdfium

    if page.get_rotation():
        return None
    images = list(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
    if len(images) != 1:
        return None
    image = images[0]
    filters = image.get_filters()
    if not filters or filters[-1] not in _DIRECT:
        return None
    a, b, c, d, _, _ = image.get_matrix().get()
    if abs(b) > 1e-6 or abs(c) > 1e-6 or a <= 0 or d <= 0:
        return None
    left, bottom, right, top = image.get_bounds()
    width, height = page.get_size()
    if (right - left) * (top - bottom) < 0.85 * width * height:
        return None
    buffer = io.BytesIO()
    image.extract(buffer)
    return buffer.getvalue(), _DIRECT[filters[-1]]


def image_parts(
    path: Path,
    pages: Iterable[int],
    stem: str,
    fmt: str = "original",
    dpi: int = 300,
    quality: int = 90,
    password: str | None = None,
) -> Iterator[tuple[str, bytes]]:
    """One image per page, e.g. to turn a scanned PDF back into individual scans."""
    import pypdfium2 as pdfium

    if fmt not in EXPORT_FORMATS:
        raise DocToolsError(f"Image format must be one of: {', '.join(EXPORT_FORMATS)}")
    if not 36 <= dpi <= 1200:
        raise DocToolsError("DPI must be between 36 and 1200")
    try:
        document = pdfium.PdfDocument(str(path), password=password or None)
    except pdfium.PdfiumError as error:
        raise DocToolsError(f"Could not open {path.name}: {error}") from None
    try:
        for number in pages:
            page = document[number - 1]
            try:
                if fmt == "original" and (scan := _original_scan(page)):
                    data, ext = scan
                    yield f"{stem}-p{number}.{ext}", data
                    continue
                ext = "jpg" if fmt == "original" else fmt
                image = page.render(scale=dpi / 72).to_pil()
            finally:
                page.close()
            if ext == "jpg" and image.mode != "RGB":
                image = image.convert("RGB")
            buffer = io.BytesIO()
            # PNG "optimize" is several times slower on noisy scans for almost no saving.
            options = {"quality": quality, "optimize": True} if ext == "jpg" else {"compress_level": 3}
            image.save(buffer, IMAGE_FORMATS[ext], dpi=(dpi, dpi), **options)
            yield f"{stem}-p{number}.{ext}", buffer.getvalue()
    finally:
        document.close()


def to_images(path: Path, pages: Iterable[int], output: Path, stem: str, **options) -> list[Path]:
    """Save each page as an image file into a folder (or a .zip)."""
    return save_parts(image_parts(path, pages, stem, **options), output)


def set_password(reader: PdfReader, user_password: str | None, output: Path) -> Path:
    writer = _new_writer(reader)
    for page in reader.pages:
        writer.add_page(page)
    if user_password:
        writer.encrypt(user_password, algorithm="AES-256")
    return _write(writer, output)
