"""Conversions: PDF to PDF/A (via Ghostscript) and tables in a PDF to Excel / CSV (via pdfplumber)."""

import csv
import io
import re
import tempfile
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

from doctools.errors import DocToolsError
from doctools.pdf import ghostscript

# ---------------------------------------------------------------- PDF/A

PDFA_LEVELS = {
    "1b": "PDF/A-1b: oldest and strictest; no transparency or layers. Use only if a portal asks for it.",
    "2b": "PDF/A-2b: the usual choice; allows transparency and layers. Accepted almost everywhere.",
    "3b": "PDF/A-3b: like 2b, but may carry attached files of any type.",
}
PDFA_COLORS = ("rgb", "cmyk")


@dataclass
class CheckItem:
    ok: bool
    message: str


@dataclass
class PdfaCheck:
    path: str
    part: str | None = None
    conformance: str | None = None
    items: list[CheckItem] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(item.ok for item in self.items)

    def add(self, ok: bool, message: str) -> None:
        self.items.append(CheckItem(ok, message))

    def as_dict(self) -> dict:
        return {
            "path": self.path, "part": self.part, "conformance": self.conformance, "passed": self.passed,
            "items": [asdict(item) for item in self.items],
        }


def _resolve(obj):
    return obj.get_object() if isinstance(obj, IndirectObject) else obj


def _xmp_value(xmp: str, name: str) -> str | None:
    """pdfaid:part / pdfaid:conformance, written either as an attribute or as an element."""
    match = re.search(rf'pdfaid:{name}\s*=\s*["\']([^"\']*)["\']', xmp) or re.search(
        rf"<pdfaid:{name}>\s*([^<]*?)\s*</pdfaid:{name}>", xmp
    )
    return match.group(1).strip() if match else None


def _fonts(resources, seen: set[int]) -> Iterable[tuple[str, DictionaryObject]]:
    """Every font used by a resource dictionary, including those inside form XObjects."""
    resources = _resolve(resources)
    if not isinstance(resources, DictionaryObject):
        return
    fonts = _resolve(resources.get("/Font"))
    if isinstance(fonts, DictionaryObject):
        for ref in fonts.values():
            font = _resolve(ref)
            key = ref.idnum if isinstance(ref, IndirectObject) else id(font)
            if key in seen or not isinstance(font, DictionaryObject):
                continue
            seen.add(key)
            yield str(font.get("/BaseFont", "(unnamed)")).lstrip("/"), font
            if font.get("/Subtype") == "/Type3":
                yield from _fonts(font.get("/Resources"), seen)
    xobjects = _resolve(resources.get("/XObject"))
    if isinstance(xobjects, DictionaryObject):
        for ref in xobjects.values():
            xobject = _resolve(ref)
            key = ref.idnum if isinstance(ref, IndirectObject) else id(xobject)
            if key in seen or not hasattr(xobject, "get") or xobject.get("/Subtype") != "/Form":
                continue
            seen.add(key)
            yield from _fonts(xobject.get("/Resources"), seen)


def _font_embedded(font: DictionaryObject) -> bool:
    if font.get("/Subtype") == "/Type3":
        return True  # Glyphs are drawn by the PDF itself.
    if font.get("/Subtype") == "/Type0":
        descendants = _resolve(font.get("/DescendantFonts"))
        if not isinstance(descendants, ArrayObject) or not descendants:
            return False
        font = _resolve(descendants[0])
    descriptor = _resolve(font.get("/FontDescriptor"))
    return isinstance(descriptor, DictionaryObject) and any(
        key in descriptor for key in ("/FontFile", "/FontFile2", "/FontFile3")
    )


