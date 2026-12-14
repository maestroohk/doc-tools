import json

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    TextStringObject,
)

from conftest import make_text_pdf, page_texts, run


def _font(writer):
    return writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    }))


def _stream(writer, data: bytes, extra: dict | None = None):
    stream = DecodedStreamObject()
    stream.set_data(data)
    for key, value in (extra or {}).items():
        stream[NameObject(key)] = value
    return writer._add_object(stream)


def build_pdf(path, pages: int, content, resources=None, root=None):
    """Pages whose content is content(n) (bytes) with font /F1 and extra resources."""
    writer = PdfWriter()
    font = _font(writer)
    extra = resources(writer) if resources else {}
    for n in range(1, pages + 1):
        page = writer.add_blank_page(612, 792)
        res = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        for key, value in extra.items():
            res[NameObject(key)] = value
        page[NameObject("/Resources")] = res
        page[NameObject("/Contents")] = _stream(writer, content(n))
    if root:
        root(writer)
    writer.write(path)
    return path


def xobject_names(path):
    names = []
    for page in PdfReader(str(path)).pages:
        xobjects = page["/Resources"].get("/XObject")
        names.append(sorted(xobjects.get_object().keys()) if xobjects is not None else [])
    return names


def scan(path, *extra, capsys):
    capsys.readouterr()
    assert run("pdf", "unwatermark", path, "--scan", "--json", *extra) == 0
    return json.loads(capsys.readouterr().out)


# ---------- our own watermarks ----------

@pytest.mark.parametrize("options", [
    ["--text", "CONFIDENTIAL", "--angle", "0"],
    ["--text", "CONFIDENTIAL", "--angle", "0", "--behind"],
    ["--text", "CONFIDENTIAL", "--position", "tile"],
    ["image"],
    ["image", "--behind"],
    ["image", "--position", "tile"],
])
def test_round_trip_removes_our_watermark(tmp_path, text_pdf, options, capsys):
    if options[0] == "image":
        logo = tmp_path / "logo.png"
        Image.new("RGBA", (40, 20), (200, 0, 0, 128)).save(logo)
        options = ["--image", logo, *options[1:]]
    marked, clean = tmp_path / "marked.pdf", tmp_path / "clean.pdf"
    assert run("pdf", "watermark", text_pdf, *options, "-o", marked) == 0
    capsys.readouterr()
    assert run("pdf", "unwatermark", marked, "-o", clean) == 0
    assert "Removed 5 watermarks (5 tagged blocks on pages 1-5)" in capsys.readouterr().out
    texts = page_texts(clean)
    assert texts == [f"Page {n}" for n in range(1, 6)]
    assert xobject_names(clean) == [[]] * 5
    data = PdfReader(str(clean)).pages[0].get_contents().get_data()
    assert b"Artifact" not in data and b"(Page 1)" in data


def test_round_trip_drops_image_object(tmp_path, text_pdf):
    logo = tmp_path / "logo.png"
    Image.new("RGB", (40, 20), (200, 0, 0)).save(logo)
    marked, clean = tmp_path / "marked.pdf", tmp_path / "clean.pdf"
    assert run("pdf", "watermark", text_pdf, "--image", logo, "-o", marked) == 0
    assert run("pdf", "unwatermark", marked, "-o", clean) == 0
    assert b"/Image" in marked.read_bytes()
    assert b"/Image" not in clean.read_bytes()


def test_pages_limit_removal(tmp_path, text_pdf, capsys):
    marked, clean = tmp_path / "marked.pdf", tmp_path / "clean.pdf"
    assert run("pdf", "watermark", text_pdf, "--text", "PAID", "--angle", "0", "-o", marked) == 0
    capsys.readouterr()
    assert run("pdf", "unwatermark", marked, "--pages", "2-3", "-o", clean) == 0
    assert "(2 tagged blocks on pages 2-3)" in capsys.readouterr().out
    assert ["PAID" in t for t in page_texts(clean)] == [True, False, False, True, True]


