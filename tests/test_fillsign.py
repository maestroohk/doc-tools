import json

import numpy as np
import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, NumberObject, RectangleObject

from conftest import page_texts, run


def blank_pdf(path, pages=1, rotate=0, mediabox=None, cropbox=None):
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(612, 792)
        if mediabox:
            page.mediabox = RectangleObject(mediabox)
        if cropbox:
            page[NameObject("/CropBox")] = RectangleObject(cropbox)
        if rotate:
            page[NameObject("/Rotate")] = NumberObject(rotate)
    writer.write(path)
    return path


def place(tmp_path, source, items, name="out.pdf"):
    items_path = tmp_path / f"{name}.json"
    items_path.write_text(json.dumps(items), encoding="utf-8")
    out = tmp_path / name
    code = run("pdf", "place", source, "--items", items_path, "-o", out)
    return code, out


def render(path, index=0, scale=1.0) -> np.ndarray:
    """Page as displayed (rotation and crop box applied), grayscale."""
    document = pdfium.PdfDocument(str(path))
    try:
        return np.asarray(document[index].render(scale=scale).to_pil().convert("L"))
    finally:
        document.close()


def dark_box(pixels: np.ndarray):
    """(x0, y0, x1, y1) of dark pixels as fractions of the rendered page, top-left origin."""
    ys, xs = np.nonzero(pixels < 128)
    assert len(xs), "nothing was drawn"
    h, w = pixels.shape
    return xs.min() / w, ys.min() / h, (xs.max() + 1) / w, (ys.max() + 1) / h


def inside(found, expected, slack=0.02):
    return (found[0] >= expected[0] - slack and found[1] >= expected[1] - slack
            and found[2] <= expected[2] + slack and found[3] <= expected[3] + slack)


TEXT = {"page": 1, "type": "text", "x": 0.2, "y": 0.3, "w": 0.3, "h": 0.05, "text": "Signed here", "size": 18}


@pytest.mark.parametrize("variant", ["plain", "rotated", "offset"])
def test_text_lands_where_placed(tmp_path, variant):
    options = {
        "plain": {},
        "rotated": {"rotate": 90},
        "offset": {"mediabox": [-100, -50, 612, 792], "cropbox": [50, 100, 500, 750]},
    }[variant]
    source = blank_pdf(tmp_path / "in.pdf", **options)
    code, out = place(tmp_path, source, [TEXT])
    assert code == 0
    assert "Signed here" in page_texts(out)[0]
    pixels = render(out)
    if variant == "rotated":
        assert pixels.shape[1] > pixels.shape[0]  # displayed landscape
    x0, y0, x1, y1 = dark_box(pixels)
    h, w = pixels.shape
    # Text starts at the left edge of the box and its letters sit just under the box top.
    assert abs(x0 - 0.2) < 0.01
    assert 0.3 <= y0 < 0.3 + 18 / h
    assert y1 < 0.3 + 1.3 * 18 / h
    assert x1 < 0.2 + 0.3 * 612 / w  # well within the page width


def test_text_options_and_multiline(tmp_path):
    source = blank_pdf(tmp_path / "in.pdf")
    items = [{**TEXT, "text": "First line\nSecond line", "font": "times-bold", "color": "#ff0000"}]
    code, out = place(tmp_path, source, items)
    assert code == 0
    text = page_texts(out)[0]
    assert "First line" in text and "Second line" in text
    fonts = PdfReader(str(out)).pages[0]["/Resources"]["/Font"]
    assert any(f.get_object()["/BaseFont"] == "/Times-Bold" for f in fonts.values())
    rgb = np.asarray(pdfium.PdfDocument(str(out))[0].render().to_pil().convert("RGB")).astype(int)
    red = (rgb[..., 0] > 200) & (rgb[..., 1] < 80) & (rgb[..., 2] < 80)
    assert red.sum() > 50
    # Two lines: ink spans about two line heights.
    x0, y0, x1, y1 = dark_box(render(out))
    assert (y1 - y0) * 792 > 1.5 * 18


@pytest.mark.parametrize("kind", ["check", "cross"])
def test_marks_draw_in_their_box(tmp_path, kind):
    source = blank_pdf(tmp_path / "in.pdf", rotate=270)
    box = {"page": 1, "type": kind, "x": 0.6, "y": 0.1, "w": 0.06, "h": 0.06}
    code, out = place(tmp_path, source, [box])
    assert code == 0
    found = dark_box(render(out))
    assert inside(found, (0.6, 0.1, 0.66, 0.16), slack=0.005)
    assert (found[2] - found[0]) > 0.03 and (found[3] - found[1]) > 0.03


