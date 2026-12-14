import io
import zipfile

import pytest
from PIL import Image

from conftest import page_texts, run
from doctools.errors import DocToolsError
from doctools.pdf import ocr


def _zip_images(path):
    with zipfile.ZipFile(path) as archive:
        return {name: Image.open(io.BytesIO(archive.read(name))) for name in archive.namelist()}


def test_images_original_copies_the_scan(tmp_path, scanned_pdf):
    assert run("pdf", "images", scanned_pdf, "--zip", "-o", tmp_path / "s.zip") == 0
    images = _zip_images(tmp_path / "s.zip")
    assert list(images) == ["scan-p1.jpg", "scan-p2.jpg", "scan-p3.jpg"]
    # The embedded scan is 150 DPI letter; "original" must not resample it.
    assert images["scan-p1.jpg"].size == (1275, 1650)


def test_images_original_falls_back_to_render_for_text_pages(tmp_path, text_pdf):
    assert run("pdf", "images", text_pdf, "--pages", "1", "--dpi", "72", "--zip", "-o", tmp_path / "t.zip") == 0
    images = _zip_images(tmp_path / "t.zip")
    assert list(images) == ["text-p1.jpg"] and images["text-p1.jpg"].size == (612, 792)


def test_images_png_at_dpi_into_folder(tmp_path, scanned_pdf):
    assert run("pdf", "images", scanned_pdf, "--format", "png", "--dpi", "100", "--pages", "2", "-o", tmp_path / "out") == 0
    image = Image.open(tmp_path / "out" / "scan-p2.png")
    assert image.size == (850, 1100) and image.format == "PNG"


def test_images_rotated_page_renders_upright(tmp_path, rotated_pdf):
    assert run("pdf", "images", rotated_pdf, "--pages", "1", "--dpi", "72", "-o", tmp_path / "r") == 0
    assert Image.open(tmp_path / "r" / "rotated-p1.jpg").size == (792, 612)


def test_images_bad_dpi(tmp_path, scanned_pdf):
    assert run("pdf", "images", scanned_pdf, "--dpi", "5", "-o", tmp_path / "x") == 1


def _has_tesseract() -> bool:
    try:
        ocr.find_tesseract()
        return True
    except DocToolsError:
        return False


needs_tesseract = pytest.mark.skipif(not _has_tesseract(), reason="Tesseract is not installed")


@needs_tesseract
def test_ocr_makes_scan_searchable(tmp_path, scanned_pdf):
    assert page_texts(scanned_pdf) == ["", "", ""]
    out = tmp_path / "searchable.pdf"
    assert run("pdf", "ocr", scanned_pdf, "-o", out) == 0
    texts = page_texts(out)
    assert all("Invoice" in t and "amount" in t for t in texts)
    assert "2" in texts[1]


@needs_tesseract
def test_ocr_keeps_text_on_its_own_page_when_pages_share_contents(tmp_path, scanned_pdf):
    # Shrink writes identical pages with one shared content stream; OCR must not pile every
    # page's text into it.
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject

    writer = PdfWriter(clone_from=str(scanned_pdf))
    shared = writer.pages[0].raw_get("/Contents")
    names = [writer.pages[0]["/Resources"]["/XObject"]]
    for page in writer.pages:
        image = next(iter(page["/Resources"]["/XObject"].values()))
        page["/Resources"][NameObject("/XObject")][NameObject(list(names[0].keys())[0])] = image
        page[NameObject("/Contents")] = shared
    src = tmp_path / "shared.pdf"
    writer.write(src)
    assert len({id(p.raw_get("/Contents").get_object()) for p in PdfReader(src).pages}) == 1

    out = tmp_path / "shared-ocr.pdf"
    assert run("pdf", "ocr", src, "-o", out) == 0
    texts = page_texts(out)
    assert all(t.count("Invoice") == 1 for t in texts), texts


@needs_tesseract
def test_ocr_skips_pages_with_text(tmp_path, text_pdf, capsys):
    assert run("pdf", "ocr", text_pdf, "-o", tmp_path / "o.pdf") == 0
    assert "read text on 0 pages; skipped 5" in capsys.readouterr().out


@needs_tesseract
def test_ocr_unknown_language(tmp_path, scanned_pdf, capsys):
    assert run("pdf", "ocr", scanned_pdf, "--lang", "zzz", "-o", tmp_path / "o.pdf") == 1
    assert "not installed" in capsys.readouterr().err
