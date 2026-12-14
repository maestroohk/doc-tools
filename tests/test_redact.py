"""Redaction: finding personal data, removing text/images/annotations for real, and verifying it."""

import json
import re
import zlib
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    StreamObject,
    TextStringObject,
)

from conftest import make_text_pdf, run
from doctools.errors import DocToolsError
from doctools.pdf import redact as ops

NAME = "Jane Doe"
EMAIL = "jane.doe@example.com"
PHONE = "+44 20 7946 0958"
CARD = "4111 1111 1111 1111"
BAD_CARD = "4111 1111 1111 1112"
FORM_SECRET = "Quentin Zabrowski"
OCR_SECRET = "Ignatius"
ROTATED_SECRET = "Bartholomew"


def _font(writer):
    return writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
        NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
    }))


def _stream(writer, data: bytes, **entries):
    stream = DecodedStreamObject()
    stream.set_data(data)
    for key, value in entries.items():
        stream[NameObject(f"/{key}")] = value
    return writer._add_object(stream)


def _kerned(text: str) -> str:
    """'Contact' -> [(Con) -15 (tact)]: TJ arrays with kerning between pieces."""
    pieces = re.findall(r".{1,3}", text)
    out = []
    for i, piece in enumerate(pieces):
        escaped = piece.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        out.append(f"({escaped})")
        if i < len(pieces) - 1:
            out.append("-12" if i % 2 else "8")
    return "[" + " ".join(out) + "] TJ"


IMAGE_PX = 100  # the test image is 100 x 100 pixels drawn as 200 x 200 pt at (300, 300)


def _pattern_image() -> Image.Image:
    image = Image.new("RGB", (IMAGE_PX, IMAGE_PX))
    for y in range(IMAGE_PX):
        for x in range(IMAGE_PX):
            image.putpixel((x, y), ((x * 2) % 256, (y * 2) % 256, 128))
    return image


def make_sensitive_pdf(path: Path) -> Path:
    writer = PdfWriter()
    font = _font(writer)

    # Page 1: kerned text, a Form XObject with text, an annotation over the name.
    page = writer.add_blank_page(width=612, height=792)
    form = _stream(
        writer,
        f"BT /F1 12 Tf 0 0 Td (Signed by {FORM_SECRET} today) Tj ET".encode(),
        Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
        BBox=ArrayObject([FloatObject(v) for v in (-10, -10, 400, 30)]),
        Resources=DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}),
    )
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        NameObject("/XObject"): DictionaryObject({NameObject("/Fm1"): form}),
    })
    lines = [
        f"Contact {NAME} at {EMAIL} today.",
        f"Phone {PHONE} or card {CARD} please.",
        f"Invoice 2023, page 3 of 12, ref {BAD_CARD} only.",
    ]
    content = ["BT /F1 12 Tf 72 700 Td 16 TL"]
    for line in lines:
        content.append(_kerned(line) + " T*")
    content.append("ET")
    content.append("q 1 0 0 1 72 600 cm /Fm1 Do Q")
    # A rule fully inside the email box's area later on, and one long rule across the page.
    content.append("0 0 0 RG 0.5 w 72 560 m 540 560 l S")
    page[NameObject("/Contents")] = _stream(writer, "\n".join(content).encode())

    # Page 2: /Rotate 90 with text drawn upright for the viewer.
    page2 = writer.add_blank_page(width=612, height=792)
    page2[NameObject("/Rotate")] = NumberObject(90)
    page2[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    # Rotate 90 clockwise on screen, so text drawn rotated 90 counter-clockwise reads normally.
    page2[NameObject("/Contents")] = _stream(
        writer, f"BT /F1 14 Tf 0 1 -1 0 300 100 Tm (Witness {ROTATED_SECRET} signed here) Tj ET".encode())

    # Page 3: an image with a known pattern, and an invisible OCR text layer over it.
    page3 = writer.add_blank_page(width=612, height=792)
    image = _pattern_image()
    img = StreamObject()
    img._data = zlib.compress(image.tobytes())
    img.update({
        NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(IMAGE_PX), NameObject("/Height"): NumberObject(IMAGE_PX),
        NameObject("/ColorSpace"): NameObject("/DeviceRGB"), NameObject("/BitsPerComponent"): NumberObject(8),
        NameObject("/Filter"): NameObject("/FlateDecode"),
    })
    page3[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        NameObject("/XObject"): DictionaryObject({NameObject("/Im1"): writer._add_object(img)}),
    })
    page3[NameObject("/Contents")] = _stream(writer, (
        "q 200 0 0 200 300 300 cm /Im1 Do Q\n"
        f"BT 3 Tr /F1 20 Tf 310 450 Td (Patient {OCR_SECRET} Smith) Tj ET\n"
        "BT /F1 12 Tf 72 100 Td (Visible footer text) Tj ET"
    ).encode())

    writer.add_metadata({"/Author": NAME, "/Title": f"Notes about {NAME}"})
    writer.write(path)
    return path


