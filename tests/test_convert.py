import csv
import io
import json
import zipfile
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from conftest import make_text_pdf, run
from doctools.errors import DocToolsError
from doctools.pdf import convert, ghostscript

# ---------------------------------------------------------------- fixtures


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_table_pdf(path: Path, tables: list[list[list[str]]], ruled: bool = True, pages: int = 1) -> Path:
    """One page per entry in `tables` (or `pages` blank text pages): a grid of cells drawn in Helvetica,
    with vector ruling lines around every cell when `ruled`."""
    writer = PdfWriter()
    for rows in tables:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
        })
        left, top, width, height = 72, 700, 120, 24
        columns = len(rows[0])
        ops = ["BT /F1 14 Tf 72 740 Td (Quarterly report) Tj ET"]
        if ruled:
            ops.append("0.5 w")
            for r in range(len(rows) + 1):
                y = top - r * height
                ops.append(f"{left} {y} m {left + columns * width} {y} l S")
            for c in range(columns + 1):
                x = left + c * width
                ops.append(f"{x} {top} m {x} {top - len(rows) * height} l S")
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                x, y = left + c * width + 6, top - (r + 1) * height + 8
                ops.append(f"BT /F1 10 Tf {x} {y} Td ({_escape(cell)}) Tj ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(ops).encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)
    return path


SALES = [
    ["Region", "Units", "Revenue", "Change"],
    ["North", "1,204", "15,300.50", "(250)"],
    ["South", "980", "9,875.00", "12"],
    ["Code", "007", "1.234,56", "-3.5"],
]


@pytest.fixture
def table_pdf(tmp_path: Path) -> Path:
    return make_table_pdf(tmp_path / "report.pdf", [SALES, [["Name", "Age"], ["Ann", "34"], ["Bob", "41"]]])


# ---------------------------------------------------------------- tables


def test_parse_number():
    assert convert.parse_number("1,234") == 1234
    assert convert.parse_number("1,234.50") == 1234.5
    assert convert.parse_number("(250)") == -250
    assert convert.parse_number("(1,000.25)") == -1000.25
    assert convert.parse_number("-3.5") == -3.5
    assert convert.parse_number("0") == 0
    assert convert.parse_number("0.75") == 0.75
    for ambiguous in ["007", "1.234,56", "1,23", "12,34,567", "12%", "$5", "(-5)", "1 234", "", "abc",
                      "12345678901234567890", "1,2345"]:
        assert convert.parse_number(ambiguous) is None, ambiguous


def test_tables_to_xlsx(tmp_path, table_pdf):
    from openpyxl import load_workbook

    out = tmp_path / "out.xlsx"
    assert run("pdf", "tables", table_pdf, "-o", out) == 0
    book = load_workbook(out)
    assert book.sheetnames == ["Summary", "p1-t1", "p2-t1"]
    sheet = book["p1-t1"]
    assert [c.value for c in sheet[1]] == SALES[0] and sheet["A1"].font.bold
    assert [c.value for c in sheet[2]] == ["North", 1204, 15300.5, -250]
    # Ambiguous values stay text exactly as printed.
    assert [c.value for c in sheet[4]] == ["Code", "007", "1.234,56", -3.5]
    assert sheet["C2"].number_format == "#,##0.00"
    assert sheet.column_dimensions["A"].width >= 8
    summary = book["Summary"]
    assert [summary.cell(row=4, column=c).value for c in range(1, 6)] == ["p1-t1", 1, 1, 4, 4]


def test_tables_to_csv_zip(tmp_path, table_pdf):
    out = tmp_path / "out.zip"
    assert run("pdf", "tables", table_pdf, "--format", "csv", "--pages", "1", "-o", out) == 0
    with zipfile.ZipFile(out) as archive:
        assert archive.namelist() == ["report-p1-t1.csv"]
        data = archive.read("report-p1-t1.csv")
    assert data.startswith(b"\xef\xbb\xbf")
    assert list(csv.reader(io.StringIO(data.decode("utf-8-sig")))) == SALES


def test_tables_default_output_name(tmp_path, table_pdf):
    assert run("pdf", "tables", table_pdf) == 0
    assert (tmp_path / "report-tables.xlsx").is_file()
    assert run("pdf", "tables", table_pdf) == 1  # refuses to overwrite


def test_tables_preview_json(table_pdf, capsys):
    assert run("pdf", "tables", table_pdf, "--preview", "--json", "--rows", "2") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["pages"] == 2
    first = data["tables"][0]
    assert (first["name"], first["page"], first["rows"], first["columns"]) == ("p1-t1", 1, 4, 4)
    assert first["preview"] == SALES[:2]


def test_tables_text_strategy_on_unruled_table(tmp_path, capsys):
    pdf = make_table_pdf(tmp_path / "plain.pdf", [SALES], ruled=False)
    assert run("pdf", "tables", pdf, "--preview", "--json") == 0
    assert json.loads(capsys.readouterr().out)["tables"] == []
    assert run("pdf", "tables", pdf, "--strategy", "text", "--preview", "--json") == 0
    tables = json.loads(capsys.readouterr().out)["tables"]
    assert tables, "text strategy should find the unruled table"
    rows = tables[0]["preview"]
    assert ["North", "1,204", "15,300.50", "(250)"] in rows


def test_tables_none_found(tmp_path, capsys):
    pdf = make_text_pdf(tmp_path / "plain.pdf", pages=1)
    assert run("pdf", "tables", pdf, "-o", tmp_path / "x.xlsx") == 1
    assert "No tables found" in capsys.readouterr().err
    assert not (tmp_path / "x.xlsx").exists()


def test_tables_scanned_suggests_ocr(tmp_path, scanned_pdf, capsys):
    assert run("pdf", "tables", scanned_pdf, "-o", tmp_path / "x.xlsx") == 1
    assert "OCR" in capsys.readouterr().err
    assert run("pdf", "tables", scanned_pdf, "--preview", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["textless_pages"] == [1, 2, 3] and "OCR" in data["message"]


# ---------------------------------------------------------------- PDF/A


def _has_ghostscript() -> bool:
    try:
        ghostscript.find_ghostscript()
        return True
    except DocToolsError:
        return False


needs_ghostscript = pytest.mark.skipif(not _has_ghostscript(), reason="Ghostscript is not installed")


@needs_ghostscript
def test_pdfa_converts_to_2b(tmp_path, text_pdf, capsys):
    out = tmp_path / "archive.pdf"
    assert run("pdf", "pdfa", text_pdf, "-o", out) == 0
    assert "all checks passed" in capsys.readouterr().out
    reader = PdfReader(str(out))
    root = reader.trailer["/Root"].get_object()
    intents = root["/OutputIntents"]
    assert intents[0].get_object()["/S"] == "/GTS_PDFA1"
    xmp = root["/Metadata"].get_object().get_data().decode("utf-8")
    assert "pdfaid" in xmp
    check = convert.check_pdfa(out, "2b")
    assert (check.part, check.conformance.lower()) == ("2", "b") and check.passed
    assert len(reader.pages) == 5 and "Page 3" in reader.pages[2].extract_text()


@needs_ghostscript
def test_pdfa_default_name_and_level_1b(tmp_path, text_pdf, capsys):
    assert run("pdf", "pdfa", text_pdf, "--level", "1b", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["passed"] and data["part"] == "1"
    assert (tmp_path / "text-pdfa.pdf").is_file()


def test_pdfa_check_plain_pdf(text_pdf, capsys):
    assert run("pdf", "pdfa", "--check", text_pdf, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert not data["passed"] and data["part"] is None
    failed = " ".join(item["message"] for item in data["items"] if not item["ok"])
    assert "output intent" in failed and "XMP" in failed and "Helvetica" in failed


def test_pdfa_missing_ghostscript(tmp_path, text_pdf, monkeypatch, capsys):
    monkeypatch.setenv("DOCTOOLS_GHOSTSCRIPT", str(tmp_path / "nope" / "gswin64c.exe"))
    assert run("pdf", "pdfa", text_pdf, "-o", tmp_path / "out.pdf") == 1
    assert "DOCTOOLS_GHOSTSCRIPT points to a missing file" in capsys.readouterr().err
    assert not (tmp_path / "out.pdf").exists()


def test_ps_string_escapes_windows_paths():
    assert ghostscript.ps_string(r"C:\Program Files\gs (x)\srgb.icc") == r"(C:\\Program Files\\gs \(x\)\\srgb.icc)"
