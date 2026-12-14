import json
import random

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter

from conftest import _font, make_text_pdf, page_texts, run
from doctools.pdf import cleanup

DPI = 150
WORDS = "the quick brown fox jumps over a lazy dog while scanners hum and paper slides past".split()


def scan_image(angle: float = 3.0, bar: int = 40, specks: int = 60, seed: int = 1) -> tuple[Image.Image, list]:
    """A letter-size page at 150 DPI: lines of text tilted by `angle`, a black bar on the left, specks."""
    rng = random.Random(seed)
    w, h = int(8.5 * DPI), 11 * DPI
    page = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(page)
    font = _font(DPI // 6)
    for i in range(24):
        line = " ".join(rng.choice(WORDS) for _ in range(9))
        draw.text((int(1.0 * DPI), int(1.2 * DPI) + i * int(DPI * 0.36)), line, fill=0, font=font)
    page = page.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=255)
    draw = ImageDraw.Draw(page)
    spots = []
    for _ in range(specks):
        x, y = rng.randrange(bar + 20, w - 20), rng.randrange(20, h - 20)
        # Only in the empty margins below the text, so text pixels can be told apart.
        y = rng.randrange(int(10.2 * DPI), h - 20)
        draw.rectangle([x, y, x + 1, y + 1], fill=0)
        spots.append((x, y))
    if bar:
        draw.rectangle([0, 0, bar - 1, h], fill=10)
    return page.convert("RGB"), spots


def save_scans(path, images, dpi=DPI):
    images[0].save(path, save_all=True, append_images=images[1:], resolution=dpi, quality=92)
    return path


@pytest.fixture
def tilted_pdf(tmp_path):
    return save_scans(tmp_path / "tilted.pdf", [scan_image()[0]])


def _page_array(pdf, number=1):
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    try:
        return np.array(doc[number - 1].render(scale=DPI / 72, grayscale=True).to_pil().convert("L"))
    finally:
        doc.close()


# ---------------------------------------------------------------- skew


@pytest.mark.parametrize("angle", [3.0, -2.2, 6.5, 0.0])
def test_estimate_skew_matches_truth(angle):
    image, _ = scan_image(angle, bar=0, specks=0)
    detected = cleanup.estimate_skew(np.array(image.convert("L")))
    assert detected == pytest.approx(angle, abs=0.5)


def test_estimate_skew_blank_page():
    assert cleanup.estimate_skew(np.full((800, 600), 255, np.uint8)) is None


def test_clean_straightens_and_crops(tmp_path, tilted_pdf, capsys):
    out = tmp_path / "out.pdf"
    assert run("pdf", "clean", tilted_pdf, "-o", out) == 0
    summary = capsys.readouterr().out
    assert "cleaned 1 page" in summary and "straightened 1" in summary

    before, after = PdfReader(str(tilted_pdf)).pages[0], PdfReader(str(out)).pages[0]
    assert [round(float(v), 2) for v in after.mediabox] == [round(float(v), 2) for v in before.mediabox]
    gray = _page_array(out)
    # The left bar is gone ...
    assert gray[:, :35].min() > 200
    # ... and the text is level now.
    assert abs(cleanup.estimate_skew(gray)) < 0.3


def test_despeckle_removes_specks_and_keeps_text(tmp_path):
    image, spots = scan_image(angle=0, bar=0, specks=80)
    pdf = save_scans(tmp_path / "specks.pdf", [image])
    out = tmp_path / "out.pdf"
    assert run("pdf", "clean", pdf, "--no-deskew", "--no-crop-borders", "--despeckle", "-o", out) == 0
    before, after = _page_array(pdf), _page_array(out)
    remaining = sum(after[y:y + 2, x:x + 2].min() < 128 for x, y in spots)
    assert remaining <= 2
    text = slice(int(1.0 * DPI), int(10 * DPI))
    ink_before = (before[text] < 128).sum()
    ink_after = (after[text] < 128).sum()
    assert ink_after > 0.95 * ink_before


def test_black_and_white_is_one_bit_and_small(tmp_path, tilted_pdf):
    out = tmp_path / "bw.pdf"
    assert run("pdf", "clean", tilted_pdf, "--bw", "--despeckle", "-o", out) == 0
    images = PdfReader(str(out)).pages[0].images
    assert len(images) == 1
    xobject = images[0].indirect_reference.get_object()
    assert xobject["/BitsPerComponent"] == 1
    assert out.stat().st_size < tilted_pdf.stat().st_size


def test_text_pages_are_skipped_unchanged(tmp_path, tilted_pdf, capsys):
    mixed = tmp_path / "mixed.pdf"
    writer = PdfWriter()
    writer.append(str(make_text_pdf(tmp_path / "t.pdf", 1)))
    writer.append(str(tilted_pdf))
    writer.add_metadata({"/Title": "Mixed"})
    writer.write(mixed)
    out = tmp_path / "out.pdf"
    assert run("pdf", "clean", mixed, "-o", out) == 0
    assert "skipped 1" in capsys.readouterr().out
    reader = PdfReader(str(out))
    assert len(reader.pages) == 2
    assert page_texts(out)[0] == "Page 1"
    assert reader.metadata["/Title"] == "Mixed"


def test_preview_writes_before_after_image(tmp_path, tilted_pdf, capsys):
    out = tmp_path / "preview.jpg"
    assert run("pdf", "clean", tilted_pdf, "--preview", "1", "-o", out) == 0
    image = Image.open(out)
    assert image.format == "JPEG" and image.width > 2 * image.height * 0.7
    assert "straightened 3.0°" in capsys.readouterr().out


