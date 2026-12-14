import io
import posixpath
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from pdfminer.fontmetrics import FONT_METRICS
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject, TextStringObject,
)

from conftest import make_scanned_pdf, make_text_pdf, run
from test_ocr_export import needs_tesseract

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
URL = "https://example.com/annual-report"

# ---- Fixture PDFs, written by hand with the standard 14 fonts --------------------------------------

FONTS = {
    "R": "Times-Roman", "B": "Times-Bold", "I": "Times-Italic",
    "H": "Helvetica", "HB": "Helvetica-Bold", "C": "Courier",
}


def width(text: str, font: str, size: float) -> float:
    metrics = FONT_METRICS[FONTS[font]][1]
    return sum(metrics.get(ch, 500) for ch in text) * size / 1000


def _escape(text: str) -> bytes:
    data = text.encode("cp1252")
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class Builder:
    """A few pages of real text, lines, pictures and links (Letter size, origin bottom left)."""

    def __init__(self):
        self.writer = PdfWriter()
        self.font_refs = {}
        for key, base in FONTS.items():
            self.font_refs[key] = self.writer._add_object(DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject(f"/{base}"),
                NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
            }))
        self.pages = []

    def page(self) -> "PageBuilder":
        page = PageBuilder(self)
        self.pages.append(page)
        return page

    def save(self, path: Path) -> Path:
        for page in self.pages:
            page.finish()
        self.writer.write(path)
        return path


class PageBuilder:
    def __init__(self, doc: Builder):
        self.doc = doc
        self.ops: list[bytes] = []
        self.links: list[tuple[tuple[float, float, float, float], str]] = []
        self.images: dict[str, object] = {}

    def text(self, x: float, y: float, *pieces, size: float = 11) -> list[tuple[float, float]]:
        """Pieces are (font, text) or (font, text, (r, g, b)); returns each piece's x range."""
        out = [b"BT", f"{x:.2f} {y:.2f} Td".encode()]
        spans = []
        for piece in pieces:
            font, text = piece[0], piece[1]
            color = piece[2] if len(piece) > 2 else (0, 0, 0)
            out.append(f"/{font} {size} Tf {color[0]} {color[1]} {color[2]} rg".encode())
            out.append(b"(" + _escape(text) + b") Tj")
            w = width(text, font, size)
            spans.append((x, x + w))
            x += w
        out.append(b"ET")
        self.ops.append(b" ".join(out))
        return spans

    def rule(self, x0, y0, x1, y1, w=0.6):
        self.ops.append(f"{w} w 0 0 0 RG {x0} {y0} m {x1} {y1} l S".encode())

    def picture(self, image: Image.Image, x, y, w, h):
        name = f"Im{len(self.images) + 1}"
        rgb = image.convert("RGB")
        stream = DecodedStreamObject()
        stream.set_data(rgb.tobytes())
        stream.update({
            NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(rgb.width), NameObject("/Height"): NumberObject(rgb.height),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"), NameObject("/BitsPerComponent"): NumberObject(8),
        })
        self.images[name] = self.doc.writer._add_object(stream.flate_encode())
        self.ops.append(f"q {w} 0 0 {h} {x} {y} cm /{name} Do Q".encode())

    def link(self, rect, uri: str):
        self.links.append((rect, uri))

    def finish(self):
        page = self.doc.writer.add_blank_page(612, 792)
        resources = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject(f"/{k}"): v for k, v in self.doc.font_refs.items()}),
        })
        if self.images:
            resources[NameObject("/XObject")] = DictionaryObject({NameObject(f"/{k}"): v for k, v in self.images.items()})
        page[NameObject("/Resources")] = resources
        stream = DecodedStreamObject()
        stream.set_data(b"\n".join(self.ops))
        page[NameObject("/Contents")] = self.doc.writer._add_object(stream)
        if self.links:
            annots = ArrayObject()
            for (x0, y0, x1, y1), uri in self.links:
                annots.append(self.doc.writer._add_object(DictionaryObject({
                    NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Link"),
                    NameObject("/Rect"): ArrayObject([FloatObject(v) for v in (x0, y0, x1, y1)]),
                    NameObject("/Border"): ArrayObject([NumberObject(0)] * 3),
                    NameObject("/A"): DictionaryObject({
                        NameObject("/S"): NameObject("/URI"), NameObject("/URI"): TextStringObject(uri),
                    }),
                })))
            page[NameObject("/Annots")] = annots


