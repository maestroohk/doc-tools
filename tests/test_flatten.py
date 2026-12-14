import json
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

from conftest import make_text_pdf, run

SCALE = 2  # render at 144 dpi


def N(name: str) -> NameObject:
    return NameObject(name)


def nums(*values) -> ArrayObject:
    return ArrayObject(FloatObject(v) for v in values)


def helvetica(writer: PdfWriter):
    return writer._add_object(DictionaryObject({
        N("/Type"): N("/Font"), N("/Subtype"): N("/Type1"), N("/BaseFont"): N("/Helvetica"),
        N("/Encoding"): N("/WinAnsiEncoding"),
    }))


def form_xobject(writer: PdfWriter, content: str, bbox, matrix=None, resources=None):
    stream = DecodedStreamObject()
    stream.set_data(content.encode("latin-1"))
    stream.update({N("/Type"): N("/XObject"), N("/Subtype"): N("/Form"), N("/BBox"): nums(*bbox)})
    if matrix:
        stream[N("/Matrix")] = nums(*matrix)
    if resources is not None:
        stream[N("/Resources")] = resources
    return writer._add_object(stream)


def add_annot(writer: PdfWriter, page_index: int, annot: DictionaryObject):
    ref = writer._add_object(annot)
    page = writer.pages[page_index]
    annot[N("/P")] = page.indirect_reference
    if "/Annots" not in page:
        page[N("/Annots")] = ArrayObject()
    page["/Annots"].append(ref)
    return ref


def box(writer, w, h, rgb, extra=""):
    return form_xobject(writer, f"{rgb} rg 0 0 {w} {h} re f {extra}", (0, 0, w, h))


def make_fixture(path: Path) -> Path:
    """Page 1: a form. Page 2: comments and a link. Page 3: rotated, a square. Page 4: odd /Matrix and /BBox."""
    make_text_pdf(path, pages=4)
    writer = PdfWriter(clone_from=PdfReader(str(path)))
    writer.pages[2][N("/Rotate")] = NumberObject(90)
    font = helvetica(writer)
    fields = ArrayObject()

    # Filled text field with an appearance.
    ap = form_xobject(writer, "/Tx BMC BT /Helv 14 Tf 0 0 0.6 rg 2 6 Td (Alice Example) Tj ET EMC", (0, 0, 200, 24),
                      resources=DictionaryObject({N("/Font"): DictionaryObject({N("/Helv"): font})}))
    fields.append(add_annot(writer, 0, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Widget"), N("/FT"): N("/Tx"), N("/T"): TextStringObject("name"),
        N("/V"): TextStringObject("Alice Example"), N("/Rect"): nums(72, 600, 272, 624),
        N("/DA"): TextStringObject("/Helv 14 Tf 0 g"), N("/AP"): DictionaryObject({N("/N"): ap}),
    })))
    # Check boxes: one on, one off, both with /AS states.
    for name, state, y in (("agree", "/Yes", 560), ("spam", "/Off", 520)):
        on = box(writer, 16, 16, "0 0.5 0")
        off = form_xobject(writer, "0 G 1 w 0.5 0.5 15 15 re S", (0, 0, 16, 16))
        fields.append(add_annot(writer, 0, DictionaryObject({
            N("/Type"): N("/Annot"), N("/Subtype"): N("/Widget"), N("/FT"): N("/Btn"), N("/T"): TextStringObject(name),
            N("/V"): N(state), N("/AS"): N(state), N("/Rect"): nums(72, y, 88, y + 16),
            N("/AP"): DictionaryObject({N("/N"): DictionaryObject({N("/Yes"): on, N("/Off"): off})}),
        })))
    # Text field with a value but no appearance.
    fields.append(add_annot(writer, 0, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Widget"), N("/FT"): N("/Tx"), N("/T"): TextStringObject("city"),
        N("/V"): TextStringObject("Paris"), N("/Rect"): nums(72, 450, 272, 474),
        N("/DA"): TextStringObject("/Helv 12 Tf 0 g"),
    })))
    writer._root_object[N("/AcroForm")] = writer._add_object(DictionaryObject({
        N("/Fields"): fields,
        N("/DR"): DictionaryObject({N("/Font"): DictionaryObject({N("/Helv"): font})}),
        N("/DA"): TextStringObject("/Helv 12 Tf 0 g"),
        N("/NeedAppearances"): BooleanObject(False),
    }))

    # Page 2: note with popup, highlight, square, free text, hidden square, link.
    note = add_annot(writer, 1, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Text"), N("/Rect"): nums(400, 600, 420, 620),
        N("/Contents"): TextStringObject("Check this"), N("/Open"): BooleanObject(False),
        N("/AP"): DictionaryObject({N("/N"): box(writer, 20, 20, "1 0.8 0", "0 G 0 0 20 20 re S")}),
    }))
    popup = add_annot(writer, 1, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Popup"), N("/Rect"): nums(420, 500, 560, 600),
        N("/Parent"): note, N("/Open"): BooleanObject(False),
    }))
    note.get_object()[N("/Popup")] = popup
    gs = DictionaryObject({N("/GS0"): DictionaryObject({N("/BM"): N("/Multiply")})})
    add_annot(writer, 1, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Highlight"), N("/Rect"): nums(70, 695, 250, 740),
        N("/QuadPoints"): nums(70, 740, 250, 740, 70, 695, 250, 695),
        N("/AP"): DictionaryObject({N("/N"): form_xobject(
            writer, "/GS0 gs 1 1 0 rg 0 0 180 45 re f", (0, 0, 180, 45),
            resources=DictionaryObject({N("/ExtGState"): gs}))}),
    }))
    add_annot(writer, 1, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Square"), N("/Rect"): nums(100, 300, 200, 400),
        N("/AP"): DictionaryObject({N("/N"): form_xobject(writer, "0 0 1 RG 4 w 2 2 96 96 re S", (0, 0, 100, 100))}),
    }))
    add_annot(writer, 1, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/FreeText"), N("/Rect"): nums(250, 200, 450, 230),
        N("/DA"): TextStringObject("/Helv 12 Tf 0 g"),
        N("/AP"): DictionaryObject({N("/N"): form_xobject(
            writer, "BT /Helv 16 Tf 1 0 0 rg 4 8 Td (Approved by me) Tj ET", (0, 0, 200, 30),
            resources=DictionaryObject({N("/Font"): DictionaryObject({N("/Helv"): font})}))}),
    }))
    add_annot(writer, 1, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Square"), N("/Rect"): nums(300, 400, 380, 480),
        N("/F"): NumberObject(2), N("/AP"): DictionaryObject({N("/N"): box(writer, 80, 80, "1 0 0")}),
    }))
    add_annot(writer, 1, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Link"), N("/Rect"): nums(72, 72, 200, 100),
        N("/Border"): ArrayObject([NumberObject(0)] * 3),
        N("/A"): DictionaryObject({N("/S"): N("/URI"), N("/URI"): TextStringObject("https://example.com/")}),
    }))

    # Page 3 (rotated 90): an asymmetric square, so orientation shows in the comparison.
    add_annot(writer, 2, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Square"), N("/Rect"): nums(300, 300, 420, 360),
        N("/AP"): DictionaryObject({N("/N"): box(writer, 120, 60, "0 0.6 0.6", "0.8 0 0 rg 0 0 30 60 re f")}),
    }))
    # Page 4: appearance with a rotating /Matrix and a /BBox that doesn't start at 0.
    add_annot(writer, 3, DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Stamp"), N("/Rect"): nums(200, 300, 260, 420),
        N("/AP"): DictionaryObject({N("/N"): form_xobject(
            writer, "0.2 0.2 0.8 rg 10 20 100 60 re f 0.9 0.5 0 rg 10 20 25 60 re f",
            (10, 20, 110, 80), matrix=(0, 1, -1, 0, 5, 7))}),
    }))
    writer.write(path)
    return path