def test_scan_json_shape(tmp_path, text_pdf, capsys):
    marked = tmp_path / "marked.pdf"
    assert run("pdf", "watermark", text_pdf, "--text", "DRAFT", "--pages", "1,3", "-o", marked) == 0
    found = scan(marked, capsys=capsys)
    assert found["pages"] == 5 and found["total"] == 2
    assert found["tagged"] == {"count": 2, "pages": [1, 3], "samples": ["DRAFT"]}
    assert found["annotations"] == {"count": 0, "pages": [], "samples": []}
    assert found["layers"] == {"count": 0, "pages": [], "samples": [], "names": []}
    assert found["text"]["count"] == 0
    assert not (tmp_path / "marked-unwatermarked.pdf").exists()
    assert scan(marked, "--pages", "2", capsys=capsys)["total"] == 0


# ---------- other producers ----------

def test_watermark_annotation_is_removed(tmp_path, capsys):
    source = make_text_pdf(tmp_path / "a.pdf", pages=2)
    reader = PdfReader(str(source))
    writer = PdfWriter(clone_from=reader)
    for page in writer.pages:
        annot = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Watermark"),
            NameObject("/Rect"): ArrayObject([FloatObject(v) for v in (0, 0, 200, 50)]),
            NameObject("/Contents"): TextStringObject("SAMPLE"),
        })
        note = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Text"),
            NameObject("/Rect"): ArrayObject([FloatObject(v) for v in (300, 300, 320, 320)]),
        })
        page[NameObject("/Annots")] = ArrayObject([writer._add_object(annot), writer._add_object(note)])
    marked = tmp_path / "annot.pdf"
    writer.write(marked)

    found = scan(marked, capsys=capsys)
    assert found["annotations"] == {"count": 2, "pages": [1, 2], "samples": ["SAMPLE"]}
    clean = tmp_path / "clean.pdf"
    assert run("pdf", "unwatermark", marked, "-o", clean) == 0
    for page in PdfReader(str(clean)).pages:
        assert [a.get_object()["/Subtype"] for a in page["/Annots"]] == ["/Text"]


def _ocg_resources(writer):
    ocg = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/OCG"),
        NameObject("/Name"): TextStringObject("Watermark"),
    }))
    other = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/OCG"),
        NameObject("/Name"): TextStringObject("Notes"),
    }))
    writer._test_ocgs = (ocg, other)
    return {"/Properties": DictionaryObject({NameObject("/MC0"): ocg, NameObject("/MC1"): other})}


def _ocg_root(writer):
    ocg, other = writer._test_ocgs
    writer._root_object[NameObject("/OCProperties")] = DictionaryObject({
        NameObject("/OCGs"): ArrayObject([ocg, other]),
        NameObject("/D"): DictionaryObject({
            NameObject("/Order"): ArrayObject([ocg, other]),
            NameObject("/ON"): ArrayObject([ocg, other]),
        }),
    })


def test_watermark_layer_is_removed(tmp_path, capsys):
    marked = build_pdf(
        tmp_path / "layer.pdf", 2,
        lambda n: (f"BT /F1 24 Tf 72 700 Td (Body {n}) Tj ET\n"
                   "/OC /MC0 BDC BT /F1 60 Tf 100 400 Td (SECRET) Tj ET EMC\n"
                   "/OC /MC1 BDC BT /F1 12 Tf 72 100 Td (Note) Tj ET EMC").encode(),
        resources=_ocg_resources, root=_ocg_root,
    )
    found = scan(marked, capsys=capsys)
    assert found["layers"]["count"] == 2 and found["layers"]["names"] == ["Watermark"]
    assert found["layers"]["pages"] == [1, 2]

    clean = tmp_path / "clean.pdf"
    assert run("pdf", "unwatermark", marked, "-o", clean) == 0
    assert "Dropped layer 'Watermark'" in capsys.readouterr().out
    assert page_texts(clean) == ["Body 1\nNote", "Body 2\nNote"]
    reader = PdfReader(str(clean))
    props = reader.trailer["/Root"]["/OCProperties"]
    assert [g.get_object()["/Name"] for g in props["/OCGs"]] == ["Notes"]
    assert [g.get_object()["/Name"] for g in props["/D"]["/Order"]] == ["Notes"]
    assert list(reader.pages[0]["/Resources"]["/Properties"].keys()) == ["/MC1"]