def picture() -> Image.Image:
    image = Image.new("RGB", (300, 180), (40, 110, 190))
    draw = ImageDraw.Draw(image)
    draw.ellipse((40, 30, 160, 150), fill=(240, 200, 40))
    draw.rectangle((180, 60, 280, 160), fill=(200, 40, 60))
    return image


def make_report_pdf(path: Path) -> Path:
    doc = Builder()

    def furniture(page: PageBuilder, number: int):
        page.text(72, 760, ("H", "Acme Annual Review"), size=9)
        page.text(300, 40, ("H", str(number)), size=9)

    # Page 1: title, heading, paragraphs with styled words and a link, lists.
    p = doc.page()
    furniture(p, 1)
    p.text(72, 700, ("HB", "Annual Report"), size=26)
    p.text(72, 660, ("HB", "Introduction"), size=16)
    p.text(72, 630, ("R", "This report describes the results of the year for the company and for its many"))
    p.text(72, 616, ("R", "partners. The results were "), ("B", "strong"), ("R", " this year, and the outlook is "),
           ("I", "bright"), ("R", " for"))
    p.text(72, 602, ("R", "everyone who took part. One word here is "), ("R", "highlighted", (0.8, 0, 0)), ("R", " in red."))
    spans = p.text(72, 574, ("R", "Read more on "), ("R", "our website"), ("R", " before the meeting."))
    p.link((spans[1][0] - 0.5, 571, spans[1][1] + 0.5, 584), URL)
    p.text(72, 550, ("HB", "Shopping"), size=13)
    y = 528
    for indent, item in [(0, "Apples and pears"), (0, "Oranges from Spain"), (18, "Blood oranges"), (0, "Fresh bread daily")]:
        p.text(80 + indent, y, ("R", "•"))
        p.text(94 + indent, y, ("R", item))
        y -= 15
    y -= 10
    for number, item in enumerate(["Open the box", "Remove the cover", "Connect the cable"], start=1):
        p.text(80, y, ("R", f"{number}."))
        p.text(94, y, ("R", item))
        y -= 15

    # Page 2: a ruled table and a borderless one.
    p = doc.page()
    furniture(p, 2)
    p.text(72, 700, ("HB", "Sales by region"), size=16)
    rows = [["Region", "Units", "Revenue"], ["North", "1,204", "15,300"], ["South", "980", "9,875"], ["East", "455", "4,120"]]
    left, top, cw, rh = 72, 680, 130, 22
    for r in range(len(rows) + 1):
        p.rule(left, top - r * rh, left + 3 * cw, top - r * rh)
    for c in range(4):
        p.rule(left + c * cw, top, left + c * cw, top - len(rows) * rh)
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            p.text(left + c * cw + 6, top - (r + 1) * rh + 7, ("HB" if r == 0 else "H", cell), size=10)
    p.text(72, 570, ("R", "The table above shows the units sold in each region."))
    p.text(72, 540, ("HB", "Staff"), size=16)
    staff = [["Name", "Role", "Years"], ["Ann Smith", "Engineer", "12"], ["Bob Jones", "Designer", "7"],
             ["Cara Lee", "Manager", "3"]]
    for r, row in enumerate(staff):
        for c, cell in enumerate(row):
            p.text(72 + c * 140, 515 - r * 16, ("HB" if r == 0 else "H", cell), size=10)
    p.text(72, 430, ("R", "Everyone listed above works in the main office."))

    # Page 3: a picture between two paragraphs, plus a tiny decorative one.
    p = doc.page()
    furniture(p, 3)
    p.text(72, 700, ("HB", "Pictures"), size=16)
    p.text(72, 670, ("R", "Text above the picture."))
    p.picture(picture(), 72, 480, 240, 144)
    p.picture(Image.new("RGB", (8, 8), (0, 0, 0)), 520, 700, 6, 6)
    p.text(72, 450, ("R", "Text below the picture."))

    # Page 4: two columns.
    p = doc.page()
    furniture(p, 4)
    p.text(72, 700, ("HB", "Two columns"), size=16)
    left_col = ["Left column starts here with", "words that keep on going down", "the page in a narrow column", "of text for the reader."]
    right_col = ["Right column follows on after", "the left one ends and should", "be read after it by anyone", "reading this page."]
    for i, (a, b) in enumerate(zip(left_col, right_col)):
        p.text(72, 660 - i * 14, ("R", a))
        p.text(330, 660 - i * 14, ("R", b))
    return doc.save(path)