def check_pdfa(path: Path, level: str | None = None, password: str | None = None) -> PdfaCheck:
    """A light PDF/A self-check (not a full validator): output intent, XMP identification, embedded fonts."""
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            if reader.decrypt(password or "") == 0:
                raise DocToolsError(f"{path.name} is password protected; pass --password")
        root = reader.trailer["/Root"].get_object()
        pages = list(reader.pages)
    except DocToolsError:
        raise
    except Exception as error:  # pypdf raises many kinds of errors for damaged files
        raise DocToolsError(f"Could not read {path.name}: {error}") from None

    result = PdfaCheck(str(path))
    result.add(not reader.is_encrypted, "Not encrypted" if not reader.is_encrypted else "Encrypted (PDF/A forbids encryption)")

    intents = _resolve(root.get("/OutputIntents"))
    intent = None
    if isinstance(intents, ArrayObject):
        intent = next((_resolve(i) for i in intents if _resolve(i).get("/S") == "/GTS_PDFA1"), None)
    if intent is not None and intent.get("/DestOutputProfile") is not None:
        name = intent.get("/OutputConditionIdentifier") or intent.get("/Info") or "colour profile"
        result.add(True, f"Output intent present ({name})")
    elif intent is not None:
        result.add(False, "Output intent has no embedded colour profile")
    else:
        result.add(False, "No PDF/A output intent (colour profile)")

    xmp = ""
    metadata = _resolve(root.get("/Metadata"))
    if metadata is not None:
        try:
            xmp = metadata.get_data().decode("utf-8", errors="replace")
        except Exception:
            xmp = ""
    if not xmp:
        result.add(False, "No XMP metadata")
    else:
        result.part, result.conformance = _xmp_value(xmp, "part"), _xmp_value(xmp, "conformance")
        if not result.part:
            result.add(False, "XMP metadata does not identify the file as PDF/A (no pdfaid:part)")
        else:
            claimed = f"{result.part}{(result.conformance or '').lower()}"
            if level and claimed != level.lower():
                result.add(False, f"XMP metadata claims PDF/A-{claimed}, expected PDF/A-{level}")
            elif not result.conformance:
                result.add(False, f"XMP metadata claims PDF/A-{result.part} but has no pdfaid:conformance")
            else:
                result.add(True, f"XMP metadata identifies PDF/A-{claimed}")

    seen: set[int] = set()
    missing: list[str] = []
    names: set[str] = set()
    for page in pages:
        for name, font in _fonts(page.get("/Resources"), seen):
            names.add(name)
            if not _font_embedded(font) and name not in missing:
                missing.append(name)
    count = len(names)
    if missing:
        shown = ", ".join(missing[:5]) + (f" and {len(missing) - 5} more" if len(missing) > 5 else "")
        result.add(False, f"{len(missing)} of {count} fonts not embedded: {shown}")
    else:
        result.add(True, f"All {count} fonts embedded" if count else "No fonts used")
    return result


def _pdfa_def(folder: Path, profile: Path, components: int, identifier: str) -> Path:
    """The PostScript prefix that adds the ICC output intent (Ghostscript's PDFA_def.ps, filled in)."""
    text = f"""%!
/ICCProfile {ghostscript.ps_string(profile.as_posix())} def
[/_objdef {{icc_PDFA}} /type /stream /OBJ pdfmark
[{{icc_PDFA}} << /N {components} >> /PUT pdfmark
[{{icc_PDFA}} ICCProfile (r) file /PUT pdfmark
[/_objdef {{OutputIntent_PDFA}} /type /dict /OBJ pdfmark
[{{OutputIntent_PDFA}} <<
  /Type /OutputIntent
  /S /GTS_PDFA1
  /DestOutputProfile {{icc_PDFA}}
  /OutputConditionIdentifier {ghostscript.ps_string(identifier)}
>> /PUT pdfmark
[{{Catalog}} << /OutputIntents [ {{OutputIntent_PDFA}} ] >> /PUT pdfmark
"""
    path = folder / "pdfa_def.ps"
    path.write_text(text, encoding="utf-8")
    return path