def add_annotation_over(path: Path, page_number: int, rect, contents: str) -> None:
    reader = PdfReader(str(path))
    writer = PdfWriter(clone_from=reader)
    annot = DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"),
        NameObject("/Subtype"): NameObject("/Square"),
        NameObject("/Rect"): ArrayObject([FloatObject(v) for v in rect]),
        NameObject("/Contents"): TextStringObject(contents),
    })
    writer.pages[page_number - 1][NameObject("/Annots")] = ArrayObject([writer._add_object(annot)])
    writer.write(path)


@pytest.fixture
def sensitive(tmp_path: Path) -> Path:
    path = make_sensitive_pdf(tmp_path / "sensitive.pdf")
    return path


# ---------------------------------------------------------------- helpers

def find(path: Path, **kwargs) -> ops.FindResult:
    return ops.find_sensitive(PdfReader(str(path)), path, **kwargs)


def words(path: Path, page: int):
    import pdfplumber

    with pdfplumber.open(str(path)) as pdf:
        return pdf.pages[page - 1].extract_words()


def all_text(path: Path) -> str:
    import pdfplumber

    with pdfplumber.open(str(path)) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages)


def raw_streams(path: Path) -> bytes:
    """Every stream of the file, decompressed, plus the raw file."""
    reader = PdfReader(str(path))
    parts = [path.read_bytes()]
    for gen in reader.xref.values():
        for idnum in gen:
            obj = reader.get_object(idnum)
            if isinstance(obj, StreamObject):
                parts.append(obj.get_data())
            elif obj is not None:
                parts.append(repr(obj).encode("utf-8", "replace"))
    for idnum in getattr(reader, "xref_objStm", {}):
        parts.append(repr(reader.get_object(idnum)).encode("utf-8", "replace"))
    return b"\n".join(parts)


def boxes_for(path: Path, *texts: str, pages=None) -> list[dict]:
    found = find(path, kinds=[], terms=list(texts), pages=pages)
    return found.all_boxes()


def write_boxes(tmp_path: Path, boxes: list[dict]) -> Path:
    path = tmp_path / "boxes.json"
    path.write_text(json.dumps(boxes), encoding="utf-8")
    return path


# ---------------------------------------------------------------- find-sensitive

def test_find_each_kind(sensitive):
    result = find(sensitive, kinds=list(ops.PATTERN_KINDS), terms=[NAME])
    by_kind = {}
    for m in result.matches:
        by_kind.setdefault(m.kind, []).append(m)
    assert [m.text for m in by_kind["email"]] == [EMAIL]
    assert [m.text for m in by_kind["phone"]] == [PHONE]
    assert [m.text for m in by_kind["card"]] == [CARD]
    assert [m.text for m in by_kind["term"]][:1] == [NAME]
    # Years, page numbers and the Luhn-invalid card are not flagged.
    flagged = " ".join(m.text for m in result.matches)
    assert "2023" not in flagged and BAD_CARD not in flagged
    assert not any(m.text in ("3", "12", "3 of 12") for m in result.matches)
    assert result.no_text_pages == []