@pytest.fixture
def fixture_pdf(tmp_path) -> Path:
    return make_fixture(tmp_path / "in.pdf")


def render(path: Path, number: int, forms: bool = False) -> np.ndarray:
    document = pdfium.PdfDocument(str(path))
    try:
        if forms:
            document.init_forms()
        page = document[number - 1]
        image = page.render(scale=SCALE, may_draw_forms=forms, draw_annots=True).to_pil().convert("L")
        page.close()
        return np.asarray(image, dtype=np.float32)
    finally:
        document.close()


def region(image: np.ndarray, rect, page_height: float, margin: float = 4) -> np.ndarray:
    x0, y0, x1, y1 = rect
    top = int((page_height - y1 - margin) * SCALE)
    bottom = int((page_height - y0 + margin) * SCALE)
    return image[max(0, top):bottom, max(0, int((x0 - margin) * SCALE)):int((x1 + margin) * SCALE)]


def annots(path: Path, number: int) -> list[str]:
    page = PdfReader(str(path)).pages[number - 1]
    return [str(a.get_object()["/Subtype"]) for a in page.get("/Annots", [])]


def flatten(src: Path, out: Path, *options) -> int:
    return run("pdf", "flatten", src, "-o", out, *options)


# ------------------------------------------------------------------ happy path

def test_flatten_removes_fields_and_markup_keeps_links(tmp_path, fixture_pdf, capsys):
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out) == 0
    printed = capsys.readouterr().out
    assert "flattened 4 form fields and 7 comments on 4 pages" in printed
    assert "kept 1 link" in printed
    reader = PdfReader(str(out))
    assert "/AcroForm" not in reader.trailer["/Root"]
    assert annots(out, 1) == []
    assert annots(out, 2) == ["/Link"]
    assert annots(out, 3) == [] and annots(out, 4) == []
    # The field without an appearance got one, and its value is now page text.
    assert "Paris" in reader.pages[0].extract_text()
    assert "Alice Example" in reader.pages[0].extract_text()


