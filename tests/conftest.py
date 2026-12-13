"""Fixture PDFs are generated on the fly so the repo holds no binary test files."""

import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from doctools.cli import main


def _font(size: int):
    for name in ("arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def make_text_pdf(path: Path, pages: int = 5, label: str = "Page") -> Path:
    """Real text PDF: page n says '<label> n' in Helvetica."""
    writer = PdfWriter()
    for n in range(1, pages + 1):
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 36 Tf 72 700 Td ({label} {n}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)
    return path


def make_scanned_pdf(path: Path, pages: int = 3, dpi: int = 150) -> Path:
    """Image-only PDF like a scanner makes: one JPEG per page, large clear text for OCR."""
    images = []
    for n in range(1, pages + 1):
        image = Image.new("RGB", (int(8.5 * dpi), 11 * dpi), (250, 248, 240))
        draw = ImageDraw.Draw(image)
        draw.text((int(0.8 * dpi), int(0.8 * dpi)), f"Invoice number {n}", fill=(10, 10, 10), font=_font(dpi // 3))
        draw.text((int(0.8 * dpi), int(1.6 * dpi)), "Total amount due", fill=(10, 10, 10), font=_font(dpi // 4))
        images.append(image)
    images[0].save(path, save_all=True, append_images=images[1:], resolution=dpi, quality=90)
    return path


@pytest.fixture
def text_pdf(tmp_path: Path) -> Path:
    return make_text_pdf(tmp_path / "text.pdf")


@pytest.fixture
def scanned_pdf(tmp_path: Path) -> Path:
    return make_scanned_pdf(tmp_path / "scan.pdf")


@pytest.fixture
def encrypted_pdf(tmp_path: Path, text_pdf: Path) -> Path:
    path = tmp_path / "locked.pdf"
    assert run("pdf", "protect", text_pdf, "s3cret", "-o", path) == 0
    return path


@pytest.fixture
def rotated_pdf(tmp_path: Path, text_pdf: Path) -> Path:
    path = tmp_path / "rotated.pdf"
    assert run("pdf", "rotate", text_pdf, "90", "--pages", "1", "-o", path) == 0
    return path


def run(*args) -> int:
    """Run the doctools CLI in-process; returns the exit code."""
    return main([str(a) for a in args])


def page_texts(path: Path, password: str | None = None) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if password:
        reader.decrypt(password)
    return [(page.extract_text() or "").strip() for page in reader.pages]


def jpeg_bytes(size=(10, 10)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size).save(buffer, "JPEG")
    return buffer.getvalue()