def make_extras_pdf(path: Path) -> Path:
    """Merged table cells, an underlined word, a superscript, centred and right-aligned lines."""
    doc = Builder()
    p = doc.page()
    p.text(72, 720, ("R", "A full line of ordinary body text runs from the left margin across to the right one."))
    p.text(72, 706, ("R", "It sets the width of the text so that centred and right-aligned lines can be told apart."))
    text = "A centred line"
    w = width(text, "R", 11)
    p.text(306 - w / 2, 670, ("R", text))
    text = "Signed by the chair"
    p.text(540 - width(text, "R", 11), 640, ("R", text))
    spans = p.text(72, 600, ("R", "Please "), ("R", "sign here"), ("R", " before you leave."))
    p.rule(spans[1][0], 598, spans[1][1], 598, w=0.7)
    spans = p.text(72, 570, ("R", "Einstein wrote E = mc"))
    p.text(spans[0][1] + 0.5, 574, ("R", "2"), size=7)
    p.text(spans[0][1] + 5, 570, ("R", " in 1905."))
    # A ruled table whose first row has one cell across the two value columns.
    left, top, cw, rh = 72, 520, 120, 22
    for r in range(4):
        p.rule(left, top - r * rh, left + 3 * cw, top - r * rh)
    for c in (0, 3):
        p.rule(left + c * cw, top, left + c * cw, top - 3 * rh)
    p.rule(left + cw, top, left + cw, top - 3 * rh)
    p.rule(left + 2 * cw, top - rh, left + 2 * cw, top - 3 * rh)
    p.text(left + 6, top - rh + 7, ("HB", "Item"), size=10)
    p.text(left + cw + 6, top - rh + 7, ("HB", "Cost in pounds"), size=10)
    for r, (a, b, c) in enumerate([("Tea", "2023", "4"), ("Cake", "2024", "6")], start=1):
        p.text(left + 6, top - (r + 1) * rh + 7, ("H", a), size=10)
        p.text(left + cw + 6, top - (r + 1) * rh + 7, ("H", b), size=10)
        p.text(left + 2 * cw + 6, top - (r + 1) * rh + 7, ("H", c), size=10)
    return doc.save(path)


def make_mixed_pdf(path: Path) -> Path:
    """Page 1 digital text, page 2 a scan (image only)."""
    text = make_text_pdf(path.with_name("mixed-text.pdf"), pages=1, label="Digital page")
    scan = make_scanned_pdf(path.with_name("mixed-scan.pdf"), pages=1)
    writer = PdfWriter()
    writer.append(str(text))
    writer.append(str(scan))
    writer.write(path)
    return path


# ---- Reading the .docx back -----------------------------------------------------------------------