def to_pdfa(
    path: Path, output: Path, level: str = "2b", color: str = "rgb", password: str | None = None,
    expected_pages: int | None = None,
) -> PdfaCheck:
    """Convert with Ghostscript, then self-check the result. Raises only if conversion fails."""
    if level not in PDFA_LEVELS:
        raise DocToolsError(f"Unknown PDF/A level '{level}' (choose {', '.join(PDFA_LEVELS)})")
    if color not in PDFA_COLORS:
        raise DocToolsError(f"Unknown colour model '{color}' (choose rgb or cmyk)")
    ghostscript.find_ghostscript()
    profile_name = "srgb.icc" if color == "rgb" else "default_cmyk.icc"
    profile = ghostscript.icc_profile(profile_name) or (ghostscript.icc_profile("default_rgb.icc") if color == "rgb" else None)
    if profile is None:
        raise DocToolsError(f"Could not find Ghostscript's colour profile {profile_name} (is the iccprofiles folder installed?)")

    with tempfile.TemporaryDirectory(prefix="doctools-pdfa-") as tmp:
        work = Path(tmp)
        definition = _pdfa_def(work, profile, 3 if color == "rgb" else 4, "sRGB" if color == "rgb" else "CMYK")
        temp_output = work / "output.pdf"
        args = [
            f"-dPDFA={level[0]}", "-dPDFACompatibilityPolicy=1",
            "-dBATCH", "-dNOPAUSE", "-dNOOUTERSAVE", "-dQUIET",
            "-sDEVICE=pdfwrite",
            f"-sColorConversionStrategy={'RGB' if color == 'rgb' else 'CMYK'}",
            f"-sProcessColorModel={'DeviceRGB' if color == 'rgb' else 'DeviceCMYK'}",
            f"--permit-file-read={profile.as_posix()}",
            f"-sOutputFile={temp_output}",
        ]
        if password:
            args.append(f"-sPDFPassword={password}")
        args += [str(definition), str(path)]
        result = ghostscript.run(args)
        if result.returncode or not temp_output.is_file() or temp_output.stat().st_size == 0:
            lines = [line for line in (result.stderr + result.stdout).splitlines() if line.strip()]
            detail = lines[-1].strip() if lines else f"exit code {result.returncode}"
            raise DocToolsError(f"Ghostscript could not convert {path.name}: {detail}")
        check = check_pdfa(temp_output, level)
        if expected_pages is not None:
            got = len(PdfReader(str(temp_output)).pages)
            check.items.insert(0, CheckItem(
                got == expected_pages,
                f"All {got} pages converted" if got == expected_pages else f"{got} of {expected_pages} pages converted",
            ))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(temp_output.read_bytes())
    check.path = str(output)
    return check


# ---------------------------------------------------------------- Tables

STRATEGIES = {
    "lines": {"vertical_strategy": "lines", "horizontal_strategy": "lines"},
    "text": {"vertical_strategy": "text", "horizontal_strategy": "text"},
}

_PLAIN = re.compile(r"^-?(0|[1-9]\d*)(\.\d+)?$")
_GROUPED = re.compile(r"^-?[1-9]\d{0,2}(,\d{3})+(\.\d+)?$")
_DECIMAL_ONLY = re.compile(r"^-?\.\d+$")


def parse_number(value: str) -> int | float | None:
    """A cell's number when it parses unambiguously: '1,234.50', '(42)', '-7', '0.5'. Otherwise None.

    Left as text on purpose: leading zeros ('007', ZIP codes), European '1.234,56' or '1,23',
    percentages, currency signs, and long digit strings (account numbers) that would lose precision.
    """
    text = value.strip().replace("−", "-")
    negative = False
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
        if text.startswith("-"):
            return None
        negative = True
    if not text or not (_PLAIN.match(text) or _GROUPED.match(text) or _DECIMAL_ONLY.match(text)):
        return None
    digits = text.replace(",", "").replace("-", "").replace(".", "")
    if len(digits) > 15:
        return None
    clean = text.replace(",", "")
    number: int | float = float(clean) if "." in clean else int(clean)
    return -number if negative else number


@dataclass
class Table:
    page: int
    index: int  # 1-based position on its page
    rows: list[list[str]]

    @property
    def name(self) -> str:
        return f"p{self.page}-t{self.index}"

    @property
    def size(self) -> tuple[int, int]:
        return len(self.rows), max((len(row) for row in self.rows), default=0)


@dataclass
class TableScan:
    total_pages: int
    pages: list[int]
    tables: list[Table] = field(default_factory=list)
    textless_pages: list[int] = field(default_factory=list)

    @property
    def warnings(self) -> list[str]:
        notes = []
        if self.textless_pages:
            listed = _page_list(self.textless_pages)
            notes.append(
                f"{'Page' if len(self.textless_pages) == 1 else 'Pages'} {listed} "
                "contain no text (scanned?). Run the OCR tool (doctools pdf ocr) first to find tables there."
            )
        return notes

    def no_tables_message(self) -> str:
        if self.textless_pages and len(self.textless_pages) == len(self.pages):
            return "No text found in this PDF: it looks scanned. Make it searchable with the OCR tool (doctools pdf ocr) first."
        return "No tables found. If the tables have no ruling lines, try --strategy text."

    def preview(self, rows: int = 5) -> dict:
        return {
            "pages": self.total_pages,
            "tables": [
                {"name": t.name, "page": t.page, "index": t.index, "rows": t.size[0], "columns": t.size[1],
                 "preview": t.rows[:rows]}
                for t in self.tables
            ],
            "textless_pages": self.textless_pages,
            "warnings": self.warnings,
            "message": "" if self.tables else self.no_tables_message(),
        }