def test_find_boxes_match_words(sensitive):
    result = find(sensitive, kinds=["email"])
    (match,) = result.matches
    (box,) = match.boxes
    word = next(w for w in words(sensitive, 1) if EMAIL in w["text"])
    # Fractions of a 612 x 792 page, top-left origin, a little padding.
    assert box["x"] * 612 == pytest.approx(word["x0"], abs=1.5)
    assert box["y"] * 792 == pytest.approx(word["top"], abs=2)
    assert (box["x"] + box["w"]) * 612 == pytest.approx(word["x1"] if word["text"] == EMAIL else word["x1"], abs=1.5)
    assert match.page == 1


def test_luhn_and_iban_checks():
    assert ops.luhn_ok("4111111111111111")
    assert not ops.luhn_ok("4111111111111112")
    assert ops.iban_ok("GB82 WEST 1234 5698 7654 32")
    assert not ops.iban_ok("GB82 WEST 1234 5698 7654 33")
    found = ops._candidates("IBAN GB82 WEST 1234 5698 7654 32 and DE00 1234 5678 9012 3456 78, SSN 123-45-6789, "
                            "on 12 March 2024 or 2024-03-12, see https://example.org/x.", ops.PATTERN_KINDS, [], [])
    text = "IBAN GB82 WEST 1234 5698 7654 32 and DE00 1234 5678 9012 3456 78, SSN 123-45-6789, on 12 March 2024 or 2024-03-12, see https://example.org/x."
    got = {(kind, text[a:b]) for a, b, kind in found}
    assert ("iban", "GB82 WEST 1234 5698 7654 32") in got
    assert not any(k == "iban" and v.startswith("DE00") for k, v in got)
    assert ("ssn", "123-45-6789") in got
    assert ("date", "12 March 2024") in got and ("date", "2024-03-12") in got
    assert ("url", "https://example.org/x") in got
    # Plain years and page numbers are not phone numbers.
    assert ops._candidates("In 2019 and 2020, page 3 of 12, total 1.234.567", ["phone"], [], []) == []


def test_find_reports_scanned_pages(tmp_path):
    from conftest import make_scanned_pdf

    path = make_scanned_pdf(tmp_path / "scan.pdf", pages=2)
    result = find(path)
    assert result.matches == [] and result.no_text_pages == [1, 2]
    assert run("pdf", "find-sensitive", path) == 0


def test_find_cli_json(sensitive, capsys):
    assert run("pdf", "find-sensitive", sensitive, "--json", "--patterns", "email,card") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["counts"] == {"email": 1, "card": 1}
    assert all(set(b) == {"x", "y", "w", "h"} for m in data["matches"] for b in m["boxes"])


def test_find_bad_pattern_is_an_error(sensitive, capsys):
    assert run("pdf", "find-sensitive", sensitive, "--patterns", "emails") == 1
    assert run("pdf", "find-sensitive", sensitive, "--regex", "([a-z") == 1


# ---------------------------------------------------------------- redact

def test_redact_removes_exactly_the_covered_words(sensitive, tmp_path):
    boxes = boxes_for(sensitive, EMAIL, NAME, pages=[1])
    out = tmp_path / "out.pdf"
    before = {w["text"]: w for w in words(sensitive, 1)}
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, boxes), "-o", out) == 0
    after = {w["text"]: w for w in words(out, 1)}
    text = all_text(out)
    assert EMAIL not in text and NAME not in text and "Jane" not in text
    # Neighbouring words are still there, at the same place.
    for word in ("Contact", "at", "today.", "Phone", "please.", "Invoice"):
        assert word in after, word
        assert after[word]["x0"] == pytest.approx(before[word]["x0"], abs=0.5)
        assert after[word]["top"] == pytest.approx(before[word]["top"], abs=0.5)
    # Not in any stream or string either.
    blob = raw_streams(out)
    for secret in (EMAIL, NAME, "jane.doe"):
        assert secret.encode() not in blob
        assert secret.encode("utf-16-be") not in blob


def test_redact_form_xobject_text(sensitive, tmp_path):
    boxes = boxes_for(sensitive, FORM_SECRET)
    assert boxes
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, boxes), "-o", out) == 0
    text = all_text(out)
    assert FORM_SECRET not in text and "Zabrowski" not in text
    assert "Signed by" in text and "today" in text
    assert b"Zabrowski" not in raw_streams(out)


