"""Fix phone scans: realistic phone photos of pages are drawn on the fly (page on a wooden table, at an angle,
with a shadow, sometimes shaken) and the detected outline, flattened result and page sizes are checked."""

import functools
import json
import random

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader

from conftest import _font, run
from doctools.pdf import cleanup, phonescan

cv2 = pytest.importorskip("cv2")

WORDS = "the quick brown fox jumps over a lazy dog while phones click and paper curls at the corners".split()
A4 = (595.28, 841.89)


def page_image(aspect: float = 210 / 297, width: int = 1240, seed: int = 1) -> Image.Image:
    """A slightly off-white page with lines of text and a heading; `aspect` is width / height."""
    rng = random.Random(seed)
    w, h = width, int(round(width / aspect))
    page = Image.new("RGB", (w, h), (246, 244, 238))
    draw = ImageDraw.Draw(page)
    margin = int(w * 0.09)
    draw.text((margin, int(h * 0.06)), "Monthly report", fill=(20, 20, 20), font=_font(int(w * 0.045)))
    font = _font(int(w * 0.022))
    step = int(w * 0.036)
    y = int(h * 0.14)
    while y < h * 0.9:
        line = " ".join(rng.choice(WORDS) for _ in range(9))
        draw.text((margin, y), line, fill=(25, 25, 30), font=font)
        y += step
    return page


