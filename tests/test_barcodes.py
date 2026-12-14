import csv
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from conftest import _font, make_text_pdf, run
from doctools.errors import DocToolsError
from doctools.pdf import barcodes

zxingcpp = pytest.importorskip("zxingcpp")

DPI = 150
SIZE = (int(8.5 * DPI), 11 * DPI)


def code_image(text: str, kind: str = "qr", scale: int = 4) -> Image.Image:
    fmt = zxingcpp.BarcodeFormat.QRCode if kind == "qr" else zxingcpp.BarcodeFormat.Code128
    if hasattr(zxingcpp, "create_barcode"):
        array = np.asarray(zxingcpp.create_barcode(text, fmt).to_image(scale=scale))
    else:  # zxing-cpp 2.x
        width = 116 * scale // 4 if kind == "qr" else 400
        array = zxingcpp.write_barcode(fmt, text, width=width, height=width if kind == "qr" else 120, quiet_zone=10)
        array = np.asarray(array)
    return Image.fromarray(array.astype(np.uint8)).convert("RGB")


def text_page(label: str) -> Image.Image:
    """A scanned-looking page of text (several lines, enough ink not to count as blank)."""
    image = Image.new("RGB", SIZE, (250, 248, 240))
    draw = ImageDraw.Draw(image)
    for line in range(8):
        draw.text((int(0.8 * DPI), int((0.8 + 0.6 * line) * DPI)), f"{label} line {line + 1} of the letter",
                  fill=(10, 10, 10), font=_font(DPI // 4))
    return image


def blank_page(specks: bool = True) -> Image.Image:
    image = Image.new("RGB", SIZE, (250, 248, 240))
    if specks:  # scanner dust and a dark border shadow, which must not count as content
        draw = ImageDraw.Draw(image)
        for x, y in [(300, 400), (900, 1200), (600, 800)]:
            draw.ellipse((x, y, x + 3, y + 3), fill=(40, 40, 40))
        draw.rectangle((0, 0, SIZE[0], 25), fill=(30, 30, 30))
    return image


def cover_page(text: str, kind: str = "qr", at=(150, 200)) -> Image.Image:
    image = Image.new("RGB", SIZE, (250, 248, 240))
    image.paste(code_image(text, kind), at)
    return image


def image_pdf(path: Path, pages: list[Image.Image]) -> Path:
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=DPI, quality=92)
    return path


@pytest.fixture
def coded_pdf(tmp_path):
    page1 = text_page("Intro")
    page2 = Image.new("RGB", SIZE, (250, 248, 240))
    page2.paste(code_image("INV-2024-001"), (150, 200))
    page2.paste(code_image("ABC-123", "code128"), (500, 1200))
    page3 = text_page("Other")
    page3.paste(code_image("https://example.com/x?y=1"), (900, 1300))
    return image_pdf(tmp_path / "coded.pdf", [page1, page2, page3])


# ---------- barcodes ----------

def test_find_codes_text_format_page_position(coded_pdf):
    codes = barcodes.find_codes(coded_pdf)
    assert [(c.page, c.format, c.text) for c in codes] == [
        (2, "QR Code", "INV-2024-001"),
        (2, "Code 128", "ABC-123"),
        (3, "QR Code", "https://example.com/x?y=1"),
    ]
    qr = codes[0]
    # Pasted at (150, 200) px on a 1275 x 1650 px page; the symbol starts after a quiet zone.
    assert 0.10 < qr.x < 0.17 and 0.11 < qr.y < 0.17
    assert 0.03 < qr.w < 0.12 and 0.02 < qr.h < 0.10
    bar = codes[1]
    assert 0.38 < bar.x < 0.45 and 0.72 < bar.y < 0.76 and bar.w > 0.15


def test_barcodes_json_and_pages(coded_pdf, capsys):
    assert run("pdf", "barcodes", coded_pdf, "--pages", "3", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data) == 1 and data[0]["page"] == 3 and data[0]["text"] == "https://example.com/x?y=1"
    assert set(data[0]) == {"page", "format", "text", "x", "y", "w", "h"}


def test_barcodes_formats_filter(coded_pdf, capsys):
    assert run("pdf", "barcodes", coded_pdf, "--formats", "code128", "--json") == 0
    assert [c["text"] for c in json.loads(capsys.readouterr().out)] == ["ABC-123"]


def test_barcodes_unknown_format(coded_pdf, capsys):
    assert run("pdf", "barcodes", coded_pdf, "--formats", "qr,nonsense") == 1
    assert "Unknown barcode format 'nonsense'" in capsys.readouterr().err


def test_barcodes_csv_file_and_stdout(tmp_path, coded_pdf, capsys):
    out = tmp_path / "codes.csv"
    assert run("pdf", "barcodes", coded_pdf, "--csv", "-o", out) == 0
    rows = list(csv.DictReader(out.open(encoding="utf-8-sig")))
    assert [r["text"] for r in rows] == ["INV-2024-001", "ABC-123", "https://example.com/x?y=1"]
    assert rows[1]["format"] == "Code 128" and rows[1]["page"] == "2"
    assert run("pdf", "barcodes", coded_pdf, "--csv", "-o", out) == 1  # refuses to overwrite
    capsys.readouterr()
    assert run("pdf", "barcodes", coded_pdf, "--csv", "--pages", "2") == 0
    assert capsys.readouterr().out.splitlines()[0] == "page,format,text,x,y,w,h"


def test_barcodes_table(coded_pdf, capsys):
    assert run("pdf", "barcodes", coded_pdf) == 0
    captured = capsys.readouterr()
    assert "INV-2024-001" in captured.out and "Found 3 codes on 3 pages" in captured.out
    assert "page 3 of 3" in captured.err


def test_barcodes_nothing_found(tmp_path, capsys):
    pdf = make_text_pdf(tmp_path / "plain.pdf", pages=2)
    assert run("pdf", "barcodes", pdf) == 0
    assert "No barcodes or QR codes found" in capsys.readouterr().out
    assert run("pdf", "barcodes", pdf, "--json") == 0
    assert json.loads(capsys.readouterr().out) == []


def test_small_code_on_scan_found_by_retry(tmp_path):
    page = Image.new("RGB", SIZE, (250, 248, 240))
    page.paste(code_image("TINY-42", scale=1), (600, 600))
    pdf = image_pdf(tmp_path / "tiny.pdf", [page])
    codes = barcodes.find_codes(pdf, dpi=72)
    assert [c.text for c in codes] == ["TINY-42"]


# ---------- split-stack: blank pages ----------

@pytest.fixture
def blank_stack(tmp_path):
    pages = [text_page("A1"), text_page("A2"), blank_page(), text_page("B1"), blank_page(), blank_page(False),
             text_page("C1"), text_page("C2"), blank_page()]
    return image_pdf(tmp_path / "stack.pdf", pages)


def _zip_pages(path):
    from pypdf import PdfReader
    import io

    with zipfile.ZipFile(path) as archive:
        return {name: len(PdfReader(io.BytesIO(archive.read(name))).pages) for name in archive.namelist()}


def test_split_blank_drops_separators(tmp_path, blank_stack, capsys):
    out = tmp_path / "docs"
    assert run("pdf", "split-stack", blank_stack, "-o", out) == 0
    from pypdf import PdfReader

    names = sorted(p.name for p in out.iterdir())
    assert names == ["stack-part01.pdf", "stack-part02.pdf", "stack-part03.pdf"]
    assert [len(PdfReader(out / n).pages) for n in names] == [2, 1, 2]


def test_split_blank_plan_json(blank_stack, capsys):
    assert run("pdf", "split-stack", blank_stack, "--dry-run", "--json") == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["pages"] == 9 and plan["separators"] == [3, 5, 6, 9]
    assert [(p["name"], p["pages"], p["separator"]) for p in plan["parts"]] == [
        ("stack-part01.pdf", [1, 2], None),
        ("stack-part02.pdf", [4], 3),
        ("stack-part03.pdf", [7, 8], 5),
    ]
    assert plan["parts"][2]["ranges"] == "7-8"


def test_split_blank_keep_separators_zip(tmp_path, blank_stack, capsys):
    out = tmp_path / "docs.zip"
    assert run("pdf", "split-stack", blank_stack, "--keep-separators", "--zip", "-o", out) == 0
    assert _zip_pages(out) == {"stack-part01.pdf": 2, "stack-part02.pdf": 2, "stack-part03.pdf": 4}
    assert "Saved" in capsys.readouterr().out


def test_split_blank_none_found(tmp_path, capsys):
    pdf = image_pdf(tmp_path / "full.pdf", [text_page("A"), text_page("B")])
    assert run("pdf", "split-stack", pdf, "-o", tmp_path / "x") == 1
    assert "No blank pages found" in capsys.readouterr().err
    assert not (tmp_path / "x").exists()


def test_vector_text_pages_are_not_blank(tmp_path):
    import pypdfium2 as pdfium

    pdf = make_text_pdf(tmp_path / "t.pdf", pages=1)
    doc = pdfium.PdfDocument(str(pdf))
    # Even a single heading line ('Page 1') is well above the default threshold.
    assert barcodes.ink_fraction(doc[0]) > 0.2
    doc.close()
    pdf = image_pdf(tmp_path / "b.pdf", [blank_page()])
    doc = pdfium.PdfDocument(str(pdf))
    assert barcodes.ink_fraction(doc[0]) < 0.02
    doc.close()


# ---------- split-stack: code cover sheets ----------

@pytest.fixture
def code_stack(tmp_path):
    pages = [
        cover_page("Invoice 7/2024"), text_page("I1"), text_page("I2"),
        cover_page("BATCH-9", "code128"), text_page("B1"),
        cover_page("Invoice 7/2024"), text_page("J1"),
        cover_page("Contract: Acme"), cover_page("NOTE-1"), text_page("K1"),
    ]
    return image_pdf(tmp_path / "codes.pdf", pages)


def test_split_code_named_from_code(tmp_path, code_stack, capsys):
    assert run("pdf", "split-stack", code_stack, "--at", "code", "--name-from-code", "--dry-run", "--json") == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["separators"] == [1, 4, 6, 8, 9]
    # Unsafe characters replaced, repeated names numbered, the empty part between two cover sheets skipped.
    assert [(p["name"], p["pages"], p["code"]) for p in plan["parts"]] == [
        ("Invoice 7_2024.pdf", [2, 3], "Invoice 7/2024"),
        ("BATCH-9.pdf", [5], "BATCH-9"),
        ("Invoice 7_2024-2.pdf", [7], "Invoice 7/2024"),
        ("NOTE-1.pdf", [10], "NOTE-1"),
    ]


def test_split_code_pattern_and_keep(tmp_path, code_stack, capsys):
    out = tmp_path / "docs"
    assert run("pdf", "split-stack", code_stack, "--at", "code", "--pattern", "^Invoice", "--keep-separators", "-o", out) == 0
    from pypdf import PdfReader

    # Only the two invoice sheets split; other cover sheets stay inside the documents.
    names = sorted(p.name for p in out.iterdir())
    assert names == ["codes-part01.pdf", "codes-part02.pdf"]
    assert [len(PdfReader(out / n).pages) for n in names] == [5, 5]


def test_split_code_none_matching(tmp_path, code_stack, capsys):
    assert run("pdf", "split-stack", code_stack, "--at", "code", "--pattern", "^ZZZ", "--dry-run") == 1
    assert "No pages with a barcode or QR code matching '^ZZZ'" in capsys.readouterr().err


def test_split_custom_names(tmp_path, code_stack, capsys):
    names = tmp_path / "names.json"
    names.write_text(json.dumps(["First", "a/b", "First", ""]), encoding="utf-8")
    out = tmp_path / "n.zip"
    assert run("pdf", "split-stack", code_stack, "--at", "code", "--names", names, "-o", out) == 0
    assert sorted(_zip_pages(out)) == ["First-2.pdf", "First.pdf", "a_b.pdf", "codes-part04.pdf"]
    names.write_text(json.dumps(["only one"]), encoding="utf-8")
    assert run("pdf", "split-stack", code_stack, "--at", "code", "--names", names, "--dry-run") == 1
    assert "Got 1 names for 4 documents" in capsys.readouterr().err


def test_name_from_code_needs_code_mode(blank_stack, capsys):
    assert run("pdf", "split-stack", blank_stack, "--name-from-code", "--dry-run") == 1
    assert "--name-from-code needs --at code" in capsys.readouterr().err


def test_safe_name():
    assert barcodes.safe_name('  a:b*c?"d<e>|f.  ') == "a_b_c_d_e_f"
    assert barcodes.safe_name("///") == ""
    with pytest.raises(DocToolsError):
        barcodes.parse_formats("bogus")