@pytest.mark.parametrize(("number", "rect"), [
    (1, (72, 600, 272, 624)),  # filled text field
    (1, (72, 560, 88, 576)),  # check box on
    (1, (72, 520, 88, 536)),  # check box off
    (2, (400, 600, 420, 620)),  # note
    (2, (70, 695, 250, 740)),  # highlight over text
    (2, (100, 300, 200, 400)),  # square
    (2, (250, 200, 450, 230)),  # free text
    (4, (200, 300, 260, 420)),  # stamp with a rotating /Matrix and offset /BBox
])
def test_flattened_page_looks_the_same(tmp_path, fixture_pdf, number, rect):
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out) == 0
    before, after = render(fixture_pdf, number, forms=True), render(out, number)
    a, b = region(before, rect, 792), region(after, rect, 792)
    assert a.std() > 5, "the fixture should draw something here"
    assert np.abs(a - b).mean() < 3


def test_rotated_page_looks_the_same(tmp_path, fixture_pdf):
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out) == 0
    before, after = render(fixture_pdf, 3), render(out, 3)
    assert before.shape == after.shape and before.shape[1] > before.shape[0]
    assert before.std() > 5
    assert np.abs(before - after).mean() < 1.5


def test_hidden_annotation_not_drawn(tmp_path, fixture_pdf):
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out) == 0
    area = region(render(out, 2), (300, 400, 380, 480), 792, margin=0)
    assert area.min() > 240  # still blank: the hidden red square was not drawn


def test_whole_page_matches(tmp_path, fixture_pdf):
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out) == 0
    for number in (2, 4):
        assert np.abs(render(fixture_pdf, number) - render(out, number)).mean() < 0.5


# ------------------------------------------------------------------ options

def test_pages_limits(tmp_path, fixture_pdf, capsys):
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out, "--pages", "2") == 0
    assert "flattened 5 comments on page 2" in capsys.readouterr().out
    assert annots(out, 2) == ["/Link"]
    assert len(annots(out, 1)) == 4 and annots(out, 3) == ["/Square"]
    assert "/AcroForm" in PdfReader(str(out)).trailer["/Root"]


def test_forms_only_keeps_comments(tmp_path, fixture_pdf):
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out, "--forms") == 0
    assert annots(out, 1) == []
    assert "/Square" in annots(out, 2) and "/Popup" in annots(out, 2)
    assert "/AcroForm" not in PdfReader(str(out)).trailer["/Root"]


def test_no_keep_links(tmp_path, fixture_pdf, capsys):
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out, "--no-keep-links") == 0
    assert "removed 1 link" in capsys.readouterr().out
    assert annots(out, 2) == []


def test_rasterize_gives_image_pages(tmp_path, fixture_pdf, capsys):
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out, "--rasterize", "--dpi", "72") == 0
    printed = capsys.readouterr().out
    assert "into images at 72 dpi" in printed and "no longer selectable" in printed
    reader = PdfReader(str(out))
    assert "/AcroForm" not in reader.trailer["/Root"]
    sizes = [(float(p.mediabox.width), float(p.mediabox.height)) for p in reader.pages]
    assert sizes == [(612, 792), (612, 792), (792, 612), (612, 792)]
    for page in reader.pages:
        assert not (page.extract_text() or "").strip()
        assert page.rotation == 0
        assert list(page["/Resources"]["/XObject"]) == ["/Page"]
    assert annots(out, 2) == ["/Link"]  # kept, moved with the page
    before, after = render(fixture_pdf, 3), render(out, 3)
    assert before.shape == after.shape


def test_scan_json_counts(fixture_pdf, capsys):
    assert run("pdf", "flatten", fixture_pdf, "--scan", "--json") == 0
    found = json.loads(capsys.readouterr().out)
    assert found["forms"]["total"] == 4 and found["forms"]["filled"] == 3 and found["forms"]["empty"] == 1
    assert found["forms"]["by_type"] == {"text": {"filled": 2, "empty": 0}, "checkbox": {"filled": 1, "empty": 1}}
    assert found["forms"]["no_appearance"] == 1
    assert found["annotations"]["by_type"] == {"FreeText": 1, "Highlight": 1, "Square": 3, "Stamp": 1, "Text": 1}
    assert found["annotations"]["by_page"]["2"]["Square"] == 2
    assert found["annotations"]["hidden"] == 1 and found["annotations"]["popups"] == 1
    assert found["links"] == {"total": 1, "pages": [2]}
    assert found["first_affected_page"] == 1


def test_nothing_to_flatten(tmp_path, text_pdf, capsys):
    out = tmp_path / "out.pdf"
    assert flatten(text_pdf, out) == 1
    assert "Nothing to flatten" in capsys.readouterr().err
    assert not out.exists()


def test_input_untouched_and_no_overwrite(tmp_path, fixture_pdf):
    data = fixture_pdf.read_bytes()
    out = tmp_path / "out.pdf"
    assert flatten(fixture_pdf, out) == 0
    assert flatten(fixture_pdf, out) == 1
    assert fixture_pdf.read_bytes() == data
