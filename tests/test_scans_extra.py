import io
import json

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter

from conftest import make_scanned_pdf, make_text_pdf, page_texts, run


# ---------------------------------------------------------------- helpers


def _xobjects(path):
    """(page, image XObject) pairs of every page's images."""
    reader = PdfReader(str(path))
    found = []
    for page in reader.pages:
        for ref in page["/Resources"]["/XObject"].values():
            found.append((page, ref.get_object()))
    return found


def _render(path, page=0, scale=1.0):
    document = pdfium.PdfDocument(str(path))
    try:
        return document[page].render(scale=scale).to_pil().convert("RGB")
    finally:
        document.close()


def _page_size(path, index=0):
    box = PdfReader(str(path)).pages[index].mediabox
    return float(box.width), float(box.height)


def _red_corner_image(size=(200, 100)) -> Image.Image:
    """White image with a red block in the top-left corner (to check orientation)."""
    image = Image.new("RGB", size, "white")
    ImageDraw.Draw(image).rectangle((0, 0, size[0] // 4, size[1] // 4), fill=(255, 0, 0))
    return image


def _is_red(pixel) -> bool:
    r, g, b = pixel[:3]
    return r > 200 and g < 80 and b < 80


def _with_blank_pages(path, source, blanks: list[int], total: int):
    """Copy `source`'s pages, inserting empty pages so the blanks end up at the given 1-based positions."""
    reader = PdfReader(str(source))
    writer = PdfWriter()
    pages = iter(reader.pages)
    for n in range(1, total + 1):
        if n in blanks:
            writer.add_blank_page(width=612, height=792)
        else:
            writer.add_page(next(pages))
    writer.write(path)
    return path


def _near_blank_scan(path, dpi=100):
    """A scanned back page: off-white paper, a few specks and a dark scanner edge."""
    image = Image.new("RGB", (int(8.5 * dpi), 11 * dpi), (246, 244, 238))
    draw = ImageDraw.Draw(image)
    for x, y in [(120, 300), (500, 800), (700, 150), (300, 1000)]:
        draw.ellipse((x, y, x + 2, y + 2), fill=(50, 50, 50))
    draw.rectangle((0, 0, 6, image.height), fill=(30, 30, 30))
    image.save(path, resolution=dpi)
    return path


# ---------------------------------------------------------------- from-images


def test_from_images_jpeg_passes_through_unchanged(tmp_path):
    source = tmp_path / "photo.jpg"
    _red_corner_image((300, 200)).save(source, "JPEG", quality=80, dpi=(100, 100))
    out = tmp_path / "out.pdf"
    assert run("pdf", "from-images", source, "-o", out) == 0
    [(_, image)] = _xobjects(out)
    assert image["/Filter"] == "/DCTDecode"
    assert image._data == source.read_bytes()
    # 300x200 px at the image's own 100 DPI = 3 x 2 inches.
    assert _page_size(out) == pytest.approx((216, 144), abs=0.01)


def test_from_images_fit_uses_dpi_option_and_default(tmp_path):
    png = tmp_path / "plain.png"
    Image.new("RGB", (600, 300), "white").save(png)  # no DPI recorded
    out = tmp_path / "out.pdf"
    assert run("pdf", "from-images", png, "-o", out) == 0
    assert _page_size(out) == pytest.approx((144, 72), abs=0.01)  # default 300 DPI
    assert run("pdf", "from-images", png, "--dpi", "150", "-o", out, "--force") == 0
    assert _page_size(out) == pytest.approx((288, 144), abs=0.01)


def test_from_images_png_with_alpha_is_flattened_on_white(tmp_path):
    source = tmp_path / "logo.png"
    image = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((40, 40, 60, 60), fill=(0, 0, 255, 255))
    image.save(source)
    out = tmp_path / "out.pdf"
    assert run("pdf", "from-images", source, "--dpi", "72", "-o", out) == 0
    [(_, xobject)] = _xobjects(out)
    assert xobject["/Filter"] == "/FlateDecode" and "/SMask" not in xobject
    rendered = _render(out)
    assert rendered.getpixel((5, 5)) == (255, 255, 255)
    assert rendered.getpixel((50, 50))[2] > 200 and rendered.getpixel((50, 50))[0] < 50


def test_from_images_lossless_for_png(tmp_path):
    source = tmp_path / "pattern.png"
    image = Image.new("RGB", (64, 32))
    image.putdata([((x * 4) % 256, (y * 8) % 256, (x * y) % 256) for y in range(32) for x in range(64)])
    image.save(source)
    out = tmp_path / "out.pdf"
    assert run("pdf", "from-images", source, "--dpi", "72", "-o", out) == 0
    [(_, xobject)] = _xobjects(out)
    decoded = Image.frombytes("RGB", (64, 32), xobject.get_data())
    assert decoded.tobytes() == image.tobytes()


def test_from_images_respects_exif_rotation(tmp_path):
    upright = _red_corner_image((200, 100))  # landscape, red top-left
    # Stored rotated 90 degrees anticlockwise; EXIF orientation 6 says "rotate clockwise to show".
    stored = upright.rotate(90, expand=True)
    exif = Image.Exif()
    exif[0x0112] = 6
    source = tmp_path / "phone.jpg"
    stored.save(source, "JPEG", quality=95, exif=exif.tobytes())
    out = tmp_path / "out.pdf"
    assert run("pdf", "from-images", source, "--dpi", "72", "-o", out) == 0
    assert _page_size(out) == pytest.approx((200, 100), abs=0.01)
    [(_, xobject)] = _xobjects(out)
    assert xobject._data == source.read_bytes()  # still passed through
    rendered = _render(out)
    assert _is_red(rendered.getpixel((10, 10)))
    assert not _is_red(rendered.getpixel((190, 90)))
    assert not _is_red(rendered.getpixel((190, 10)))


def test_from_images_a4_picks_orientation_and_centres(tmp_path):
    wide, tall = tmp_path / "wide.png", tmp_path / "tall.png"
    Image.new("RGB", (400, 200), "black").save(wide)
    Image.new("RGB", (200, 400), "black").save(tall)
    out = tmp_path / "out.pdf"
    assert run("pdf", "from-images", wide, tall, "--page-size", "a4", "--margin", "20", "-o", out) == 0
    assert _page_size(out, 0) == pytest.approx((841.89, 595.276), abs=0.01)
    assert _page_size(out, 1) == pytest.approx((595.276, 841.89), abs=0.01)
    # Landscape page: the image fills the width inside 20 mm margins and is centred vertically.
    rendered = _render(out, 0)
    margin = round(20 * 72 / 25.4)
    assert rendered.getpixel((margin - 5, rendered.height // 2)) == (255, 255, 255)
    assert rendered.getpixel((margin + 5, rendered.height // 2)) == (0, 0, 0)
    assert rendered.getpixel((rendered.width // 2, 20)) == (255, 255, 255)


def test_from_images_rejects_non_images(tmp_path, capsys):
    bad = tmp_path / "notes.txt"
    bad.write_text("hello", encoding="utf-8")
    assert run("pdf", "from-images", bad, "-o", tmp_path / "out.pdf") == 1
    assert "Could not read notes.txt" in capsys.readouterr().err


# ---------------------------------------------------------------- remove-blank


@pytest.fixture
def with_blanks(tmp_path):
    """6 pages: text, blank, text, near-blank scan, text, blank."""
    text = make_text_pdf(tmp_path / "text.pdf", pages=3)
    mixed = _with_blank_pages(tmp_path / "mixed.pdf", text, [2, 4, 6], 6)
    scan = PdfReader(str(_near_blank_scan(tmp_path / "back.pdf"))).pages[0]
    reader = PdfReader(str(mixed))
    writer = PdfWriter()
    for n, page in enumerate(reader.pages, start=1):
        writer.add_page(scan if n == 4 else page)
    writer.write(tmp_path / "doc.pdf")
    return tmp_path / "doc.pdf"


def test_remove_blank_json_reports_pages(with_blanks, capsys):
    assert run("pdf", "remove-blank", with_blanks, "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["blank"] == [2, 4, 6]
    pages = {p["page"]: p for p in report["pages"]}
    assert pages[2]["empty"] and pages[2]["ink"] == 0
    assert 0 < pages[4]["ink"] < 0.1 and not pages[4]["empty"]
    assert pages[1]["ink"] > 0.1 and not pages[1]["blank"]


def test_remove_blank_saves_without_blank_pages(tmp_path, with_blanks, capsys):
    out = tmp_path / "clean.pdf"
    assert run("pdf", "remove-blank", with_blanks, "-o", out) == 0
    assert page_texts(out) == ["Page 1", "Page 2", "Page 3"]
    assert "removed 3 blank pages: 2, 4, 6" in capsys.readouterr().out


def test_remove_blank_threshold_and_list(with_blanks, capsys):
    assert run("pdf", "remove-blank", with_blanks, "--threshold", "0", "--list") == 0
    out = capsys.readouterr().out
    assert "2 of 6 pages blank: 2, 6" in out  # only the truly empty pages at 0%


def test_remove_blank_refuses_all_blank(tmp_path, capsys):
    path = tmp_path / "empty.pdf"
    writer = PdfWriter()
    for _ in range(3):
        writer.add_blank_page(width=612, height=792)
    writer.write(path)
    assert run("pdf", "remove-blank", path, "-o", tmp_path / "x.pdf") == 1
    assert "Every page looks blank" in capsys.readouterr().err
    assert not (tmp_path / "x.pdf").exists()


# ---------------------------------------------------------------- compress


def test_compress_email_shrinks_scan_and_downsamples(tmp_path, capsys):
    scan = make_scanned_pdf(tmp_path / "scan.pdf", pages=2, dpi=300)
    out = tmp_path / "small.pdf"
    assert run("pdf", "compress", scan, "--preset", "email", "-o", out) == 0
    assert out.stat().st_size < scan.stat().st_size / 2
    assert "% smaller" in capsys.readouterr().out
    for _, image in _xobjects(out):
        # Letter at 100 DPI is 850 x 1100 pixels (was 2550 x 3300).
        assert (image["/Width"], image["/Height"]) == (850, 1100)
        assert image["/Filter"] == "/DCTDecode"
    assert _page_size(out) == pytest.approx((612, 792), abs=0.5)
    assert len(PdfReader(str(out)).pages) == 2


def test_compress_grayscale(tmp_path):
    scan = make_scanned_pdf(tmp_path / "scan.pdf", pages=1, dpi=150)
    out = tmp_path / "grey.pdf"
    assert run("pdf", "compress", scan, "--grayscale", "-o", out) == 0
    [(_, image)] = _xobjects(out)
    assert image["/ColorSpace"] == "/DeviceGray"
    Image.open(io.BytesIO(image._data)).verify()


def test_compress_text_pdf_stays_valid_and_never_grows(tmp_path, capsys):
    text = make_text_pdf(tmp_path / "text.pdf", pages=3)
    out = tmp_path / "small.pdf"
    assert run("pdf", "compress", text, "-o", out) == 0
    assert out.stat().st_size <= text.stat().st_size
    assert page_texts(out) == ["Page 1", "Page 2", "Page 3"]


def test_compress_keeps_original_when_not_smaller(tmp_path, capsys):
    # An already tiny, fully compressed file: nothing to gain.
    source = tmp_path / "tiny.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(source)
    out = tmp_path / "out.pdf"
    assert run("pdf", "compress", source, "-o", out) == 0
    assert out.read_bytes() == source.read_bytes()
    assert "kept the original" in capsys.readouterr().out


def test_compress_bad_quality(tmp_path, text_pdf):
    assert run("pdf", "compress", text_pdf, "--quality", "0", "-o", tmp_path / "x.pdf") == 1
