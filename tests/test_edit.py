import numpy as np
import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, RectangleObject

from conftest import make_text_pdf, page_texts, run

MM = 72 / 25.4


def offset_pdf(path, source):
    """Pages whose media box doesn't start at 0,0 and whose crop box is smaller than the media box."""
    reader = PdfReader(str(source))
    writer = PdfWriter()
    for page in reader.pages:
        added = writer.add_page(page)
        added.mediabox = RectangleObject([-100, -50, 612, 792])
        added[NameObject("/CropBox")] = RectangleObject([50, 100, 500, 750])
    writer.write(path)
    return path


def blank_pdf(path, pages=1):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(612, 792)
    writer.write(path)
    return path


def content_bytes(path, index=0):
    return PdfReader(str(path)).pages[index].get_contents().get_data()


def char_boxes(path, index):
    document = pdfium.PdfDocument(str(path))
    try:
        textpage = document[index].get_textpage()
        return [textpage.get_charbox(i) for i in range(textpage.count_chars())], textpage.get_text_range()
    finally:
        document.close()


# ---------- watermark ----------

def test_watermark_text_and_opacity(tmp_path, text_pdf):
    out = tmp_path / "w.pdf"
    assert run("pdf", "watermark", text_pdf, "--text", "CONFIDENTIAL", "--angle", "0", "--opacity", "0.3", "-o", out) == 0
    texts = page_texts(out)
    assert all("CONFIDENTIAL" in t and f"Page {n}" in t for n, t in enumerate(texts, 1))
    page = PdfReader(str(out)).pages[0]
    states = page["/Resources"]["/ExtGState"]
    assert any(abs(float(s.get_object()["/ca"]) - 0.3) < 1e-6 for s in states.values())


def test_watermark_behind_vs_on_top(tmp_path, text_pdf):
    top, under = tmp_path / "top.pdf", tmp_path / "under.pdf"
    assert run("pdf", "watermark", text_pdf, "--text", "DRAFT", "-o", top) == 0
    assert run("pdf", "watermark", text_pdf, "--text", "DRAFT", "--behind", "-o", under) == 0
    on_top, behind = content_bytes(top), content_bytes(under)
    assert on_top.index(b"(Page 1)") < on_top.index(b" gs")
    assert behind.index(b" gs") < behind.index(b"(Page 1)")


@pytest.mark.parametrize("extra", [[], ["--behind"], ["--position", "tile"]])
def test_watermark_is_tagged_as_artifact(tmp_path, text_pdf, extra):
    out = tmp_path / "w.pdf"
    assert run("pdf", "watermark", text_pdf, "--text", "DRAFT", *extra, "-o", out) == 0
    data = content_bytes(out)
    start = data.index(b"/Artifact <</Type /Pagination /Subtype /Watermark>> BDC")
    end = data.index(b"EMC", start)
    assert start < data.index(b" gs") < data.index(b"BT", start) < end
    assert (data.index(b"(Page 1)") < start) != ("--behind" in extra)


def test_watermark_only_selected_pages(tmp_path, text_pdf):
    out = tmp_path / "w.pdf"
    assert run("pdf", "watermark", text_pdf, "--text", "PAID", "--angle", "0", "--pages", "2", "-o", out) == 0
    assert ["PAID" in t for t in page_texts(out)] == [False, True, False, False, False]


def test_image_watermark_is_embedded_once(tmp_path, text_pdf):
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (40, 20), (200, 0, 0, 128)).save(logo)
    out = tmp_path / "w.pdf"
    assert run("pdf", "watermark", text_pdf, "--image", logo, "--position", "tile", "-o", out) == 0
    reader = PdfReader(str(out))
    images = set()
    for page in reader.pages:
        for ref in page["/Resources"]["/XObject"].values():
            if ref.get_object()["/Subtype"] == "/Image":
                images.add(ref.idnum)
    assert len(images) == 1
    assert content_bytes(out, 4).count(b" Do") > 1