def assert_valid_package(path: Path) -> None:
    """Every part well formed, content types present, internal relationships resolve, ids known."""
    with zipfile.ZipFile(path) as package:
        names = set(package.namelist())
        for required in ("[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml",
                         "word/numbering.xml", "word/_rels/document.xml.rels", "docProps/core.xml"):
            assert required in names, required
        trees = {name: ET.fromstring(package.read(name)) for name in names if name.endswith((".xml", ".rels"))}
    ct = "{http://schemas.openxmlformats.org/package/2006/content-types}"
    types = trees["[Content_Types].xml"]
    overrides = {o.get("PartName").lstrip("/") for o in types.iter(f"{ct}Override")}
    defaults = {d.get("Extension") for d in types.iter(f"{ct}Default")}
    for name in names:
        assert name in overrides or name.rsplit(".", 1)[-1] in defaults, f"no content type for {name}"
    ids = set()
    for rels_name in [n for n in names if n.endswith(".rels")]:
        base = posixpath.dirname(posixpath.dirname(rels_name))
        for rel in trees[rels_name].iter(f"{REL}Relationship"):
            if rels_name == "word/_rels/document.xml.rels":
                ids.add(rel.get("Id"))
            if rel.get("TargetMode") == "External":
                assert rel.get("Type").endswith("/hyperlink")
                continue
            target = posixpath.normpath(posixpath.join(base, rel.get("Target")))
            assert target in names, f"{rels_name} points to missing {target}"
    for element in trees["word/document.xml"].iter():
        for key, value in element.attrib.items():
            if key.startswith(R):
                assert value in ids, f"document uses unknown relationship {value}"
    styles = {s.get(f"{W}styleId") for s in trees["word/styles.xml"].iter(f"{W}style")}
    for tag in ("pStyle", "rStyle"):
        for used in trees["word/document.xml"].iter(f"{W}{tag}"):
            assert used.get(f"{W}val") in styles
    ids = [d.get("id") for d in trees["word/document.xml"].iter("{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr")]
    assert len(ids) == len(set(ids))


def document(path: Path) -> ET.Element:
    with zipfile.ZipFile(path) as package:
        return ET.fromstring(package.read("word/document.xml"))


def text_of(element: ET.Element) -> str:
    return "".join(t.text or "" for t in element.iter(f"{W}t"))


def body_paragraphs(path: Path) -> list[ET.Element]:
    """Paragraphs outside tables, in order."""
    return [child for child in document(path).find(f"{W}body") if child.tag == f"{W}p"]


def style_of(p: ET.Element) -> str | None:
    style = p.find(f"{W}pPr/{W}pStyle")
    return style.get(f"{W}val") if style is not None else None


def runs(p: ET.Element) -> list[tuple[str, ET.Element]]:
    """(text, rPr or an empty element) of every run, hyperlinks included."""
    return [(text_of(r), r.find(f"{W}rPr") if r.find(f"{W}rPr") is not None else ET.Element("x")) for r in p.iter(f"{W}r")]


def tables(path: Path) -> list[list[list[str]]]:
    out = []
    for tbl in document(path).iter(f"{W}tbl"):
        out.append([[text_of(tc) for tc in tr.findall(f"{W}tc")] for tr in tbl.findall(f"{W}tr")])
    return out


# ---- Tests ----------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    folder = tmp_path_factory.mktemp("to-word")
    pdf = make_report_pdf(folder / "report.pdf")
    docx = folder / "report.docx"
    assert run("pdf", "to-word", pdf, "-o", docx) == 0
    return {"pdf": pdf, "docx": docx, "folder": folder}


def test_docx_is_valid_and_headings_are_styled(report, capsys):
    assert_valid_package(report["docx"])
    paragraphs = [(style_of(p), text_of(p)) for p in body_paragraphs(report["docx"]) if text_of(p)]
    assert paragraphs[:2] == [("Title", "Annual Report"), ("Heading1", "Introduction")]
    assert ("Heading2", "Shopping") in paragraphs
    assert ("Heading1", "Sales by region") in paragraphs and ("Heading1", "Two columns") in paragraphs
    first = paragraphs[2][1]
    assert first.startswith("This report describes") and first.endswith("in red.") and "many partners." in first
    with zipfile.ZipFile(report["docx"]) as package:
        assert b"<dc:title>Annual Report</dc:title>" in package.read("docProps/core.xml")
        assert package.read("word/document.xml").count(b'w:type="page"') == 3
        section = package.read("word/document.xml").decode()
    assert '<w:pgSz w:w="12240" w:h="15840"/>' in section and 'w:left="1440"' in section