def _page_list(pages: list[int]) -> str:
    return ", ".join(str(p) for p in pages[:10]) + (f" and {len(pages) - 10} more" if len(pages) > 10 else "")


def _clean(rows: list[list[str | None]]) -> list[list[str]]:
    table = [[" ".join((cell or "").split()) for cell in row] for row in rows]
    table = [row for row in table if any(row)]
    if not table:
        return []
    width = max(len(row) for row in table)
    table = [row + [""] * (width - len(row)) for row in table]
    keep = [c for c in range(width) if any(row[c] for row in table)]
    return [[row[c] for c in keep] for row in table]


def find_tables(
    path: Path,
    pages: Iterable[int] | None = None,
    strategy: str = "lines",
    password: str | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> TableScan:
    try:
        import pdfplumber
    except ImportError:
        raise DocToolsError("pdfplumber is needed for tables: pip install -e .[scans]") from None
    if strategy not in STRATEGIES:
        raise DocToolsError(f"Unknown strategy '{strategy}' (choose lines or text)")

    try:
        document = pdfplumber.open(str(path), password=password or "")
    except Exception as error:
        raise DocToolsError(f"Could not read {path.name}: {error}") from None
    with document:
        total = len(document.pages)
        wanted = sorted(set(pages)) if pages is not None else list(range(1, total + 1))
        scan = TableScan(total, wanted)
        for done, number in enumerate(wanted, start=1):
            page = document.pages[number - 1]
            if not page.chars:
                scan.textless_pages.append(number)
            else:
                index = 0
                for raw in page.extract_tables(STRATEGIES[strategy]):
                    rows = _clean(raw)
                    if len(rows) < 2 or len(rows[0]) < 2:
                        continue  # A single row or column is not a useful table.
                    index += 1
                    scan.tables.append(Table(number, index, rows))
            page.close()
            if progress:
                progress(done, len(wanted))
    return scan


def write_xlsx(tables: list[Table], output: Path, source: str) -> Path:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise DocToolsError("openpyxl is needed for Excel output: pip install -e .[scans]") from None

    bold = Font(bold=True)
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    summary.append([f"Tables found in {source}"])
    summary["A1"].font = bold
    summary.append([])
    summary.append(["Sheet", "Page", "Table on page", "Rows", "Columns", "First row"])
    for cell in summary[3]:
        cell.font = bold

    for table in tables:
        sheet = book.create_sheet(table.name)
        for r, row in enumerate(table.rows, start=1):
            for c, value in enumerate(row, start=1):
                number = parse_number(value) if r > 1 else None
                cell = sheet.cell(row=r, column=c, value=number if number is not None else (value or None))
                if r == 1:
                    cell.font = bold
                elif isinstance(number, float):
                    decimals = len(value.strip().strip("()").split(".")[1])
                    grouped = "#,##0" if "," in value else "0"
                    cell.number_format = f"{grouped}.{'0' * decimals}"
                elif "," in value and number is not None:
                    cell.number_format = "#,##0"
        sheet.freeze_panes = "A2"
        _fit_columns(sheet, table.rows, get_column_letter)
        rows, columns = table.size
        summary.append([table.name, table.page, table.index, rows, columns, " | ".join(table.rows[0])[:200]])
        link = summary.cell(row=summary.max_row, column=1)
        link.hyperlink = f"#'{table.name}'!A1"

    _fit_columns(summary, [[str(c.value or "") for c in row] for row in summary.iter_rows(min_row=3)], get_column_letter)
    output.parent.mkdir(parents=True, exist_ok=True)
    book.save(output)
    return output


def _fit_columns(sheet, rows: list[list[str]], letter) -> None:
    widths: dict[int, int] = {}
    for row in rows:
        for c, value in enumerate(row, start=1):
            widths[c] = max(widths.get(c, 0), len(value))
    for c, width in widths.items():
        sheet.column_dimensions[letter(c)].width = min(max(width + 2, 8), 60)


def csv_parts(tables: list[Table], stem: str) -> Iterable[tuple[str, bytes]]:
    for table in tables:
        buffer = io.StringIO(newline="")
        csv.writer(buffer).writerows(table.rows)
        # UTF-8 with BOM so Excel opens accented text correctly.
        yield f"{stem}-{table.name}.csv", buffer.getvalue().encode("utf-8-sig")


def write_csv_zip(tables: list[Table], output: Path, stem: str) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in csv_parts(tables, stem):
            archive.writestr(name, data)
    return output
