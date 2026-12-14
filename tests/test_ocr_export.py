import io
import json
import posixpath
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from conftest import make_text_pdf, run
from doctools.errors import DocToolsError
from doctools.pdf import ocr
from doctools.pdf import ocr_export as ox

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DPI = 200


def _has_tesseract() -> bool:
    try:
        ocr.find_tesseract()
        return True
    except DocToolsError:
        return False


needs_tesseract = pytest.mark.skipif(not _has_tesseract(), reason="Tesseract is not installed")


def _font_file() -> str | None:
    for name in ("arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            ImageFont.truetype(name, 10)
            return name
        except OSError:
            continue
    return None


FONT = _font_file()
needs_font = pytest.mark.skipif(FONT is None, reason="No TrueType font (Arial, DejaVu or Liberation) found")


def font(points: float):
    return ImageFont.truetype(FONT, round(points * DPI / 72))


def blank_page():
    image = Image.new("RGB", (int(8.5 * DPI), 11 * DPI), "white")
    return image, ImageDraw.Draw(image)


def px(inches: float) -> int:
    return round(inches * DPI)


def structured_page(number: int = 7, header: bool = False) -> Image.Image:
    """Title, heading, two paragraphs (one word hyphenated across lines), a bullet and a numbered list."""
    image, draw = blank_page()
    body = font(13)
    pitch = px(0.25)
    if header:
        draw.text((px(1), px(0.4)), "Acme Quarterly Review", font=font(9), fill="black")
    y = px(1)
    draw.text((px(1), y), "Annual Report", font=font(30), fill="black")
    y += px(0.75)
    draw.text((px(1), y), "Background", font=font(19), fill="black")
    y += px(0.45)
    for line in ["The committee met in the spring to review the results of the pro-",
                 "gramme and to agree the plans for the coming year. Members",
                 "discussed the budget at length."]:
        draw.text((px(1), y), line, font=body, fill="black")
        y += pitch
    y += px(0.2)
    for line in ["A second paragraph follows here with some more words to read.", "It ends on this line."]:
        draw.text((px(1), y), line, font=body, fill="black")
        y += pitch
    y += px(0.2)
    for item in ["Apples and pears", "Oranges from Spain", "Fresh bread daily"]:
        draw.text((px(1.1), y), "•", font=body, fill="black")
        draw.text((px(1.35), y), item, font=body, fill="black")
        y += pitch
    y += px(0.2)
    for index, item in enumerate(["Open the box", "Remove the cover", "Connect the cable"], start=1):
        draw.text((px(1.1), y), f"{index}.", font=body, fill="black")
        draw.text((px(1.35), y), item, font=body, fill="black")
        y += pitch
    draw.text((px(4.2), px(10.3)), str(number), font=font(11), fill="black")
    return image


def two_column_page() -> Image.Image:
    image, draw = blank_page()
    body = font(12)
    draw.text((px(1), px(0.9)), "Two Columns", font=font(26), fill="black")
    left = ["Left column starts here", "with words that keep on", "going down the page in", "a narrow column of text."]
    right = ["Right column follows on", "after the left one ends", "and should be read last", "by anyone reading it."]
    for index, (a, b) in enumerate(zip(left, right)):
        y = px(1.8) + index * px(0.24)
        draw.text((px(1), y), a, font=body, fill="black")
        draw.text((px(4.6), y), b, font=body, fill="black")
    return image


def picture_page() -> Image.Image:
    image, draw = blank_page()
    body = font(13)
    draw.text((px(1), px(1)), "Text above the picture goes here.", font=body, fill="black")
    for i in range(0, px(3), 6):
        draw.line((px(1.5) + i, px(1.8), px(1.5) + i // 2, px(4.2)), fill=(i % 255, 80, 160), width=3)
    draw.ellipse((px(3.5), px(2.2), px(5.8), px(4.2)), fill=(30, 120, 60))
    draw.text((px(1), px(5)), "Text below the picture goes here.", font=body, fill="black")
    return image


def save_png(image: Image.Image, path: Path) -> Path:
    image.save(path, dpi=(DPI, DPI))
    return path


def save_pdf(images: list[Image.Image], path: Path) -> Path:
    images[0].save(path, save_all=True, append_images=images[1:], resolution=DPI)
    return path


def docx_paragraphs(path: Path) -> list[tuple[str | None, str]]:
    with zipfile.ZipFile(path) as package:
        root = ET.fromstring(package.read("word/document.xml"))
    out = []
    for p in root.iter(f"{W_NS}p"):
        style = p.find(f"{W_NS}pPr/{W_NS}pStyle")
        text = "".join(t.text or "" for t in p.iter(f"{W_NS}t"))
        out.append((style.get(f"{W_NS}val") if style is not None else None, text))
    return out


def assert_valid_docx(path: Path) -> None:
    """Parts present, every XML part well formed, content types and relationships resolve."""
    with zipfile.ZipFile(path) as package:
        names = set(package.namelist())
        for required in ("[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml",
                         "word/_rels/document.xml.rels", "docProps/core.xml"):
            assert required in names, required
        trees = {name: ET.fromstring(package.read(name)) for name in names if name.endswith((".xml", ".rels"))}
        types = trees["[Content_Types].xml"]
        ct = "{http://schemas.openxmlformats.org/package/2006/content-types}"
        overrides = {o.get("PartName").lstrip("/") for o in types.iter(f"{ct}Override")}
        defaults = {d.get("Extension") for d in types.iter(f"{ct}Default")}
        for name in names:
            assert name in overrides or name.rsplit(".", 1)[-1] in defaults, f"no content type for {name}"
        assert overrides <= names
        rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
        ids = set()
        for rels_name in [n for n in names if n.endswith(".rels")]:
            base = posixpath.dirname(posixpath.dirname(rels_name))
            for rel in trees[rels_name].iter(f"{rel_ns}Relationship"):
                target = posixpath.normpath(posixpath.join(base, rel.get("Target")))
                assert target in names, f"{rels_name} points to missing {target}"
                if rels_name == "word/_rels/document.xml.rels":
                    ids.add(rel.get("Id"))
        r_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
        for element in trees["word/document.xml"].iter():
            for key, value in element.attrib.items():
                if key.startswith(r_ns):
                    assert value in ids, f"document uses unknown relationship {value}"
        styles = {s.get(f"{W_NS}styleId") for s in trees["word/styles.xml"].iter(f"{W_NS}style")}
        for p_style in trees["word/document.xml"].iter(f"{W_NS}pStyle"):
            assert p_style.get(f"{W_NS}val") in styles
        assert {"Title", "Heading1", "Heading2", "Heading3", "Normal", "ListBullet"} <= styles


# ---- No Tesseract needed ----------------------------------------------------------------------

TSV = """level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext
1\t1\t0\t0\t0\t0\t0\t0\t1000\t1000\t-1\t
2\t1\t1\t0\t0\t0\t100\t100\t500\t60\t-1\t
3\t1\t1\t1\t0\t0\t100\t100\t500\t60\t-1\t
4\t1\t1\t1\t1\t0\t100\t100\t500\t28\t-1\t
5\t1\t1\t1\t1\t1\t100\t100\t80\t22\t95\tThe
5\t1\t1\t1\t1\t2\t190\t100\t120\t28\t91\tdocu-
4\t1\t1\t1\t2\t0\t100\t132\t300\t28\t-1\t
5\t1\t1\t1\t2\t1\t100\t132\t120\t28\t40\tment
5\t1\t1\t1\t2\t2\t230\t140\t6\t6\t12\t~
2\t1\t2\t0\t0\t0\t100\t300\t400\t300\t-1\t
3\t1\t2\t1\t0\t0\t100\t300\t400\t300\t-1\t
4\t1\t2\t1\t1\t0\t100\t300\t400\t300\t-1\t
5\t1\t2\t1\t1\t1\t100\t300\t400\t300\t95\t
"""


def test_parse_tsv_lines_pictures_and_dehyphenation():
    lines, pictures = ox.parse_tsv(TSV)
    assert [line.text for line in lines] == ["The docu-", "ment ~"]
    assert pictures == [(100, 300, 500, 600)]
    page = ox.Page(1, True, 1000, 1000, 300)
    page.lines = ox._order_lines(ox._clean(lines), 1000)
    blocks = ox.build_blocks(page, lines[0].size)
    assert [(b.type, b.text) for b in blocks] == [("paragraph", "The document")]
    assert blocks[0].words[-1] == ("document", 40)  # joined word keeps the lower confidence


def _doc() -> ox.Document:
    buffer = io.BytesIO()
    Image.new("RGB", (300, 200), (200, 30, 30)).save(buffer, "PNG")
    blocks = [
        ox.Block("heading", [("Big", 90.0), ("<Title>", 90.0)], level=0),
        ox.Block("heading", [("Part", 90.0), ("one", 90.0)], level=1),
        ox.Block("paragraph", [("Fish", 90.0), ("&", 90.0), ("chips\x07", 30.0)]),
        ox.Block("list", [("first", 90.0)]),
        ox.Block("list", [("second", 90.0)]),
        ox.Block("figure", image=buffer.getvalue(), box=(0, 0, 300, 200)),
        ox.Block("list", [("one", 90.0)], ordered=True, number=1),
        ox.Block("list", [("two", 90.0)], ordered=True, number=2),
    ]
    page2 = [ox.Block("heading", [("Later", None)], level=2), ox.Block("paragraph", [("Text", None)])]
    return ox.Document("sample", [ox.Page(1, True, 1700, 2200, 200, blocks=blocks), ox.Page(2, False, 1700, 2200, 200, blocks=page2)])


def test_docx_package_is_valid_without_tesseract(tmp_path):
    out = tmp_path / "d.docx"
    ox.to_docx(_doc(), out)
    assert_valid_docx(out)
    paragraphs = [p for p in docx_paragraphs(out) if p[1]]
    assert paragraphs[:3] == [("Title", "Big <Title>"), ("Heading1", "Part one"), (None, "Fish & chips")]
    assert ("ListBullet", "first") in paragraphs and ("ListNumber", "two") in paragraphs and ("Heading2", "Later") in paragraphs
    with zipfile.ZipFile(out) as package:
        assert "word/media/image1.png" in package.namelist()
        assert b'w:type="page"' in package.read("word/document.xml")
        assert b"<dc:title>Big &lt;Title&gt;</dc:title>" in package.read("docProps/core.xml")


def test_docx_without_page_breaks(tmp_path):
    out = tmp_path / "d.docx"
    ox.to_docx(_doc(), out, page_breaks=False)
    with zipfile.ZipFile(out) as package:
        assert b'w:type="page"' not in package.read("word/document.xml")


def test_markdown_and_text_writers():
    doc = _doc()
    md = ox.to_markdown(doc, stem="s")
    assert md.startswith("# Big <Title>\n\n## Part one\n\nFish & chips")
    assert "- first\n- second\n\n![Figure](s-fig1.png)\n\n1. one\n2. two" in md
    assert "\n\n---\n\n### Later" in md
    txt = ox.to_text(doc)
    assert "--- page 2 ---" in txt and "#" not in txt and "- first" in txt
    assert "---" not in ox.to_text(doc, page_breaks=False)


def test_text_layer_pdf_is_not_ocrd(tmp_path, monkeypatch):
    def no_tesseract(*args, **kwargs):
        raise AssertionError("Tesseract must not run for pages with a text layer")

    monkeypatch.setattr(ocr, "_run", no_tesseract)
    monkeypatch.setattr(ocr, "find_tesseract", no_tesseract)
    pdf = make_text_pdf(tmp_path / "text.pdf", pages=3)
    out = tmp_path / "text.docx"
    assert run("pdf", "ocr-export", pdf, "-o", out) == 0
    assert_valid_docx(out)
    texts = [t for _, t in docx_paragraphs(out) if t]
    assert texts == ["Page 1", "Page 2", "Page 3"]
    data = tmp_path / "text.json"
    assert run("pdf", "ocr-export", pdf, "-o", data) == 0
    result = json.loads(data.read_text(encoding="utf-8"))
    assert result["ocrPages"] == [] and [p["ocr"] for p in result["pages"]] == [False] * 3


def test_password_pdf(tmp_path, encrypted_pdf, capsys):
    out = tmp_path / "locked.txt"
    assert run("pdf", "ocr-export", encrypted_pdf, "-o", out) == 1
    assert "password" in capsys.readouterr().err
    assert run("pdf", "ocr-export", encrypted_pdf, "-o", out, "-p", "s3cret") == 0
    assert "Page 1" in out.read_text(encoding="utf-8")
    assert run("pdf", "ocr-export", encrypted_pdf, "-o", tmp_path / "x.txt", "-p", "nope") == 1
    assert "Wrong password" in capsys.readouterr().err


def test_errors(tmp_path, capsys):
    pdf = make_text_pdf(tmp_path / "a.pdf", pages=1)
    png = tmp_path / "a.png"
    Image.new("RGB", (50, 50), "white").save(png)
    assert run("pdf", "ocr-export", tmp_path / "missing.pdf", "-o", tmp_path / "o.txt") == 1
    assert "not found" in capsys.readouterr().err
    assert run("pdf", "ocr-export", pdf, png, "-o", tmp_path / "o.txt") == 1
    assert "not both" in capsys.readouterr().err
    assert run("pdf", "ocr-export", pdf, "-o", "-", "--format", "docx") == 1
    assert "needs a file" in capsys.readouterr().err
    assert run("pdf", "ocr-export", pdf, "-o", tmp_path / "o.xyz") == 1
    assert "format" in capsys.readouterr().err
    (tmp_path / "taken.txt").write_text("x", encoding="utf-8")
    assert run("pdf", "ocr-export", pdf, "-o", tmp_path / "taken.txt") == 1
    assert "already exists" in capsys.readouterr().err


def test_stdout_text(tmp_path, capsys):
    pdf = make_text_pdf(tmp_path / "a.pdf", pages=2)
    assert run("pdf", "ocr-export", pdf, "-o", "-", "--format", "md") == 0
    captured = capsys.readouterr()
    assert captured.out == "Page 1\n\n---\n\nPage 2\n" and "OCR on 0" in captured.err


def test_default_output_name(tmp_path, capsys):
    pdf = make_text_pdf(tmp_path / "a.pdf", pages=1)
    assert run("pdf", "ocr-export", pdf) == 0
    assert (tmp_path / "a.docx").is_file()
    assert "a.docx (1 page; OCR on 0; 2 words)" in capsys.readouterr().out


# ---- With Tesseract ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def scans(tmp_path_factory):
    if FONT is None:
        pytest.skip("No TrueType font found")
    folder = tmp_path_factory.mktemp("scans")
    return {
        "structured": save_png(structured_page(), folder / "structured.png"),
        "columns": save_png(two_column_page(), folder / "columns.png"),
        "picture": save_png(picture_page(), folder / "picture.png"),
        "pdf": save_pdf([structured_page(n, header=True) for n in (1, 2, 3)], folder / "report.pdf"),
        "folder": folder,
    }


@pytest.fixture(scope="module")
def structured_json(scans):
    out = scans["folder"] / "structured.json"
    assert run("pdf", "ocr-export", scans["structured"], "-o", out, "--force") == 0
    return json.loads(out.read_text(encoding="utf-8"))


@needs_tesseract
def test_json_schema_and_structure(structured_json):
    assert structured_json["ocrPages"] == [1] and structured_json["confidence"] > 80
    page = structured_json["pages"][0]
    assert set(page) >= {"page", "ocr", "confidence", "blocks"} and page["ocr"] is True
    blocks = page["blocks"]
    for block in blocks:
        assert set(block) >= {"type", "level", "text", "box"} and len(block["box"]) == 4
        assert block["type"] in ("heading", "paragraph", "list", "table", "figure")
    kinds = [(b["type"], b["level"]) for b in blocks]
    assert kinds[:4] == [("heading", 0), ("heading", 1), ("paragraph", None), ("paragraph", None)]
    assert blocks[0]["text"] == "Annual Report" and blocks[1]["text"] == "Background"
    first = blocks[2]["text"]
    assert first.startswith("The committee met") and first.endswith("budget at length.") and "programme" in first
    assert blocks[3]["text"] == "A second paragraph follows here with some more words to read. It ends on this line."
    items = [(b["ordered"], b["number"], b["text"]) for b in blocks if b["type"] == "list"]
    assert items == [
        (False, None, "Apples and pears"), (False, None, "Oranges from Spain"), (False, None, "Fresh bread daily"),
        (True, 1, "Open the box"), (True, 2, "Remove the cover"), (True, 3, "Connect the cable"),
    ]
    assert all(b["text"] != "7" for b in blocks)  # page number dropped
    assert all(isinstance(w[0], str) and isinstance(w[1], int) for w in blocks[2]["words"])


@needs_tesseract
def test_docx_from_scan(scans):
    out = scans["folder"] / "structured.docx"
    assert run("pdf", "ocr-export", scans["structured"], "-o", out, "--force") == 0
    assert_valid_docx(out)
    paragraphs = [p for p in docx_paragraphs(out) if p[1]]
    assert paragraphs[0] == ("Title", "Annual Report") and paragraphs[1] == ("Heading1", "Background")
    assert paragraphs[2][0] is None and "the results of the programme and to agree" in paragraphs[2][1]
    assert [t for s, t in paragraphs if s == "ListBullet"] == ["Apples and pears", "Oranges from Spain", "Fresh bread daily"]
    assert [t for s, t in paragraphs if s == "ListNumber"] == ["Open the box", "Remove the cover", "Connect the cable"]
    with zipfile.ZipFile(out) as package:
        assert b"<dc:title>Annual Report</dc:title>" in package.read("docProps/core.xml")


@needs_tesseract
def test_markdown_and_txt_from_scanned_pdf(scans, capsys):
    md = scans["folder"] / "report.md"
    assert run("pdf", "ocr-export", scans["pdf"], "-o", md, "--force", "--dpi", "200") == 0
    assert "3 pages; OCR on 3" in capsys.readouterr().out
    text = md.read_text(encoding="utf-8")
    assert text.count("# Annual Report") == 3 and text.count("\n---\n") == 2
    assert text.startswith("# Annual Report\n") and text.count("## Annual Report") == 2  # one title per document
    assert text.count("## Background") == 3
    assert "- Apples and pears\n- Oranges from Spain" in text and "1. Open the box\n2. Remove the cover" in text
    assert "Acme" not in text  # running header removed
    assert not any(line.strip() in ("1", "2", "3") for line in text.splitlines())  # page numbers removed
    txt = scans["folder"] / "report.txt"
    assert run("pdf", "ocr-export", scans["pdf"], "-o", txt, "--force", "--dpi", "200", "--pages", "2-3") == 0
    plain = txt.read_text(encoding="utf-8")
    assert "--- page 3 ---" in plain and "#" not in plain and "programme" in plain
    assert "\n\nBackground\n\n" in plain


@needs_tesseract
def test_two_column_reading_order(scans):
    out = scans["folder"] / "columns.txt"
    assert run("pdf", "ocr-export", scans["columns"], "-o", out, "--force") == 0
    text = out.read_text(encoding="utf-8")
    assert text.index("Two Columns") < text.index("Left column") < text.index("narrow column")
    assert text.index("narrow column") < text.index("Right column") < text.index("reading it")
    assert "Left column starts here with words that keep on going down the page in a narrow column of text." in text


@needs_tesseract
def test_figures_in_docx_and_markdown(scans):
    docx = scans["folder"] / "picture.docx"
    assert run("pdf", "ocr-export", scans["picture"], "-o", docx, "--force", "--images", "figures") == 0
    assert_valid_docx(docx)
    with zipfile.ZipFile(docx) as package:
        media = [n for n in package.namelist() if n.startswith("word/media/")]
        assert len(media) == 1
        assert Image.open(io.BytesIO(package.read(media[0]))).width > px(2)
    texts = [t for _, t in docx_paragraphs(docx)]
    picture_at = next(i for i, (s, t) in enumerate(docx_paragraphs(docx)) if not t and s is None and i > 0)
    assert texts.index("Text above the picture goes here.") < picture_at < texts.index("Text below the picture goes here.")

    md = scans["folder"] / "picture.md"
    assert run("pdf", "ocr-export", scans["picture"], "-o", md, "--force", "--images", "figures") == 0
    assert "Text above the picture goes here.\n\n![Figure](picture-fig1.png)\n\nText below" in md.read_text(encoding="utf-8")
    assert (scans["folder"] / "picture-fig1.png").is_file()

    archive = scans["folder"] / "picture.zip"
    assert run("pdf", "ocr-export", scans["picture"], "-o", archive, "--force", "--images", "figures") == 0
    with zipfile.ZipFile(archive) as package:
        assert sorted(package.namelist()) == ["picture-fig1.png", "picture.md"]


@needs_tesseract
def test_whole_page_images(scans):
    docx = scans["folder"] / "pages.docx"
    assert run("pdf", "ocr-export", scans["picture"], "-o", docx, "--force", "--images", "pages") == 0
    assert_valid_docx(docx)
    with zipfile.ZipFile(docx) as package:
        assert [n for n in package.namelist() if n.startswith("word/media/")] == ["word/media/image1.jpeg"]


@needs_tesseract
def test_multiple_images_and_exif_rotation(scans, tmp_path):
    # Stored sideways with EXIF orientation 6 ("rotate 90 degrees clockwise to view").
    rotated = tmp_path / "photo.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6
    two_column_page().rotate(90, expand=True).save(rotated, "JPEG", quality=92, exif=exif, dpi=(DPI, DPI))
    out = tmp_path / "both.json"
    assert run("pdf", "ocr-export", scans["picture"], rotated, "-o", out) == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert [p["page"] for p in result["pages"]] == [1, 2] and result["ocrPages"] == [1, 2]
    second = " ".join(b["text"] for b in result["pages"][1]["blocks"])
    assert "Left column starts here" in second and "Right column follows on" in second


@needs_tesseract
def test_unknown_language(scans, tmp_path, capsys):
    assert run("pdf", "ocr-export", scans["picture"], "--lang", "zzz", "-o", tmp_path / "o.txt") == 1
    assert "not installed" in capsys.readouterr().err


@needs_tesseract
def test_preview_json_alongside(scans, tmp_path):
    out, preview = tmp_path / "s.txt", tmp_path / "s.json"
    assert run("pdf", "ocr-export", scans["picture"], "-o", out, "--preview-json", preview) == 0
    assert json.loads(preview.read_text(encoding="utf-8"))["pages"][0]["ocr"] is True


@needs_tesseract
def test_photo_background_and_picture_noise_are_not_kept(tmp_path):
    # A tilted page photographed on a grey table: the background must not become a whole-page
    # picture, and Tesseract's guesses at "text" inside a real picture must be dropped.
    photo = structured_page(1).convert("RGB").rotate(-1.2, expand=True, fillcolor=(205, 205, 200))
    photo.save(tmp_path / "photo.jpg", quality=85)
    picture_page().convert("RGB").save(tmp_path / "picture.jpg", quality=85)
    for images in ("figures", "none"):
        out = tmp_path / f"out-{images}.json"
        assert run("pdf", "ocr-export", tmp_path / "photo.jpg", tmp_path / "picture.jpg", "-o", out,
                   "--images", images) == 0
        pages = json.loads(out.read_text(encoding="utf-8"))["pages"]
        assert not any(b["type"] == "figure" for b in pages[0]["blocks"])
        texts = [b["text"] for b in pages[1]["blocks"] if b["type"] != "figure"]
        assert texts == ["Text above the picture goes here.", "Text below the picture goes here."], texts
        assert sum(b["type"] == "figure" for b in pages[1]["blocks"]) == (1 if images == "figures" else 0)