def test_bold_italic_and_colour_on_exactly_the_right_words(report):
    paragraph = next(p for p in body_paragraphs(report["docx"]) if "strong" in text_of(p))
    pieces = runs(paragraph)
    assert [t for t, rpr in pieces if rpr.find(f"{W}b") is not None] == ["strong"]
    assert [t for t, rpr in pieces if rpr.find(f"{W}i") is not None] == ["bright"]
    colours = {t: rpr.find(f"{W}color").get(f"{W}val") for t, rpr in pieces if rpr.find(f"{W}color") is not None}
    assert colours == {"highlighted": "CC0000"}
    title = next(p for p in body_paragraphs(report["docx"]) if style_of(p) == "Title")
    fonts = title.find(f".//{W}rFonts")
    assert fonts is not None and fonts.get(f"{W}ascii") == "Arial"  # Helvetica-Bold
    with zipfile.ZipFile(report["docx"]) as package:
        styles = package.read("word/styles.xml").decode()
    assert 'w:ascii="Times New Roman"' in styles and '<w:sz w:val="22"/>' in styles  # body: Times 11


def test_lists_keep_nesting_and_numbering(report):
    items = [(style_of(p), text_of(p), p.find(f"{W}pPr/{W}numPr/{W}ilvl").get(f"{W}val"))
             for p in body_paragraphs(report["docx"]) if style_of(p) in ("ListBullet", "ListNumber")]
    assert items == [
        ("ListBullet", "Apples and pears", "0"), ("ListBullet", "Oranges from Spain", "0"),
        ("ListBullet", "Blood oranges", "1"), ("ListBullet", "Fresh bread daily", "0"),
        ("ListNumber", "Open the box", "0"), ("ListNumber", "Remove the cover", "0"), ("ListNumber", "Connect the cable", "0"),
    ]


def test_tables_are_word_tables_without_duplicated_text(report):
    found = tables(report["docx"])
    assert found[0] == [["Region", "Units", "Revenue"], ["North", "1,204", "15,300"], ["South", "980", "9,875"],
                        ["East", "455", "4,120"]]
    assert found[1] == [["Name", "Role", "Years"], ["Ann Smith", "Engineer", "12"], ["Bob Jones", "Designer", "7"],
                        ["Cara Lee", "Manager", "3"]]
    tbls = list(document(report["docx"]).iter(f"{W}tbl"))
    assert tbls[0].find(f"{W}tblPr/{W}tblBorders/{W}insideH").get(f"{W}val") == "single"
    assert tbls[1].find(f"{W}tblPr/{W}tblBorders/{W}insideH").get(f"{W}val") == "nil"
    for tbl in tbls:
        assert len(tbl.findall(f"{W}tblGrid/{W}gridCol")) == 3
        header = tbl.find(f"{W}tr")
        assert header.find(f"{W}trPr/{W}tblHeader") is not None
        assert all(r.find(f"{W}rPr/{W}b") is not None for r in header.iter(f"{W}r"))
    outside = " ".join(text_of(p) for p in body_paragraphs(report["docx"]))
    for value in ("1,204", "15,300", "Engineer", "Cara Lee", "Revenue"):
        assert value not in outside
    assert "The table above shows the units sold in each region." in outside


def test_picture_is_placed_in_order_at_its_size(report):
    with zipfile.ZipFile(report["docx"]) as package:
        media = [n for n in package.namelist() if n.startswith("word/media/")]
        assert media == ["word/media/image1.png"]  # the 8 px decoration is left out
        assert Image.open(io.BytesIO(package.read(media[0]))).size == (300, 180)
    paragraphs = body_paragraphs(report["docx"])
    texts = [text_of(p) for p in paragraphs]
    at = next(i for i, p in enumerate(paragraphs) if p.find(f".//{W}drawing") is not None)
    assert texts.index("Text above the picture.") < at < texts.index("Text below the picture.")
    extent = paragraphs[at].find(".//{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}extent")
    assert int(extent.get("cx")) == 240 * 12700 and int(extent.get("cy")) == 144 * 12700