def test_redact_rotated_page(sensitive, tmp_path):
    boxes = boxes_for(sensitive, ROTATED_SECRET)
    (box,) = boxes
    assert box["page"] == 2
    # Visible page is landscape (792 x 612): text is upright, near the left.
    assert box["w"] > box["h"]
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, boxes), "-o", out) == 0
    text = all_text(out)
    assert ROTATED_SECRET not in text and "Witness" in text and "signed here" in text
    # The drawn box lands on the same place the text was (render and look at it).
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(out))
    image = pdf[1].render(scale=1).to_pil().convert("L")
    pdf.close()
    cx = int((box["x"] + box["w"] / 2) * image.width)
    cy = int((box["y"] + box["h"] / 2) * image.height)
    assert image.width > image.height
    assert image.getpixel((cx, cy)) < 30


def test_redact_invisible_ocr_text_and_image(sensitive, tmp_path):
    # Box over the left half of the image (x 300-400, y 300-500 in points) on page 3.
    box = {"page": 3, "x": 300 / 612, "y": (792 - 500) / 792, "w": 100 / 612, "h": 200 / 792}
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, [box]), "-o", out) == 0
    text = all_text(out)
    assert OCR_SECRET not in text and "Patient" not in text
    assert "Visible footer text" in text
    assert OCR_SECRET.encode() not in raw_streams(out)
    # The pixels under the box are black, the others unchanged.
    reader = PdfReader(str(out))
    images = list(reader.pages[2].images)
    assert len(images) == 1
    pixels = images[0].image.convert("RGB")
    original = _pattern_image()
    assert pixels.size == original.size
    for x, y in ((0, 0), (10, 50), (49, 99)):
        assert pixels.getpixel((x, y)) == (0, 0, 0)
    for x, y in ((51, 0), (75, 50), (99, 99)):
        assert pixels.getpixel((x, y)) == original.getpixel((x, y))


def test_redact_white_fill_and_label(sensitive, tmp_path):
    box = {"page": 3, "x": 300 / 612, "y": (792 - 500) / 792, "w": 100 / 612, "h": 200 / 792}
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, [box]), "--fill", "white",
               "--label", "REDACTED", "-o", out) == 0
    pixels = list(PdfReader(str(out)).pages[2].images)[0].image.convert("RGB")
    assert pixels.getpixel((10, 10)) == (255, 255, 255)
    assert "REDACTED" in all_text(out)


def test_redact_removes_annotation_and_scrubs_metadata(sensitive, tmp_path):
    boxes = boxes_for(sensitive, NAME, pages=[1])
    b = boxes[0]
    # Annotation rectangle over the name, in user space (page 1 is not rotated).
    rect = (b["x"] * 612, 792 - (b["y"] + b["h"]) * 792, (b["x"] + b["w"]) * 612, 792 - b["y"] * 792)
    add_annotation_over(sensitive, 1, rect, f"Note: this is {NAME}")
    assert PdfReader(str(sensitive)).metadata["/Author"] == NAME
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, boxes), "-o", out) == 0
    reader = PdfReader(str(out))
    assert "/Annots" not in reader.pages[0]
    assert not reader.metadata or "/Author" not in reader.metadata
    assert NAME.encode() not in raw_streams(out)


def test_redact_without_scrub_still_removes_name_from_metadata(sensitive, tmp_path):
    boxes = boxes_for(sensitive, NAME, pages=[1])
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, boxes), "--no-scrub", "-o", out) == 0
    metadata = PdfReader(str(out)).metadata
    assert metadata["/Title"] == "Notes about [redacted]"
    assert NAME.encode() not in raw_streams(out)


def test_redact_summary(sensitive, tmp_path, capsys):
    boxes = boxes_for(sensitive, EMAIL, pages=[1]) + [
        {"page": 3, "x": 300 / 612, "y": (792 - 500) / 792, "w": 100 / 612, "h": 200 / 792}]
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, boxes), "-o", out) == 0
    line = capsys.readouterr().out.strip().splitlines()[-1]
    assert line.startswith(f"Saved {out} (redacted 2 areas on 2 pages; removed ")
    assert "1 image region" in line and line.endswith("verified)")