def test_watermark_on_rotated_page_is_upright(tmp_path, rotated_pdf):
    out = tmp_path / "w.pdf"
    assert run("pdf", "watermark", rotated_pdf, "--text", "TOP", "--angle", "0", "--position", "top",
               "--color", "#ff0000", "--opacity", "1", "--size", "40", "-o", out) == 0
    document = pdfium.PdfDocument(str(out))
    pixels = np.asarray(document[0].render(scale=0.5).to_pil().convert("RGB")).astype(int)
    document.close()
    red = (pixels[..., 0] > 200) & (pixels[..., 1] < 120)
    rows, cols = np.nonzero(red)
    height, width = red.shape
    assert width > height  # the rotated page is displayed landscape
    assert rows.max() < height * 0.25
    assert abs((cols.min() + cols.max()) / 2 - width / 2) < width * 0.05


def test_watermark_rejects_non_latin_text(tmp_path, text_pdf, capsys):
    assert run("pdf", "watermark", text_pdf, "--text", "秘密", "-o", tmp_path / "w.pdf") == 1
    assert "can't be drawn" in capsys.readouterr().err


# ---------- page numbers ----------

def test_page_numbers_default_format(tmp_path, text_pdf):
    out = tmp_path / "n.pdf"
    assert run("pdf", "number", text_pdf, "-o", out) == 0
    assert [t.splitlines()[-1] for t in page_texts(out)] == [f"Page {n} of 5" for n in range(1, 6)]


def test_page_numbers_start_and_skip_first(tmp_path, text_pdf):
    out = tmp_path / "n.pdf"
    assert run("pdf", "number", text_pdf, "--format", "{n} / {total}", "--start", "3", "--skip-first", "-o", out) == 0
    texts = page_texts(out)
    assert texts[0] == "Page 1"
    assert [t.splitlines()[-1] for t in texts[1:]] == ["4 / 7", "5 / 7", "6 / 7", "7 / 7"]


def test_bates_numbers(tmp_path, text_pdf):
    out = tmp_path / "n.pdf"
    assert run("pdf", "number", text_pdf, "--bates", "ABC", "--start", "123", "-o", out) == 0
    assert [t.splitlines()[-1] for t in page_texts(out)] == [f"ABC{n:06d}" for n in range(123, 128)]


@pytest.mark.parametrize("position", ["bottom-left", "top-right"])
def test_page_numbers_land_inside_crop_box(tmp_path, text_pdf, position):
    source = offset_pdf(tmp_path / "offset.pdf", text_pdf)
    out = tmp_path / "n.pdf"
    assert run("pdf", "number", source, "--format", "{n}", "--position", position, "--margin", "20", "-o", out) == 0
    boxes, text = char_boxes(out, 1)
    assert "2" in text
    digit = boxes[text.index("2", text.index("Page 2") + 6)]
    left, bottom, right, top = digit
    assert 50 <= left and right <= 500 and 100 <= bottom and top <= 750
    if position == "bottom-left":
        assert left < 50 + 40 and bottom < 100 + 40
    else:
        assert right > 500 - 40 and top > 750 - 40


def test_page_numbers_need_placeholder(tmp_path, text_pdf, capsys):
    assert run("pdf", "number", text_pdf, "--format", "Page", "-o", tmp_path / "n.pdf") == 1
    assert "{n}" in capsys.readouterr().err


# ---------- resize ----------

def test_resize_letter_to_a4(tmp_path, text_pdf):
    out = tmp_path / "a4.pdf"
    assert run("pdf", "resize", text_pdf, "--size", "a4", "-o", out) == 0
    for page in PdfReader(str(out)).pages:
        assert abs(float(page.mediabox.width) - 210 * MM) < 0.5
        assert abs(float(page.mediabox.height) - 297 * MM) < 0.5
    assert page_texts(out) == [f"Page {n}" for n in range(1, 6)]
    boxes, text = char_boxes(out, 0)
    assert all(0 <= b[0] and b[2] <= 210 * MM for b in boxes)