def test_link_becomes_a_hyperlink_on_the_right_words(report):
    with zipfile.ZipFile(report["docx"]) as package:
        rels = ET.fromstring(package.read("word/_rels/document.xml.rels"))
    links = {r.get("Id"): r for r in rels if r.get("Type").endswith("/hyperlink")}
    assert [r.get("Target") for r in links.values()] == [URL]
    assert all(r.get("TargetMode") == "External" for r in links.values())
    hyperlinks = list(document(report["docx"]).iter(f"{W}hyperlink"))
    assert [text_of(h) for h in hyperlinks] == ["our website"]
    assert hyperlinks[0].get(f"{R}id") in links


def test_two_columns_and_running_headers(report):
    texts = [text_of(p) for p in body_paragraphs(report["docx"]) if text_of(p)]
    left = "Left column starts here with words that keep on going down the page in a narrow column of text for the reader."
    right = "Right column follows on after the left one ends and should be read after it by anyone reading this page."
    assert texts.index("Two columns") < texts.index(left) < texts.index(right)
    everything = " ".join(texts) + " ".join(c for t in tables(report["docx"]) for row in t for c in row)
    assert "Acme" not in everything
    assert not any(t.strip() in ("1", "2", "3", "4") for t in texts)


def test_summary_line(report, capsys):
    out = report["folder"] / "again.docx"
    assert run("pdf", "to-word", report["pdf"], "-o", out) == 0
    captured = capsys.readouterr()
    assert f"Saved {out} (4 pages; 2 tables, 1 image, 1 link)" in captured.out
    assert "Step 1 of 5" in captured.err


def test_markdown_output(report):
    md = report["folder"] / "report.md"
    assert run("pdf", "to-word", report["pdf"], "-o", md) == 0
    text = md.read_text(encoding="utf-8")
    assert text.startswith("# Annual Report\n\n## Introduction\n\n")
    assert "were **strong** this year, and the outlook is _bright_ for" in text
    assert "Read more on [our website](https://example.com/annual-report) before the meeting." in text
    assert "- Apples and pears\n- Oranges from Spain\n    - Blood oranges\n- Fresh bread daily\n\n1. Open the box" in text
    assert "| **Region** | **Units** | **Revenue** |\n| --- | --- | --- |\n| North | 1,204 | 15,300 |" in text
    assert "| Ann Smith | Engineer | 12 |" in text
    assert "Text above the picture.\n\n![Image](report-img1.png)\n\nText below the picture." in text
    assert text.count("\n---\n") == 3 and "Acme" not in text
    assert (report["folder"] / "report-img1.png").is_file()
    archive = report["folder"] / "bundle.zip"
    assert run("pdf", "to-word", report["pdf"], "-o", archive, "--no-page-breaks") == 0
    with zipfile.ZipFile(archive) as package:
        assert sorted(package.namelist()) == ["bundle-img1.png", "bundle.md"]
        assert "\n---\n" not in package.read("bundle.md").decode("utf-8")


def test_options_pages_and_no_images(report):
    out = report["folder"] / "page3.docx"
    assert run("pdf", "to-word", report["pdf"], "-o", out, "--pages", "2-3", "--no-images", "--no-page-breaks") == 0
    with zipfile.ZipFile(out) as package:
        assert not [n for n in package.namelist() if n.startswith("word/media/")]
        assert b'w:type="page"' not in package.read("word/document.xml")
    texts = [text_of(p) for p in body_paragraphs(out) if text_of(p)]
    assert texts[0] == "Sales by region" and texts[-3:] == ["Pictures", "Text above the picture.", "Text below the picture."]