def wood(size: tuple[int, int], seed: int = 2) -> np.ndarray:
    """A brown, grainy table top (RGB array)."""
    rng = np.random.default_rng(seed)
    w, h = size
    grain = rng.normal(0, 1, (h // 8 + 1, w // 64 + 1)).astype(np.float32)
    grain = cv2.resize(grain, (w, h), interpolation=cv2.INTER_CUBIC)
    fine = cv2.GaussianBlur(rng.normal(0, 1, (h, w)).astype(np.float32), (0, 0), 1.5)
    tone = 1 + 0.12 * grain + 0.05 * fine
    base = np.array([120, 84, 52], np.float32)
    return np.clip(tone[..., None] * base, 0, 255).astype(np.uint8)


def phone_photo(
    corners, photo_size=(2000, 2600), aspect=210 / 297, shadow=0.35, blur=0.0, seed=1, page=None,
) -> Image.Image:
    """The page warped onto the table at `corners` (fractions, TL TR BR BL), with a shadow and optional shake."""
    w, h = photo_size
    page = np.array(page if page is not None else page_image(aspect, seed=seed))
    ph, pw = page.shape[:2]
    dst = np.float32([[x * w, y * h] for x, y in corners])
    src = np.float32([[0, 0], [pw - 1, 0], [pw - 1, ph - 1], [0, ph - 1]])
    matrix = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(page, matrix, (w, h), flags=cv2.INTER_LINEAR)
    mask = cv2.warpPerspective(np.full((ph, pw), 255, np.uint8), matrix, (w, h))
    mask = cv2.GaussianBlur(mask, (0, 0), 1.0).astype(np.float32)[..., None] / 255
    photo = warped * mask + wood((w, h), seed) * (1 - mask)
    # A soft shadow from the phone/hand across one side, and darker corners (vignetting).
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    light = 1 - shadow * np.clip((xx / w + yy / h - 0.9) / 1.1, 0, 1)
    light *= 1 - 0.15 * (((xx / w - 0.5) ** 2 + (yy / h - 0.5) ** 2) / 0.5)
    photo = photo * light[..., None]
    rng = np.random.default_rng(seed)
    photo = photo + rng.normal(0, 3, photo.shape)
    photo = np.clip(photo, 0, 255).astype(np.uint8)
    if blur:
        photo = cv2.GaussianBlur(photo, (0, 0), blur)
    return Image.fromarray(photo)


def projected(aspect=210 / 297, photo_size=(2000, 2600), tilt=20.0, turn=8.0, roll=3.0, fill=0.62):
    """Corners (fractions) of a real `aspect` rectangle photographed by a phone camera.

    The sheet lies in a plane tilted `tilt` degrees away from the camera about the horizontal axis, `turn` degrees
    about the vertical axis and `roll` degrees in the image plane; focal length about one photo diagonal.
    """
    w, h = photo_size
    focal = 0.9 * float(np.hypot(w, h))
    pw, ph = aspect, 1.0
    corners3d = np.array([[-pw / 2, -ph / 2, 0], [pw / 2, -ph / 2, 0], [pw / 2, ph / 2, 0], [-pw / 2, ph / 2, 0]])
    rx, ry, rz = np.radians([tilt, turn, roll])
    rot_x = np.array([[1, 0, 0], [0, np.cos(rx), -np.sin(rx)], [0, np.sin(rx), np.cos(rx)]])
    rot_y = np.array([[np.cos(ry), 0, np.sin(ry)], [0, 1, 0], [-np.sin(ry), 0, np.cos(ry)]])
    rot_z = np.array([[np.cos(rz), -np.sin(rz), 0], [np.sin(rz), np.cos(rz), 0], [0, 0, 1]])
    points = corners3d @ (rot_z @ rot_y @ rot_x).T
    # Distance so the sheet's height takes up about `fill` of the photo height.
    distance = focal * ph / (fill * h)
    points[:, 2] += distance
    xs = focal * points[:, 0] / points[:, 2] + w / 2
    ys = focal * points[:, 1] / points[:, 2] + h / 2
    return [(float(x / w), float(y / h)) for x, y in zip(xs, ys)]


TRAPEZOID = projected(tilt=28, turn=-10, roll=4)
PHOTOS = [
    # (photo size, aspect, camera angles, blur)
    ((2000, 2400), 0.86, dict(tilt=15, turn=12, roll=-5, fill=0.55), 0.0),   # page 1: an odd shape
    ((2000, 2600), 210 / 297, dict(tilt=28, turn=-10, roll=4), 0.0),
    ((2400, 3200), 210 / 297, dict(tilt=-12, turn=6, roll=2, fill=0.72), 4.0),  # shaken
    ((1800, 2400), 210 / 297, dict(tilt=22, turn=15, roll=-7, fill=0.6), 0.0),
]


@functools.lru_cache(maxsize=None)
def _photo(index: int) -> tuple[Image.Image, list]:
    size, aspect, angles, blur = PHOTOS[index]
    corners = projected(aspect, size, **angles)
    return phone_photo(corners, size, aspect, blur=blur, seed=index + 1), corners


def photo(index: int) -> tuple[Image.Image, list]:
    """Photo `index` of PHOTOS (a fresh copy) and the true page corners as fractions."""
    image, corners = _photo(index)
    return image.copy(), list(corners)


def save_photos(tmp_path, indexes=range(len(PHOTOS))) -> list:
    paths = []
    for i in indexes:
        image, _ = photo(i)
        path = tmp_path / f"photo{i + 1}.jpg"
        image.save(path, quality=88)
        paths.append(path)
    return paths


def photos_pdf(tmp_path, indexes=range(len(PHOTOS))):
    images = [photo(i)[0] for i in indexes]
    path = tmp_path / "photos.pdf"
    images[0].save(path, save_all=True, append_images=images[1:], resolution=200, quality=88)
    return path


def render(pdf, number=1, dpi=100):
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    try:
        return np.array(doc[number - 1].render(scale=dpi / 72, grayscale=True).to_pil().convert("L"))
    finally:
        doc.close()


def sizes(pdf):
    return [(round(float(p.mediabox.width), 2), round(float(p.mediabox.height), 2)) for p in PdfReader(str(pdf)).pages]


def report(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


@pytest.fixture(scope="module")
def fixed_pdf(tmp_path_factory):
    """All four photos as one PDF of photos, fixed with the defaults; returns (input, output, report)."""
    tmp = tmp_path_factory.mktemp("phone")
    source = photos_pdf(tmp)
    out = tmp / "fixed.pdf"
    assert run("pdf", "phone-scan", source, "-o", out, "--json-report") == 0
    return source, out


# ---------------------------------------------------------------- finding the page


@pytest.mark.parametrize("index", range(len(PHOTOS)))
def test_corners_found_close_to_truth(index):
    image, truth = photo(index)
    detection = phonescan.find_page(np.array(image))
    assert detection.found
    for found, expected in zip(detection.fractions(), truth):
        assert found == pytest.approx(expected, abs=0.02)
    # The page's real proportions are recovered despite the angle.
    w, h = detection.shape()
    assert w / h == pytest.approx(PHOTOS[index][1], rel=0.03)


def test_rough_torn_edges_still_found():
    image, truth = photo(1)
    draw = ImageDraw.Draw(image)
    rng = random.Random(4)
    w, h = image.size
    # Bite small dark notches out of the top edge and cut off one corner.
    (x0, y0), (x1, y1) = [(x * w, y * h) for x, y in truth[:2]]
    for _ in range(12):
        t = rng.uniform(0.15, 0.85)
        x, y = x0 + t * (x1 - x0), y0 + t * (y1 - y0)
        draw.ellipse([x - 9, y - 9, x + 9, y + 12], fill=(110, 78, 50))
    bx, by = truth[2][0] * w, truth[2][1] * h
    draw.polygon([(bx - 60, by + 5), (bx + 5, by - 60), (bx + 20, by + 20)], fill=(115, 80, 50))
    detection = phonescan.find_page(np.array(image))
    assert detection.found
    for found, expected in zip(detection.fractions(), truth):
        assert found == pytest.approx(expected, abs=0.02)


def test_no_page_found_keeps_whole_photo(tmp_path, capsys):
    path = tmp_path / "table.jpg"
    Image.fromarray(wood((1600, 2000))).save(path, quality=88)
    detection = phonescan.find_page(np.array(Image.open(path)))
    assert not detection.found and "kept the whole photo" in detection.note

    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", path, "-o", out, "--json-report") == 0
    page = report(capsys)["pages"][0]
    assert page["page_found"] is False and page["corners"] is None and page["perspective_corrected"] is False
    assert "kept the whole photo" in page["note"]
    assert run("pdf", "phone-scan", path, "-o", out, "--force") == 0
    assert "page edges not found on page 1" in capsys.readouterr().out


def test_page_filling_the_photo_is_kept(tmp_path):
    image = page_image(width=1500)
    detection = phonescan.find_page(np.array(image))
    assert not detection.found


def test_order_corners():
    shuffled = [(90, 95), (10, 5), (5, 92), (95, 8)]
    assert phonescan.order_corners(shuffled) == [(10, 5), (95, 8), (90, 95), (5, 92)]


# ---------------------------------------------------------------- the fixed PDF


def test_fixed_pdf_report(fixed_pdf, capsys):
    source, out = fixed_pdf
    assert run("pdf", "phone-scan", source, "-o", out, "--force", "--json-report") == 0
    data = report(capsys)
    pages = data["pages"]
    assert [p["page"] for p in pages] == [1, 2, 3, 4]
    assert all(p["page_found"] and p["perspective_corrected"] for p in pages)
    for page, index in zip(pages, range(len(PHOTOS))):
        _, truth = photo(index)
        assert np.abs(np.array(page["corners"]) - np.array(truth)).max() < 0.02
    # Only the shaken photo is flagged.
    assert [p["blurry"] for p in pages] == [False, False, True, False]
    assert pages[2]["sharpness"] < phonescan.BLURRY_BELOW < min(pages[i]["sharpness"] for i in (0, 1, 3))
    assert all(p["output_size"]["name"] == "A4" for p in pages)


def test_all_pages_the_same_standard_size_despite_odd_first_page(fixed_pdf):
    _, out = fixed_pdf
    # Page 1 has a squarer shape, but the median of the pages is A4, so every page is A4.
    assert sizes(out) == [A4] * 4


def test_summary_line(tmp_path, capsys):
    source = photos_pdf(tmp_path)
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", source, "-o", out) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == f"Saved {out} (fixed 4 pages; flattened 4; all pages A4; 1 blurry: page 3)"
    assert "Step 8 of 8" in captured.err


@pytest.mark.parametrize("number", [2, 4])
def test_output_is_flat_straight_and_background_free(fixed_pdf, number):
    _, out = fixed_pdf
    gray = render(out, number)
    h, w = gray.shape
    # The text lines are level ...
    assert abs(cleanup.estimate_skew(gray)) < 0.3
    # ... the wooden table is gone: the outer edges are paper white ...
    band = max(3, int(min(h, w) * 0.03))
    edges = np.concatenate([gray[:band].ravel(), gray[-band:].ravel(), gray[:, :band].ravel(), gray[:, -band:].ravel()])
    assert edges.mean() > 245 and (edges < 160).mean() < 0.002
    # ... and the shadow is evened out: paper is about as white in the shaded corner as in the lit one.
    paper = gray > 128
    lit = gray[: h // 3, : w // 3][paper[: h // 3, : w // 3]]
    shaded = gray[-h // 3:, -w // 3:][paper[-h // 3:, -w // 3:]]
    assert abs(float(np.median(lit)) - float(np.median(shaded))) < 8


def test_text_fills_the_page_like_the_original(fixed_pdf):
    """After flattening, the heading sits near the top-left like on the original sheet."""
    _, out = fixed_pdf
    gray = render(out, 2)
    h, w = gray.shape
    rows = np.nonzero((gray < 128).sum(axis=1) > 3)[0]
    cols = np.nonzero((gray < 128).sum(axis=0) > 3)[0]
    assert rows[0] / h == pytest.approx(0.06, abs=0.025)
    assert cols[0] / w == pytest.approx(0.09, abs=0.025)


def test_forced_size_and_margin(tmp_path):
    paths = save_photos(tmp_path, [1, 3])
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", *paths, "--size", "letter", "--margin", "10", "-o", out) == 0
    assert sizes(out) == [(612.0, 792.0)] * 2
    gray = render(out, 1)
    margin = int(10 / 25.4 * 100) - 2
    assert gray[:margin].min() == 255 and gray[:, :margin].min() == 255


def test_landscape_page_turns_the_page(tmp_path, capsys):
    image, _ = photo(1)
    path = tmp_path / "wide.jpg"
    landscape = page_image(aspect=297 / 210, width=1600)
    corners = projected(297 / 210, (2600, 2000), tilt=15, turn=5, roll=2, fill=0.5)
    phone_photo(corners, (2600, 2000), 297 / 210, page=landscape).save(path, quality=88)
    portrait = tmp_path / "tall.jpg"
    image.save(portrait, quality=88)
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", portrait, path, "-o", out) == 0
    assert sizes(out) == [A4, (A4[1], A4[0])]


def test_size_first_uses_page_one_shape(tmp_path):
    paths = save_photos(tmp_path, [0, 1])
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", *paths, "--size", "first", "-o", out) == 0
    (w1, h1), (w2, h2) = sizes(out)
    assert (w1, h1) == (w2, h2)
    assert w1 / h1 == pytest.approx(0.86, rel=0.03)


def test_choose_size_is_robust_to_one_outlier():
    shapes = [(1000, 1000), (707, 1000), (700, 990), (1414, 1000)]
    assert phonescan.choose_size("auto", shapes).name == "A4"
    assert phonescan.choose_size("auto", [(773, 1000), (770, 1000), (707, 1000)]).name == "Letter"
    assert phonescan.choose_size("auto", [(600, 1000)]).name == "Legal"


# ---------------------------------------------------------------- modes and options


def test_black_and_white_is_one_bit(tmp_path):
    paths = save_photos(tmp_path, [1])
    out = tmp_path / "bw.pdf"
    assert run("pdf", "phone-scan", *paths, "--mode", "bw", "-o", out) == 0
    xobject = PdfReader(str(out)).pages[0].images[0].indirect_reference.get_object()
    assert xobject["/BitsPerComponent"] == 1 and xobject["/Filter"] == "/FlateDecode"


@pytest.mark.parametrize("mode, colour", [("gray", "/DeviceGray"), ("color", "/DeviceRGB")])
def test_gray_and_colour_modes(tmp_path, mode, colour):
    paths = save_photos(tmp_path, [1])
    out = tmp_path / f"{mode}.pdf"
    assert run("pdf", "phone-scan", *paths, "--mode", mode, "-o", out) == 0
    xobject = PdfReader(str(out)).pages[0].images[0].indirect_reference.get_object()
    assert xobject["/ColorSpace"] == colour and xobject["/Filter"] == "/DCTDecode"


def test_no_perspective_keeps_the_whole_photo(tmp_path, capsys):
    paths = save_photos(tmp_path, [1])
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", *paths, "--no-perspective", "-o", out, "--json-report") == 0
    page = report(capsys)["pages"][0]
    assert page["perspective_corrected"] is False and page["corners"] is None
    # The whole 2000 x 2600 photo is the page now, so its shape picks Letter.
    assert sizes(out) == [(612.0, 792.0)]
    # Without enhancing, the brown table is plainly still there along the edges.
    assert run("pdf", "phone-scan", *paths, "--no-perspective", "--no-enhance", "-o", out, "--force") == 0
    gray = render(out)
    h = gray.shape[0]
    assert (gray[h // 4: 3 * h // 4, :10] < 200).mean() > 0.5


def test_no_enhance_leaves_the_shadow(tmp_path):
    paths = save_photos(tmp_path, [1])
    plain, enhanced = tmp_path / "plain.pdf", tmp_path / "enh.pdf"
    assert run("pdf", "phone-scan", *paths, "--no-enhance", "-o", plain) == 0
    assert run("pdf", "phone-scan", *paths, "-o", enhanced) == 0
    a, b = render(plain), render(enhanced)
    h, w = a.shape
    corner = (slice(-h // 4, None), slice(-w // 4, None))
    assert np.median(a[corner]) < np.median(b[corner]) - 20


def test_pages_option(tmp_path, capsys):
    source = photos_pdf(tmp_path)
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", source, "--pages", "2-3", "--size", "a4", "-o", out, "--json-report") == 0
    assert [p["page"] for p in report(capsys)["pages"]] == [2, 3]
    assert len(PdfReader(str(out)).pages) == 2


# ---------------------------------------------------------------- image inputs


def test_image_with_exif_rotation(tmp_path, capsys):
    image, truth = photo(1)
    # Store the photo sideways, as phones do, with EXIF orientation 6 ("turn 90° clockwise to view").
    stored = image.transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif()
    exif[0x0112] = 6
    path = tmp_path / "sideways.jpg"
    stored.save(path, quality=88, exif=exif.tobytes())
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", path, "-o", out, "--json-report") == 0
    page = report(capsys)["pages"][0]
    assert np.abs(np.array(page["corners"]) - np.array(truth)).max() < 0.02
    assert sizes(out) == [A4]
    assert abs(cleanup.estimate_skew(render(out))) < 0.3


def test_png_with_transparency(tmp_path):
    image, _ = photo(3)
    path = tmp_path / "photo.png"
    image.convert("RGBA").save(path)
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", path, "-o", out) == 0
    assert sizes(out) == [A4]


# ---------------------------------------------------------------- preview


def test_preview_writes_before_after_jpeg(tmp_path, capsys):
    paths = save_photos(tmp_path, [0, 1])
    out = tmp_path / "preview.jpg"
    assert run("pdf", "phone-scan", *paths, "--preview", "2", "-o", out) == 0
    assert capsys.readouterr().out.strip() == f"Saved {out} (page 2: flattened)"
    image = Image.open(out)
    assert image.format == "JPEG"
    w, h = image.size
    assert w > 1.2 * h  # photo on the left, A4 page on the right
    # The outline is drawn in blue on the "before" side.
    pixels = np.array(image.convert("RGB")).astype(int)
    blue = (pixels[..., 2] > 180) & (pixels[..., 0] < 90) & (pixels[..., 1] < 140)
    assert blue[:, : w // 2].sum() > 500


def test_preview_of_blurry_page(tmp_path, capsys):
    source = photos_pdf(tmp_path)
    out = tmp_path / "p.jpg"
    assert run("pdf", "phone-scan", source, "--preview", "3", "-o", out) == 0
    assert "blurry: retake if possible" in capsys.readouterr().out


# ---------------------------------------------------------------- errors


def test_errors(tmp_path, capsys):
    paths = save_photos(tmp_path, [1])
    pdf = photos_pdf(tmp_path, [1])
    text = tmp_path / "notes.txt"
    text.write_text("hello", encoding="utf-8")
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not a jpeg")
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", pdf, *paths, "-o", out) == 1
    assert "not both" in capsys.readouterr().err
    assert run("pdf", "phone-scan", text, "-o", out) == 1
    assert "Not a PDF or a supported image" in capsys.readouterr().err
    assert run("pdf", "phone-scan", broken, "-o", out) == 1
    assert "Could not read broken.jpg" in capsys.readouterr().err
    assert run("pdf", "phone-scan", tmp_path / "missing.jpg", "-o", out) == 1
    assert run("pdf", "phone-scan", *paths, "--margin", "80", "-o", out) == 1
    assert run("pdf", "phone-scan", pdf, "--preview", "5", "-o", tmp_path / "p.jpg") == 1
    assert "outside 1-1" in capsys.readouterr().err
    assert run("pdf", "phone-scan", pdf, "--pages", "3", "-o", out) == 1
    assert not out.exists()


def test_refuses_to_overwrite(tmp_path, capsys):
    paths = save_photos(tmp_path, [1])
    out = tmp_path / "out.pdf"
    out.write_bytes(b"keep")
    assert run("pdf", "phone-scan", *paths, "-o", out) == 1
    assert "already exists" in capsys.readouterr().err
    assert out.read_bytes() == b"keep"


def test_encrypted_pdf_needs_password(tmp_path, capsys):
    pdf = photos_pdf(tmp_path, [1])
    locked = tmp_path / "locked.pdf"
    assert run("pdf", "protect", pdf, "pw", "-o", locked) == 0
    out = tmp_path / "out.pdf"
    assert run("pdf", "phone-scan", locked, "-o", out) == 1
    assert "password" in capsys.readouterr().err
    assert run("pdf", "phone-scan", locked, "-p", "pw", "-o", out) == 0


def test_missing_opencv_points_at_the_extra(monkeypatch, tmp_path, capsys):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "cv2":
            raise ImportError("no cv2")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    paths = save_photos(tmp_path, [1])
    assert run("pdf", "phone-scan", *paths, "-o", tmp_path / "out.pdf") == 1
    assert "pip install -e .[scans]" in capsys.readouterr().err