def test_tagged_block_inside_shared_form_xobject(tmp_path, capsys):
    """A watermark drawn by a Form XObject shared by all pages: only processed pages lose it."""

    def resources(writer):
        form = _stream(writer, b"/Artifact <</Subtype /Watermark>> BDC BT /F1 50 Tf 100 300 Td (STAMP) Tj ET EMC "
                               b"BT /F1 10 Tf 10 10 Td (Footer) Tj ET", {
            "/Type": NameObject("/XObject"),
            "/Subtype": NameObject("/Form"),
            "/BBox": ArrayObject([FloatObject(v) for v in (0, 0, 612, 792)]),
            "/Resources": DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): _font(writer)})}),
        })
        return {"/XObject": DictionaryObject({NameObject("/Fm0"): form})}

    marked = build_pdf(tmp_path / "form.pdf", 3, lambda n: f"BT /F1 24 Tf 72 700 Td (Body {n}) Tj ET /Fm0 Do".encode(),
                       resources=resources)
    clean = tmp_path / "clean.pdf"
    assert run("pdf", "unwatermark", marked, "--pages", "1-2", "-o", clean) == 0
    texts = page_texts(clean)
    assert ["STAMP" in t for t in texts] == [False, False, True]
    assert all("Footer" in t and f"Body {n}" in t for n, t in enumerate(texts, 1))
    forms = [p["/Resources"]["/XObject"].raw_get("/Fm0").idnum for p in PdfReader(str(clean)).pages]
    assert forms[0] == forms[1] != forms[2]


# ---------- --text heuristic ----------

def _draft_pdf(tmp_path):
    return build_pdf(
        tmp_path / "draft.pdf", 2,
        lambda n: (f"BT /F1 24 Tf 72 700 Td (Report {n}) Tj ET\n"
                   "q 0.5 g 1 0 0 1 200 400 cm BT /F1 72 Tf 0 0 Td (D R A F T) Tj ET Q\n"
                   "BT /F1 12 Tf 72 100 Td (This is a draft) Tj ET").encode(),
    )


def test_text_match_removes_untagged_block(tmp_path, capsys):
    marked = _draft_pdf(tmp_path)
    found = scan(marked, "--text", "draft", capsys=capsys)
    assert found["text"] == {"count": 2, "pages": [1, 2], "samples": ["D R A F T"]}
    clean = tmp_path / "clean.pdf"
    assert run("pdf", "unwatermark", marked, "--text", "Draft", "-o", clean) == 0
    assert "(2 text matches on pages 1-2)" in capsys.readouterr().out
    assert page_texts(clean) == ["Report 1\nThis is a draft", "Report 2\nThis is a draft"]
    data = PdfReader(str(clean)).pages[0].get_contents().get_data()
    assert b"0.5 g" not in data and b"cm" not in data


def test_untagged_text_needs_text_option(tmp_path, capsys):
    marked = _draft_pdf(tmp_path)
    capsys.readouterr()
    assert run("pdf", "unwatermark", marked) == 1
    err = capsys.readouterr().err
    assert "No removable watermark found" in err and "--text" in err
    assert not (tmp_path / "draft-unwatermarked.pdf").exists()
    assert run("pdf", "unwatermark", marked, "--text", "CONFIDENTIAL") == 1
    assert "exactly 'CONFIDENTIAL'" in capsys.readouterr().err