def test_line_draws_from_point_to_point(tmp_path):
    source = blank_pdf(tmp_path / "in.pdf")
    line = {"page": 1, "type": "line", "x": 0.1, "y": 0.5, "w": 0.6, "h": 0, "width": 2}
    code, out = place(tmp_path, source, [line])
    assert code == 0
    x0, y0, x1, y1 = dark_box(render(out))
    assert abs(x0 - 0.1) < 0.01 and abs(x1 - 0.7) < 0.01
    assert abs(y0 - 0.5) < 0.01 and y1 - y0 < 0.01


def signature_png(path):
    image = Image.new("RGBA", (200, 80), (0, 0, 0, 0))
    for x in range(20, 180):
        for y in range(35, 45):
            image.putpixel((x, y), (10, 10, 60, 255))
    image.save(path)
    return path


def test_transparent_signature_keeps_smask_and_is_embedded_once(tmp_path):
    source = blank_pdf(tmp_path / "in.pdf", pages=2)
    sig = signature_png(tmp_path / "sig.png")
    items = [
        {"page": 1, "type": "image", "x": 0.5, "y": 0.8, "w": 0.3, "h": 0.12, "path": str(sig)},
        {"page": 2, "type": "image", "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.12, "path": "sig.png"},  # relative to items.json
        {"page": 2, "type": "image", "x": 0.5, "y": 0.5, "w": 0.3, "h": 0.12, "path": str(sig)},
    ]
    code, out = place(tmp_path, source, items)
    assert code == 0
    reader = PdfReader(str(out))
    refs = set()
    for page in reader.pages:
        for ref in page["/Resources"]["/XObject"].values():
            refs.add(ref.idnum)
            assert "/SMask" in ref.get_object()
    assert len(refs) == 1
    # The page shows through the transparent parts: only the stroke is dark.
    pixels = render(out, 0)
    found = dark_box(pixels)
    assert inside(found, (0.5, 0.8, 0.8, 0.92), slack=0.005)
    assert (pixels < 128).mean() < 0.05


def test_summary(tmp_path, capsys):
    source = blank_pdf(tmp_path / "in.pdf", pages=3)
    items = [TEXT, {**TEXT, "y": 0.6}, {**TEXT, "page": 3}]
    code, out = place(tmp_path, source, items)
    assert code == 0
    assert "(placed 3 items on 2 pages)" in capsys.readouterr().out
    assert len(PdfReader(str(out)).pages) == 3
    assert not PdfReader(str(out)).pages[0].get("/Annots")


@pytest.mark.parametrize("item, message", [
    ({**TEXT, "page": 4}, "Item 2: page must be"),
    ({**TEXT, "type": "stamp"}, "Item 2: type must be"),
    ({**TEXT, "x": 1.4}, "Item 2: 'x' must be between"),
    ({**TEXT, "y": -0.3}, "Item 2: 'y' must be between"),
    ({"page": 1, "type": "check", "x": 0.9, "y": 0.1, "w": 0.3, "h": 0.1}, "Item 2: the box runs off the page"),
    ({**TEXT, "text": "Привет"}, "Item 2: The character"),
    ({**TEXT, "color": "red"}, "Item 2: Colour must"),
    ({"page": 1, "type": "image", "x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1, "path": "missing.png"}, "Item 2: image not found"),
])
def test_validation_errors_name_the_item(tmp_path, capsys, item, message):
    source = blank_pdf(tmp_path / "in.pdf", pages=3)
    code, out = place(tmp_path, source, [TEXT, item])
    assert code != 0
    assert message in capsys.readouterr().err
    assert not out.exists()


def test_bad_json(tmp_path, capsys):
    source = blank_pdf(tmp_path / "in.pdf")
    items = tmp_path / "items.json"
    items.write_text("{not json", encoding="utf-8")
    assert run("pdf", "place", source, "--items", items, "-o", tmp_path / "out.pdf") != 0
    assert "not valid JSON" in capsys.readouterr().err


def test_signature_image_has_alpha(tmp_path):
    out = tmp_path / "sig.png"
    assert run("pdf", "signature-image", "--text", "Jane Doe", "--style", "2", "-o", out) == 0
    image = Image.open(out)
    assert image.mode == "RGBA"
    alpha = np.asarray(image.getchannel("A"))
    assert alpha.min() == 0 and alpha.max() == 255
    # Trimmed to the ink: wider than tall, with ink near every edge.
    assert image.width > image.height
    assert alpha[:, :12].max() > 0 and alpha[:, -12:].max() > 0
    assert run("pdf", "signature-image", "--text", "Jane Doe", "-o", out) != 0  # no overwrite without --force
