import csv
import io
import json
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from conftest import make_scanned_pdf, make_text_pdf, run
from doctools.pdf import inspect_pdf

A4 = (595.28, 841.89)


def _font(writer: PdfWriter, base: str, embedded: bool = False):
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/TrueType" if embedded else "/Type1"),
        NameObject("/BaseFont"): NameObject(f"/{base}"),
    })
    if embedded:
        file = DecodedStreamObject()
        file.set_data(b"not a real font program")
        font[NameObject("/FontDescriptor")] = writer._add_object(DictionaryObject({
            NameObject("/Type"): NameObject("/FontDescriptor"),
            NameObject("/FontName"): NameObject(f"/{base}"),
            NameObject("/Flags"): NumberObject(32),
            NameObject("/FontFile2"): writer._add_object(file),
        }))
    return writer._add_object(font)


def _page(writer: PdfWriter, content: str, size=(612, 792), fonts=None):
    page = writer.add_blank_page(*size)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject(k): v for k, v in (fonts or {}).items()})
    })
    stream = DecodedStreamObject()
    stream.set_data(content.encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    return page


def make_mixed_pdf(path: Path) -> Path:
    """3 A4 pages then 2 Letter pages, an embedded and a standard font, an attachment and two links."""
    writer = PdfWriter()
    helv = _font(writer, "Helvetica")
    emb = _font(writer, "ABCDEF+Gadget", embedded=True)
    for n in range(1, 6):
        size = A4 if n <= 3 else (612, 792)
        fonts = {"/F1": helv, "/F2": emb} if n == 1 else {"/F1": helv}
        _page(writer, f"BT /F1 20 Tf 72 700 Td (Page {n}) Tj ET", size, fonts)
    writer.add_attachment("notes.txt", b"hello notes")
    writer.add_annotation(0, Link(rect=(50, 50, 200, 80), url="https://example.com/a"))
    writer.add_annotation(1, Link(rect=(10, 20, 30, 40), target_page_index=4))
    writer.write(path)
    return path


def make_headings_pdf(path: Path) -> Path:
    """Two pages: a 24pt title, a 16pt section and 11pt body paragraphs (some bold)."""
    writer = PdfWriter()
    fonts = {"/F1": _font(writer, "Helvetica"), "/F2": _font(writer, "Helvetica-Bold")}
    body = " ".join(
        f"BT /F1 11 Tf 72 {y} Td (This is body text on line {i} of the paragraph) Tj ET"
        for i, y in enumerate(range(600, 540, -13), start=1)
    )
    _page(writer, "BT /F1 24 Tf 72 720 Td (Annual Report) Tj ET "
                  "BT /F1 16 Tf 72 660 Td (Introduction) Tj ET " + body
                  + " BT /F2 11 Tf 72 500 Td (Important) Tj ET BT /F1 11 Tf 140 500 Td (closing words) Tj ET"
                  + " BT /F1 11 Tf 72 470 Td (- first point) Tj ET BT /F1 11 Tf 72 457 Td (- second point) Tj ET",
          fonts=fonts)
    _page(writer, "BT /F1 16 Tf 72 720 Td (Results) Tj ET " + body, fonts=fonts)
    writer.write(path)
    return path


def make_duplicate_images_pdf(path: Path) -> Path:
    """Three pages with the same picture (separate objects, identical bytes) plus a tiny one-page image."""
    picture = Image.new("RGB", (200, 150), (200, 30, 30))
    tiny = Image.new("RGB", (10, 10), (0, 0, 255))
    picture.save(path, save_all=True, append_images=[picture.copy(), picture.copy(), tiny], quality=85)
    return path


def _json(capsys):
    return json.loads(capsys.readouterr().out)


# ---- inspect ------------------------------------------------------------------------------------

def test_size_names():
    assert inspect_pdf.size_name(210, 297) == "A4"
    assert inspect_pdf.size_name(297.0, 211.5) == "A4"
    assert inspect_pdf.size_name(215.9, 279.4) == "Letter"
    assert inspect_pdf.size_name(215.9, 355.6) == "Legal"
    assert inspect_pdf.size_name(200, 297) is None
    assert inspect_pdf.describe_size(842, 595) == "A4 landscape"
    assert inspect_pdf.ranges([1, 2, 3, 5, 7, 8]) == "1–3, 5, 7–8"


def test_inspect_groups_sizes_fonts_attachments(tmp_path, capsys):
    pdf = make_mixed_pdf(tmp_path / "mixed.pdf")
    assert run("pdf", "inspect", pdf, "--json") == 0
    info = _json(capsys)
    for key in ("file", "version", "page_count", "encrypted", "encryption", "metadata", "xmp", "page_sizes", "pages",
                "scanned_pages", "fonts", "images", "attachments", "bookmarks", "form_fields", "links",
                "javascript", "layers", "tagged"):
        assert key in info
    assert info["page_count"] == 5 and info["encrypted"] is False
    assert info["page_sizes"] == [
        {"first": 1, "last": 3, "size": "A4 portrait"},
        {"first": 4, "last": 5, "size": "Letter portrait"},
    ]
    assert info["pages"][0]["width_mm"] == 210.0 and info["pages"][3]["width_in"] == 8.5
    fonts = {f["name"]: f for f in info["fonts"]}
    assert fonts["Helvetica"]["embedded"] is False and fonts["Helvetica"]["pages"] == [1, 2, 3, 4, 5]
    assert fonts["Gadget"]["embedded"] is True and fonts["Gadget"]["subset"] is True
    assert info["attachments"] == [{"name": "notes.txt", "size": 11}]
    assert info["links"] == 2 and info["scanned_pages"] == []

    assert run("pdf", "inspect", pdf) == 0
    report = capsys.readouterr().out
    assert "1–3: A4 portrait" in report and "4–5: Letter portrait" in report
    assert "Helvetica (Type1, not embedded)" in report and "notes.txt" in report


def test_inspect_detects_scans(tmp_path, capsys, text_pdf):
    scan = make_scanned_pdf(tmp_path / "scan.pdf", pages=2)
    assert run("pdf", "inspect", scan, "--json") == 0
    info = _json(capsys)
    assert info["scanned_pages"] == [1, 2] and info["pages_without_text"] == [1, 2]
    assert info["images"]["count"] == 2 and info["images"]["filters"] == {"DCTDecode": 2}
    assert run("pdf", "inspect", text_pdf, "--json") == 0
    info = _json(capsys)
    assert info["scanned_pages"] == [] and all(p["has_text"] for p in info["pages"])


def test_inspect_encrypted_reports_permissions(encrypted_pdf, capsys):
    assert run("pdf", "inspect", encrypted_pdf, "-p", "s3cret", "--json") == 0
    info = _json(capsys)
    assert info["encrypted"] is True and "print" in info["encryption"]["allowed"] + info["encryption"]["denied"]


def test_inspect_wrong_file(tmp_path, capsys):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    assert run("pdf", "inspect", bad) == 1
    assert "Error" in capsys.readouterr().err


# ---- extract ------------------------------------------------------------------------------------

def test_extract_scan_images_are_byte_identical(tmp_path):
    scan = make_scanned_pdf(tmp_path / "scan.pdf", pages=2)
    assert run("pdf", "extract", scan, "--images", "-o", tmp_path / "out") == 0
    reader = PdfReader(str(scan))
    for n in (1, 2):
        xobjects = reader.pages[n - 1]["/Resources"]["/XObject"]
        original = next(iter(xobjects.values())).get_object()._data
        assert (tmp_path / "out" / f"p{n}-img1.jpg").read_bytes() == original


def test_extract_dedupes_and_skips_small(tmp_path, capsys):
    pdf = make_duplicate_images_pdf(tmp_path / "dup.pdf")
    assert run("pdf", "extract", pdf, "--zip", "-o", tmp_path / "x", "--json") == 0
    counts = _json(capsys)
    assert counts["images"] == 1 and counts["duplicates"] == 2 and counts["small"] == 1
    with zipfile.ZipFile(tmp_path / "x.zip") as archive:
        assert archive.namelist() == ["p1-img1.jpg"]
    assert run("pdf", "extract", pdf, "--min-size", "0", "-o", tmp_path / "all") == 0
    assert sorted(p.name for p in (tmp_path / "all").iterdir()) == ["p1-img1.jpg", "p4-img1.jpg"]


def test_extract_attachments_and_links(tmp_path):
    pdf = make_mixed_pdf(tmp_path / "mixed.pdf")
    out = tmp_path / "out"
    assert run("pdf", "extract", pdf, "-o", out) == 0
    assert (out / "attachments" / "notes.txt").read_bytes() == b"hello notes"
    rows = list(csv.reader(io.StringIO((out / "links.csv").read_text(encoding="utf-8-sig"))))
    assert rows[0] == ["page", "type", "target", "left", "bottom", "right", "top"]
    assert rows[1][:3] == ["1", "url", "https://example.com/a"] and rows[1][3:] == ["50.0", "50.0", "200.0", "80.0"]
    assert rows[2][:3] == ["2", "page", "page 5"]


def test_extract_attachment_names_are_sanitized_and_unique():
    used: set[str] = set()
    names = [inspect_pdf._unique(inspect_pdf._safe_name(n), used) for n in ["a/b.txt", "a:b.txt", "..", "x"]]
    assert names == ["a_b.txt", "a_b (2).txt", "attachment", "x"]


def test_extract_nothing_found(tmp_path, text_pdf, capsys):
    assert run("pdf", "extract", text_pdf, "--zip", "-o", tmp_path / "e") == 0
    assert "Nothing to extract" in capsys.readouterr().out
    assert not (tmp_path / "e.zip").exists()


# ---- bookmarks ----------------------------------------------------------------------------------

OUTLINE = "Intro | 1\n  Background | 2\n    Detail | 2\n  Scope | 3\nResults | 4\n\tSummary | 5\n"


def test_bookmarks_set_and_list_round_trip(tmp_path, text_pdf, capsys):
    outline = tmp_path / "outline.txt"
    outline.write_text(OUTLINE, encoding="utf-8")
    out = tmp_path / "b.pdf"
    assert run("pdf", "bookmarks", text_pdf, "--set", outline, "-o", out) == 0
    capsys.readouterr()
    assert run("pdf", "bookmarks", out, "--list") == 0
    assert capsys.readouterr().out == OUTLINE.replace("\t", "  ")
    assert run("pdf", "bookmarks", out, "--list", "--json") == 0
    entries = _json(capsys)
    assert entries[2] == {"title": "Detail", "page": 2, "level": 2}
    assert run("pdf", "inspect", out, "--json") == 0
    assert _json(capsys)["bookmarks"] == 6


def test_bookmarks_clear(tmp_path, text_pdf, capsys):
    outline = tmp_path / "o.txt"
    outline.write_text(OUTLINE, encoding="utf-8")
    assert run("pdf", "bookmarks", text_pdf, "--set", outline, "-o", tmp_path / "b.pdf") == 0
    assert run("pdf", "bookmarks", tmp_path / "b.pdf", "--clear", "-o", tmp_path / "c.pdf") == 0
    assert PdfReader(str(tmp_path / "c.pdf")).outline == []
    assert len(PdfReader(str(tmp_path / "c.pdf")).pages) == 5


@pytest.mark.parametrize("text, message", [
    ("Intro | 1\n   Odd | 2\n", "Line 2: indent with 2 spaces"),
    ("Intro | 1\n    Too deep | 2\n", "Line 2: indented more than one level"),
    ("  First | 1\n", "Line 1: the first bookmark must not be indented"),
    ("Intro | 1\n\nLate | 9\n", "Line 3: page 9 is outside 1-5"),
    ("No page here\n", "Line 1: expected 'Title | page'"),
])
def test_bookmarks_bad_outline(tmp_path, text_pdf, capsys, text, message):
    outline = tmp_path / "o.txt"
    outline.write_text(text, encoding="utf-8")
    assert run("pdf", "bookmarks", text_pdf, "--set", outline, "-o", tmp_path / "b.pdf") == 1
    assert message in capsys.readouterr().err
    assert not (tmp_path / "b.pdf").exists()


def test_bookmarks_from_headings(tmp_path, capsys):
    pdf = make_headings_pdf(tmp_path / "h.pdf")
    assert run("pdf", "bookmarks", pdf, "--from-headings", "--list") == 0
    assert capsys.readouterr().out == "Annual Report | 1\n  Introduction | 1\n  Results | 2\n"
    assert run("pdf", "bookmarks", pdf, "--from-headings", "-o", tmp_path / "o.pdf") == 0
    assert [b.title for b in inspect_pdf.read_outline(PdfReader(str(tmp_path / "o.pdf")))] == [
        "Annual Report", "Introduction", "Results"]


# ---- to-text ------------------------------------------------------------------------------------

def test_to_text_plain_has_page_separators(tmp_path, text_pdf):
    out = tmp_path / "t.txt"
    assert run("pdf", "to-text", text_pdf, "--pages", "2-3", "-o", out) == 0
    text = out.read_text(encoding="utf-8")
    assert "--- Page 2 ---\nPage 2" in text and "--- Page 3 ---\nPage 3" in text and "Page 1" not in text
    assert run("pdf", "to-text", text_pdf, "--layout", "-o", tmp_path / "l.txt") == 0
    assert "Page 5" in (tmp_path / "l.txt").read_text(encoding="utf-8")


def test_to_text_default_output_name(tmp_path, text_pdf):
    assert run("pdf", "to-text", text_pdf, "--format", "md") == 0
    assert (tmp_path / "text-text.md").exists()


def test_to_text_markdown_headings_bold_bullets(tmp_path, capsys):
    pdf = make_headings_pdf(tmp_path / "h.pdf")
    assert run("pdf", "to-text", pdf, "--format", "md", "-o", "-") == 0
    md = capsys.readouterr().out
    assert md.startswith("# Annual Report\n\n## Introduction\n\nThis is body text on line 1 of the paragraph This is body")
    assert "**Important** closing words" in md
    assert "- first point\n- second point" in md
    assert inspect_pdf._join(["inter-", "national day"]) == "international day"
    assert "\n\n---\n\n## Results\n" in md


def test_to_text_warns_on_scans(tmp_path, capsys):
    scan = make_scanned_pdf(tmp_path / "scan.pdf", pages=2)
    assert run("pdf", "to-text", scan, "-o", tmp_path / "s.txt") == 0
    err = capsys.readouterr().err
    assert "No page has any text" in err and "doctools pdf ocr" in err


def test_to_text_layout_needs_txt(tmp_path, text_pdf, capsys):
    assert run("pdf", "to-text", text_pdf, "--format", "md", "--layout") == 1
    assert "plain text only" in capsys.readouterr().err