def test_vector_paths(sensitive, tmp_path):
    # A box over a part of the long rule at y=560: partly covered, so kept and reported.
    box = {"page": 1, "x": 100 / 612, "y": (792 - 565) / 792, "w": 50 / 612, "h": 10 / 792}
    out = tmp_path / "out.pdf"
    result = ops.redact(PdfReader(str(sensitive)), sensitive, out, [box])
    assert result.paths_partial == 1 and result.paths_removed == 0
    # A box over the whole rule: removed.
    box = {"page": 1, "x": 60 / 612, "y": (792 - 565) / 792, "w": 500 / 612, "h": 10 / 792}
    out2 = tmp_path / "out2.pdf"
    result = ops.redact(PdfReader(str(sensitive)), sensitive, out2, [box])
    assert result.paths_removed == 1


def test_verification_failure_deletes_output(sensitive, tmp_path, monkeypatch):
    boxes = boxes_for(sensitive, EMAIL, pages=[1])
    out = tmp_path / "out.pdf"
    # Simulate a redaction that leaves the text in: the walker finds the glyphs but keeps them.
    original = ops._Walker._show

    def keep_everything(self, items, st, tm):
        new, tm_after, removed = original(self, items, st, tm)
        return (new, tm_after, removed) if self.verify else (items, tm_after, False)

    monkeypatch.setattr(ops._Walker, "_show", keep_everything)
    with pytest.raises(DocToolsError, match="could not be verified"):
        ops.redact(PdfReader(str(sensitive)), sensitive, out, boxes)
    assert not out.exists()
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, boxes), "-o", out) == 1
    assert not out.exists()



def test_rasterize(sensitive, tmp_path, capsys):
    boxes = boxes_for(sensitive, EMAIL, pages=[1])
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, boxes), "--rasterize", "--dpi", "100",
               "-o", out) == 0
    summary = capsys.readouterr().out
    assert "no longer selectable" in summary and "verified" in summary
    reader = PdfReader(str(out))
    assert (reader.pages[0].extract_text() or "").strip() == ""
    assert "Bartholomew" in (reader.pages[1].extract_text() or "")  # other pages untouched
    assert EMAIL.encode() not in raw_streams(out)


def test_find_and_redact_in_one_go(sensitive, tmp_path, capsys):
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--find", "--patterns", "email,phone,card", "--terms", NAME,
               "--all-matches", "-o", out) == 0
    assert "verified" in capsys.readouterr().out
    text = all_text(out)
    for secret in (EMAIL, PHONE, CARD, NAME):
        assert secret not in text
    assert BAD_CARD in text and "Invoice 2023" in text
    # --find without --all-matches is refused.
    assert run("pdf", "redact", sensitive, "--find", "-o", tmp_path / "x.pdf") == 1


def test_bad_boxes_are_errors(sensitive, tmp_path):
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, [{"page": 9, "x": 0, "y": 0, "w": 1, "h": 1}]),
               "-o", out) == 1
    assert run("pdf", "redact", sensitive, "--boxes", write_boxes(tmp_path, [{"page": 1, "x": "a"}]), "-o", out) == 1
    assert run("pdf", "redact", sensitive, "-o", out) == 1
    assert not out.exists()


def test_plain_text_pdf_redaction(tmp_path):
    path = make_text_pdf(tmp_path / "plain.pdf", pages=2)
    boxes = boxes_for(path, "Page 2")
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", path, "--boxes", write_boxes(tmp_path, boxes), "-o", out) == 0
    texts = [p.extract_text().strip() for p in PdfReader(str(out)).pages]
    assert texts == ["Page 1", ""]


def test_encrypted_input(encrypted_pdf, tmp_path):
    reader = PdfReader(str(encrypted_pdf))
    reader.decrypt("s3cret")
    boxes = ops.find_sensitive(reader, encrypted_pdf, "s3cret", kinds=[], terms=["Page 3"]).all_boxes()
    assert [b["page"] for b in boxes] == [3]
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", encrypted_pdf, "-p", "s3cret", "--boxes", write_boxes(tmp_path, boxes), "-o", out) == 0
    texts = [p.extract_text().strip() for p in PdfReader(str(out)).pages]
    assert texts == ["Page 1", "Page 2", "", "Page 4", "Page 5"]