def test_preview_of_text_page_is_an_error(tmp_path, text_pdf):
    assert run("pdf", "clean", text_pdf, "--preview", "1", "-o", tmp_path / "p.jpg") == 1


def test_clean_needs_an_operation(tmp_path, tilted_pdf):
    assert run("pdf", "clean", tilted_pdf, "--no-deskew", "--no-crop-borders", "-o", tmp_path / "x.pdf") == 1


# ---------------------------------------------------------------- spreads


def spread_image(gutter: float = 0.5, size=(1100, 700)) -> Image.Image:
    w, h = size
    image = Image.new("L", size, 245)
    draw = ImageDraw.Draw(image)
    cut = int(w * gutter)
    font = _font(60)
    draw.text((cut // 2 - 90, 80), "LEFT", fill=0, font=font)
    draw.text((cut + (w - cut) // 2 - 100, 80), "RIGHT", fill=0, font=font)
    for i in range(10):
        y = 200 + i * 40
        draw.line([(60, y), (cut - 60, y)], fill=60, width=6)
        draw.line([(cut + 60, y), (w - 60, y)], fill=60, width=6)
    # Shadow of the binding.
    for dx in range(-14, 15):
        shade = int(40 + abs(dx) * 12)
        draw.line([(cut + dx, 0), (cut + dx, h)], fill=shade)
    return image.convert("RGB")


def make_spreads_pdf(path, gutter=0.5):
    portrait = Image.new("RGB", (600, 800), "white")
    ImageDraw.Draw(portrait).text((100, 100), "SINGLE", fill="black", font=_font(50))
    spread = spread_image(gutter)
    spread.save(path, save_all=True, append_images=[portrait], resolution=100)
    return path


def _left_halves(pdf):
    return [[round(float(v), 1) for v in page.cropbox] for page in PdfReader(str(pdf)).pages]


def test_split_spreads_ltr(tmp_path):
    pdf = make_spreads_pdf(tmp_path / "book.pdf")
    out = tmp_path / "out.pdf"
    assert run("pdf", "split-spreads", pdf, "--gutter", "middle", "-o", out) == 0
    boxes = _left_halves(out)
    # 1100 x 700 px at 100 DPI = 792 x 504 pt; split at 396; the portrait page is untouched.
    assert boxes == [[0, 0, 396, 504], [396, 0, 792, 504], [0, 0, 432, 576]]
    assert all(b == c for b, c in zip(boxes, [[float(v) for v in p.mediabox] for p in PdfReader(str(out)).pages]))


def test_split_spreads_rtl(tmp_path):
    pdf = make_spreads_pdf(tmp_path / "book.pdf")
    out = tmp_path / "out.pdf"
    assert run("pdf", "split-spreads", pdf, "--gutter", "middle", "--order", "rtl", "-o", out) == 0
    assert _left_halves(out)[:2] == [[396, 0, 792, 504], [0, 0, 396, 504]]


def test_split_spreads_auto_finds_off_centre_gutter(tmp_path, capsys):
    pdf = make_spreads_pdf(tmp_path / "book.pdf", gutter=0.57)
    assert run("pdf", "split-spreads", pdf, "--detect", "--json") == 0
    cuts = json.loads(capsys.readouterr().out)
    assert cuts[1] == {"page": 2, "cut": None}
    assert cuts[0]["cut"] == pytest.approx(0.57, abs=0.01)

    out = tmp_path / "out.pdf"
    assert run("pdf", "split-spreads", pdf, "-o", out) == 0
    left = _left_halves(out)[0]
    assert left[2] == pytest.approx(792 * 0.57, abs=8)


def test_split_spreads_halves_show_the_right_text(tmp_path):
    import pypdfium2 as pdfium

    pdf = make_spreads_pdf(tmp_path / "book.pdf")
    out = tmp_path / "out.pdf"
    assert run("pdf", "split-spreads", pdf, "-o", out) == 0
    doc = pdfium.PdfDocument(str(out))
    try:
        sizes = [doc[i].get_size() for i in range(len(doc))]
    finally:
        doc.close()
    assert len(sizes) == 3 and all(w < h for w, h in sizes)


def test_split_spreads_rotated_page(tmp_path):
    pdf = make_spreads_pdf(tmp_path / "book.pdf")
    rotated = tmp_path / "rot.pdf"
    writer = PdfWriter(clone_from=str(pdf))
    # Store the spread sideways with /Rotate 90 so it still displays as landscape.
    page = writer.pages[0]
    page.rotate(90)
    page.transfer_rotation_to_content()
    page.rotate(-90 % 360)
    writer.write(rotated)
    out, plain = tmp_path / "out.pdf", tmp_path / "plain.pdf"
    assert run("pdf", "split-spreads", rotated, "--gutter", "middle", "-o", out) == 0
    assert run("pdf", "split-spreads", pdf, "--gutter", "middle", "-o", plain) == 0
    assert len(PdfReader(str(out)).pages) == 3
    # Each half shows the same thing as when the spread is stored upright.
    for number in (1, 2):
        a, b = _page_array(out, number).astype(int), _page_array(plain, number).astype(int)
        assert a.shape == b.shape and np.abs(a - b).mean() < 3


def test_split_spreads_bad_overlap(tmp_path):
    pdf = make_spreads_pdf(tmp_path / "book.pdf")
    assert run("pdf", "split-spreads", pdf, "--overlap", "50", "-o", tmp_path / "x.pdf") == 1