def test_resize_auto_orientation_follows_each_page(tmp_path, rotated_pdf):
    out = tmp_path / "a4.pdf"
    assert run("pdf", "resize", rotated_pdf, "--size", "a4", "-o", out) == 0
    pages = PdfReader(str(out)).pages
    assert float(pages[0].mediabox.width) > float(pages[0].mediabox.height)  # was displayed landscape
    assert float(pages[1].mediabox.width) < float(pages[1].mediabox.height)
    assert pages[0].rotation == 0
    assert "Page 1" in page_texts(out)[0]


def test_resize_custom_size_and_bad_size(tmp_path, text_pdf, capsys):
    out = tmp_path / "r.pdf"
    assert run("pdf", "resize", text_pdf, "--size", "4x6in", "--orientation", "landscape", "-o", out) == 0
    box = PdfReader(str(out)).pages[0].mediabox
    assert (round(float(box.width)), round(float(box.height))) == (432, 288)
    assert run("pdf", "resize", text_pdf, "--size", "huge", "-o", tmp_path / "x.pdf") == 1
    assert "Size must be" in capsys.readouterr().err


# ---------- crop ----------

def test_crop_margins_in_mm(tmp_path, text_pdf):
    out = tmp_path / "c.pdf"
    assert run("pdf", "crop", text_pdf, "--margins", "10,20,30,40", "-o", out) == 0
    page = PdfReader(str(out)).pages[0]
    crop = [float(v) for v in page.cropbox]
    assert crop == pytest.approx([40 * MM, 30 * MM, 612 - 20 * MM, 792 - 10 * MM], abs=0.01)
    assert [float(v) for v in page.trimbox] == pytest.approx(crop, abs=0.01)
    assert [float(v) for v in page.mediabox] == [0, 0, 612, 792]


def test_crop_margins_respect_offset_crop_box(tmp_path, text_pdf):
    source = offset_pdf(tmp_path / "offset.pdf", text_pdf)
    out = tmp_path / "c.pdf"
    assert run("pdf", "crop", source, "--margins", "10", "--unit", "pt", "-o", out) == 0
    assert [float(v) for v in PdfReader(str(out)).pages[0].cropbox] == pytest.approx([60, 110, 490, 740])


def test_auto_crop_finds_text_block(tmp_path, text_pdf):
    out = tmp_path / "c.pdf"
    assert run("pdf", "crop", text_pdf, "--auto", "--padding", "2", "--unit", "pt", "-o", out) == 0
    left, bottom, right, top = (float(v) for v in PdfReader(str(out)).pages[0].cropbox)
    # "Page 1" in 36pt Helvetica starts at 72,700.
    assert 64 <= left <= 74 and 680 <= bottom <= 702 and 160 <= right <= 200 and 724 <= top <= 740
    assert "Page 1" in page_texts(out)[0]


def test_auto_crop_never_empties_a_blank_page(tmp_path, capsys):
    source = blank_pdf(tmp_path / "blank.pdf")
    out = tmp_path / "c.pdf"
    assert run("pdf", "crop", source, "--auto", "-o", out) == 0
    assert "blank" in capsys.readouterr().out
    assert [float(v) for v in PdfReader(str(out)).pages[0].cropbox] == [0, 0, 612, 792]


def test_crop_margins_too_large(tmp_path, text_pdf, capsys):
    assert run("pdf", "crop", text_pdf, "--margins", "200", "-o", tmp_path / "c.pdf") == 1
    assert "remove all" in capsys.readouterr().err


def test_crop_needs_a_mode(tmp_path, text_pdf, capsys):
    assert run("pdf", "crop", text_pdf, "-o", tmp_path / "c.pdf") == 1
    assert "--margins or --auto" in capsys.readouterr().err


def test_page_count_kept(tmp_path):
    source = make_text_pdf(tmp_path / "s.pdf", 2)
    out = tmp_path / "c.pdf"
    assert run("pdf", "crop", source, "--margins", "5", "--pages", "2", "-o", out) == 0
    pages = PdfReader(str(out)).pages
    assert len(pages) == 2 and [float(v) for v in pages[0].cropbox] == [0, 0, 612, 792]