def test_merged_cells_underline_superscript_and_alignment(tmp_path):
    pdf = make_extras_pdf(tmp_path / "extras.pdf")
    out = tmp_path / "extras.docx"
    assert run("pdf", "to-word", pdf, "-o", out) == 0
    assert_valid_package(out)
    paragraphs = body_paragraphs(out)
    by_text = {text_of(p): p for p in paragraphs}
    assert by_text["A centred line"].find(f"{W}pPr/{W}jc").get(f"{W}val") == "center"
    assert by_text["Signed by the chair"].find(f"{W}pPr/{W}jc").get(f"{W}val") == "right"
    sign = next(p for p in paragraphs if "sign here" in text_of(p))
    assert [t for t, rpr in runs(sign) if rpr.find(f"{W}u") is not None] == ["sign here"]
    einstein = next(p for p in paragraphs if "Einstein" in text_of(p))
    assert text_of(einstein) == "Einstein wrote E = mc2 in 1905."
    sup = [(t, rpr.find(f"{W}vertAlign").get(f"{W}val")) for t, rpr in runs(einstein) if rpr.find(f"{W}vertAlign") is not None]
    assert sup == [("2", "superscript")]
    tbl = next(document(out).iter(f"{W}tbl"))
    first = tbl.find(f"{W}tr").findall(f"{W}tc")
    assert [text_of(tc) for tc in first] == ["Item", "Cost in pounds"]
    assert first[1].find(f"{W}tcPr/{W}gridSpan").get(f"{W}val") == "2"
    assert tables(out)[0][1:] == [["Tea", "2023", "4"], ["Cake", "2024", "6"]]
    md = tmp_path / "extras.md"
    assert run("pdf", "to-word", pdf, "-o", md) == 0
    text = md.read_text(encoding="utf-8")
    assert "E = mc<sup>2</sup> in 1905." in text and "| **Item** | **Cost in pounds** |  |" in text


def test_scanned_page_left_out_with_ocr_never(tmp_path, capsys):
    pdf = make_mixed_pdf(tmp_path / "mixed.pdf")
    out = tmp_path / "mixed.docx"
    assert run("pdf", "to-word", pdf, "-o", out, "--ocr", "never") == 0
    captured = capsys.readouterr()
    assert "(2 pages; 0 tables, 0 images, 0 links; 1 scanned page left out)" in captured.out
    assert "Scanned page left out: 2" in captured.err
    texts = [(style_of(p), text_of(p)) for p in body_paragraphs(out) if text_of(p)]
    assert texts[0][1] == "Digital page 1"
    assert texts[1][0] == "Caption" and "Page 2 is a scanned image" in texts[1][1]


@needs_tesseract
def test_scanned_page_goes_through_ocr(tmp_path, capsys):
    pdf = make_mixed_pdf(tmp_path / "mixed.pdf")
    out = tmp_path / "mixed.md"
    assert run("pdf", "to-word", pdf, "-o", out) == 0
    assert "(2 pages; 0 tables, 0 images, 0 links; OCR on 1 page)" in capsys.readouterr().out
    text = out.read_text(encoding="utf-8")
    assert text.startswith("Digital page 1\n\n---\n\n")
    assert "Invoice number 1" in text and "Total amount due" in text


def test_password_pdf(tmp_path, encrypted_pdf, capsys):
    out = tmp_path / "locked.docx"
    assert run("pdf", "to-word", encrypted_pdf, "-o", out) == 1
    assert "password" in capsys.readouterr().err
    assert run("pdf", "to-word", encrypted_pdf, "-o", out, "-p", "nope") == 1
    assert "Wrong password" in capsys.readouterr().err
    assert run("pdf", "to-word", encrypted_pdf, "-o", out, "-p", "s3cret") == 0
    assert [text_of(p) for p in body_paragraphs(out) if text_of(p)] == ["Page 1", "Page 2", "Page 3", "Page 4", "Page 5"]