def _image_page_pdf(path: Path, kind: str) -> Path:
    """One page with a 40 x 40 white image at (100, 100)-(300, 300): inline, JPEG or with a soft mask."""
    import io

    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=400)
    resources = DictionaryObject()
    if kind == "inline":
        data = bytes([200]) * (40 * 40)
        content = b"q 200 0 0 200 100 100 cm BI /W 40 /H 40 /CS /G /BPC 8 ID " + data + b" EI Q"
    else:
        img = StreamObject()
        if kind == "jpeg":
            buffer = io.BytesIO()
            Image.new("RGB", (40, 40), (200, 200, 200)).save(buffer, "JPEG", quality=95)
            img._data = buffer.getvalue()
            img[NameObject("/Filter")] = NameObject("/DCTDecode")
            img[NameObject("/ColorSpace")] = NameObject("/DeviceRGB")
        else:
            img._data = zlib.compress(bytes([200]) * (40 * 40))
            img[NameObject("/Filter")] = NameObject("/FlateDecode")
            img[NameObject("/ColorSpace")] = NameObject("/DeviceGray")
            mask = StreamObject()
            mask._data = zlib.compress(bytes(range(40)) * 40)
            mask.update({
                NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/Width"): NumberObject(40), NameObject("/Height"): NumberObject(40),
                NameObject("/ColorSpace"): NameObject("/DeviceGray"), NameObject("/BitsPerComponent"): NumberObject(8),
                NameObject("/Filter"): NameObject("/FlateDecode"),
            })
            img[NameObject("/SMask")] = writer._add_object(mask)
        img.update({
            NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(40), NameObject("/Height"): NumberObject(40),
            NameObject("/BitsPerComponent"): NumberObject(8),
        })
        resources[NameObject("/XObject")] = DictionaryObject({NameObject("/Im1"): writer._add_object(img)})
        content = b"q 200 0 0 200 100 100 cm /Im1 Do Q"
    page[NameObject("/Resources")] = resources
    page[NameObject("/Contents")] = _stream(writer, content)
    writer.write(path)
    return path


@pytest.mark.parametrize("kind", ["inline", "jpeg", "smask"])
def test_other_images(tmp_path, kind):
    path = _image_page_pdf(tmp_path / f"{kind}.pdf", kind)
    # Cover the bottom-left quarter of the image: x 100-200, y 100-200 in points.
    box = {"page": 1, "x": 100 / 400, "y": (400 - 200) / 400, "w": 100 / 400, "h": 100 / 400}
    out = tmp_path / "out.pdf"
    result = ops.redact(PdfReader(str(path)), path, out, [box])
    assert result.verified and result.image_regions == 1
    (image,) = list(PdfReader(str(out)).pages[0].images)
    pixels = image.image.convert("L") if kind != "smask" else image.image.getchannel(0)
    assert pixels.getpixel((5, 35)) == 0  # bottom-left: under the box
    assert abs(pixels.getpixel((35, 5)) - 200) <= 3  # top-right: unchanged
    if kind == "smask":
        alpha = image.image.getchannel("A")
        assert alpha.getpixel((5, 35)) == 255 and alpha.getpixel((35, 5)) == 35


def _has_tesseract() -> bool:
    from doctools.pdf import ocr

    try:
        ocr.find_tesseract()
        return True
    except DocToolsError:
        return False


@pytest.mark.skipif(not _has_tesseract(), reason="Tesseract is not installed")
def test_redact_real_ocr_layer(tmp_path):
    from conftest import make_scanned_pdf

    scan = make_scanned_pdf(tmp_path / "scan.pdf", pages=1)
    searchable = tmp_path / "ocr.pdf"
    assert run("pdf", "ocr", scan, "-o", searchable) == 0
    out = tmp_path / "out.pdf"
    assert run("pdf", "redact", searchable, "--find", "--patterns", "custom", "--terms", "Invoice number",
               "--all-matches", "-o", out) == 0
    text = all_text(out)
    assert "Invoice" not in text and "Total amount due" in text