def test_errors(tmp_path, capsys):
    pdf = make_text_pdf(tmp_path / "a.pdf", pages=1)
    assert run("pdf", "to-word", tmp_path / "missing.pdf") == 1
    assert "not found" in capsys.readouterr().err
    assert run("pdf", "to-word", pdf, "-o", tmp_path / "a.txt") == 1
    assert "format" in capsys.readouterr().err
    (tmp_path / "taken.docx").write_text("x", encoding="utf-8")
    assert run("pdf", "to-word", pdf, "-o", tmp_path / "taken.docx") == 1
    assert "already exists" in capsys.readouterr().err
    assert run("pdf", "to-word", pdf, "--pages", "5") == 1
    assert capsys.readouterr().err
    notpdf = tmp_path / "b.png"
    Image.new("RGB", (10, 10)).save(notpdf)
    assert run("pdf", "to-word", notpdf, "-o", tmp_path / "b.docx") == 1
    assert "not a .pdf" in capsys.readouterr().err
    assert run("pdf", "to-word", pdf) == 0  # default name next to the input
    assert (tmp_path / "a.docx").is_file()


def test_helpers():
    from doctools.pdf import to_word as tw

    assert tw.font_family("ABCDEF+TimesNewRomanPS-BoldMT") == "Times New Roman"
    assert tw.font_family("Helvetica-Oblique") == "Arial"
    assert tw.font_family("SourceCodePro-Regular") == "Courier New"
    assert tw.font_family("Minion-Regular") == "Cambria" and tw.font_family("OpenSans-Regular") == "Calibri"
    assert tw.usual_size(10.97) == 11 and tw.usual_size(15.6) == 16 and tw.usual_size(96.3) == 96
    assert tw._hex_color((0.8, 0, 0)) == "CC0000" and tw._hex_color((0,)) is None and tw._hex_color((0, 0, 0, 1)) is None
    assert tw._hex_color((0, 1, 1, 0)) == "FF0000" and tw._hex_color("pattern") is None


def test_without_tesseract_scanned_pages_are_left_out_with_a_note(tmp_path, monkeypatch, capsys):
    from doctools.errors import DocToolsError
    from doctools.pdf import ocr

    def missing():
        raise DocToolsError("Tesseract OCR is not installed")

    monkeypatch.setattr(ocr, "find_tesseract", missing)
    pdf = make_mixed_pdf(tmp_path / "mixed.pdf")
    out = tmp_path / "mixed.md"
    assert run("pdf", "to-word", pdf, "-o", out) == 0
    captured = capsys.readouterr()
    assert "1 scanned page left out" in captured.out and "Tesseract OCR is not installed" in captured.err
    assert "_Page 2 is a scanned image and was left out (Tesseract OCR is not installed)._" in out.read_text(encoding="utf-8")


def test_web_bundle_and_preview_json(report, tmp_path):
    import json

    out, preview = tmp_path / "web.md", tmp_path / "preview.json"
    assert run("pdf", "to-word", report["pdf"], "-o", out, "--bundle", "--preview-json", preview) == 0
    assert not out.exists() and (tmp_path / "web.zip").is_file()  # pictures: the .md and images in one .zip
    data = json.loads(preview.read_text(encoding="utf-8"))
    assert data["summary"] == "4 pages; 2 tables, 1 image, 1 link"
    assert data["markdown"].startswith("# Annual Report") and "web-img1.png" in data["markdown"]
    assert "Annual Report" in data["text"] and "**" not in data["text"]
    first = data["blocks"][0]["blocks"]
    assert first[0] == {"type": "heading", "level": 0, "runs": [{"text": "Annual Report", "b": True}]}
    assert {"text": "strong", "b": True} in first[2]["runs"]
    table = next(b for b in data["blocks"][1]["blocks"] if b["type"] == "table")
    assert table["ruled"] and [c["runs"][0]["text"] for c in table["rows"][1]] == ["North", "1,204", "15,300"]
    text_only = tmp_path / "plain.md"
    assert run("pdf", "to-word", report["pdf"], "-o", text_only, "--bundle", "--no-images") == 0
    assert text_only.is_file()  # no pictures: a plain .md


def test_sideways_page_is_read_in_its_direction(tmp_path, rotated_pdf):
    out = tmp_path / "rotated.md"
    assert run("pdf", "to-word", rotated_pdf, "-o", out, "--no-page-breaks") == 0
    assert out.read_text(encoding="utf-8").split("\n\n")[:2] == ["Page 1", "Page 2"]
