"""Look inside a PDF: document info, extraction of embedded things, bookmarks and text export.

Named inspect_pdf so it never shadows the standard library's `inspect` module.
"""

import csv
import hashlib
import io
import re
import zipfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

from doctools.errors import DocToolsError

PLUMBER_HINT = "This needs pdfplumber: pip install -e .[convert]"

# --------------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------------

_MM_PER_PT = 25.4 / 72
NAMED_SIZES = {  # portrait width, height in mm
    "A3": (297.0, 420.0),
    "A4": (210.0, 297.0),
    "A5": (148.0, 210.0),
    "Letter": (215.9, 279.4),
    "Legal": (215.9, 355.6),
}
_SIZE_TOLERANCE_MM = 2.0


def ranges(numbers: Iterable[int]) -> str:
    """[1, 2, 3, 5] -> '1–3, 5'."""
    items = sorted(set(numbers))
    parts: list[str] = []
    start = prev = None
    for n in items:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            parts.append(f"{start}" if start == prev else f"{start}–{prev}")
            start = prev = n
    if start is not None:
        parts.append(f"{start}" if start == prev else f"{start}–{prev}")
    return ", ".join(parts)


def size_name(width_mm: float, height_mm: float) -> str | None:
    """'A4' etc. when the size matches a common paper size (either orientation) within 2 mm."""
    short, long = sorted((width_mm, height_mm))
    for name, (w, h) in NAMED_SIZES.items():
        if abs(short - w) <= _SIZE_TOLERANCE_MM and abs(long - h) <= _SIZE_TOLERANCE_MM:
            return name
    return None


def describe_size(width_pt: float, height_pt: float) -> str:
    """'A4 portrait' or '100 × 50 mm landscape' for a page as displayed."""
    w, h = width_pt * _MM_PER_PT, height_pt * _MM_PER_PT
    orientation = "square" if abs(w - h) < 1 else ("portrait" if h > w else "landscape")
    name = size_name(w, h)
    label = name or f"{w:.0f} × {h:.0f} mm"
    return f"{label} {orientation}"


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("bytes", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{size} bytes" if unit == "bytes" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} bytes"


def _resolve(obj):
    while isinstance(obj, IndirectObject):
        obj = obj.get_object()
    return obj


def _name(value) -> str:
    return str(value).lstrip("/") if value is not None else ""


def _filters(stream) -> list[str]:
    value = _resolve(stream.get("/Filter"))
    if value is None:
        return []
    if isinstance(value, ArrayObject):
        return [_name(_resolve(v)) for v in value]
    return [_name(value)]


def _walk_xobjects(resources, seen: set | None = None):
    """Yield (indirect ref or None, xobject) for every XObject reachable from resources, forms included."""
    seen = set() if seen is None else seen
    resources = _resolve(resources)
    if not isinstance(resources, DictionaryObject):
        return
    xobjects = _resolve(resources.get("/XObject"))
    if not isinstance(xobjects, DictionaryObject):
        return
    for raw in xobjects.values():
        key = (raw.idnum, raw.generation) if isinstance(raw, IndirectObject) else id(raw)
        if key in seen:
            continue
        seen.add(key)
        xobject = _resolve(raw)
        if not hasattr(xobject, "get"):
            continue
        yield key, xobject
        if xobject.get("/Subtype") == "/Form":
            yield from _walk_xobjects(xobject.get("/Resources"), seen)


def _page_images(page):
    """(key, image xobject) for every image XObject used by a page (including inside forms)."""
    for key, xobject in _walk_xobjects(page.get("/Resources")):
        if xobject.get("/Subtype") == "/Image":
            yield key, xobject


def _page_fonts(page):
    """(key, font dict) for fonts in the page resources and in its form XObjects."""
    resource_dicts = [_resolve(page.get("/Resources"))]
    resource_dicts += [_resolve(x.get("/Resources")) for _, x in _walk_xobjects(page.get("/Resources"))
                       if x.get("/Subtype") == "/Form"]
    for resources in resource_dicts:
        if not isinstance(resources, DictionaryObject):
            continue
        fonts = _resolve(resources.get("/Font"))
        if not isinstance(fonts, DictionaryObject):
            continue
        for raw in fonts.values():
            font = _resolve(raw)
            if isinstance(font, DictionaryObject):
                key = (raw.idnum, raw.generation) if isinstance(raw, IndirectObject) else id(font)
                yield key, font


def _font_details(font: DictionaryObject) -> dict:
    subtype = _name(font.get("/Subtype"))
    name = _name(font.get("/BaseFont")) or _name(font.get("/Name")) or "(unnamed)"
    descriptor = _resolve(font.get("/FontDescriptor"))
    if subtype == "Type0":
        descendants = _resolve(font.get("/DescendantFonts"))
        if isinstance(descendants, ArrayObject) and descendants:
            descendant = _resolve(descendants[0])
            descriptor = _resolve(descendant.get("/FontDescriptor"))
            subtype = f"Type0 ({_name(descendant.get('/Subtype'))})"
    embedded = subtype == "Type3" or (
        isinstance(descriptor, DictionaryObject)
        and any(k in descriptor for k in ("/FontFile", "/FontFile2", "/FontFile3"))
    )
    subset = bool(re.match(r"^[A-Z]{6}\+", name))
    return {"name": name[7:] if subset else name, "type": subtype, "embedded": embedded, "subset": subset}


def _open_pdfium(path: Path, password: str | None):
    import pypdfium2 as pdfium

    try:
        return pdfium.PdfDocument(str(path), password=password or None)
    except pdfium.PdfiumError as error:
        raise DocToolsError(f"Could not open {path.name}: {error}") from None


def _plumber(path: Path, password: str | None):
    try:
        import pdfplumber
    except ImportError:
        raise DocToolsError(PLUMBER_HINT) from None
    try:
        return pdfplumber.open(str(path), password=password or "")
    except Exception as error:  # pdfminer raises many types
        raise DocToolsError(f"Could not open {path.name}: {error}") from None


# --------------------------------------------------------------------------------------------
# Document info
# --------------------------------------------------------------------------------------------

_PERMISSION_BITS = {
    3: "print",
    4: "modify",
    5: "copy text and images",
    6: "add or change annotations",
    9: "fill in forms",
    10: "extract for accessibility",
    11: "assemble (insert, rotate, delete pages)",
    12: "print in high quality",
}


def _encryption(reader: PdfReader) -> dict | None:
    if not reader.is_encrypted:
        return None
    encrypt = _resolve(reader.trailer.get("/Encrypt")) or {}
    p = int(encrypt.get("/P", -1))
    v = int(encrypt.get("/V", 0))
    length = int(encrypt.get("/Length", 40 if v in (0, 1) else 128))
    method = {1: "RC4 40-bit", 2: f"RC4 {length}-bit", 4: "AES 128-bit / RC4 128-bit", 5: "AES 256-bit"}.get(v, f"V{v}")
    return {
        "method": method,
        "allowed": [label for bit, label in _PERMISSION_BITS.items() if p & (1 << (bit - 1))],
        "denied": [label for bit, label in _PERMISSION_BITS.items() if not p & (1 << (bit - 1))],
    }


def _count_outline(items) -> int:
    total = 0
    for item in items:
        total += _count_outline(item) if isinstance(item, list) else 1
    return total


def _has_javascript(reader: PdfReader) -> bool:
    root = reader.trailer["/Root"]
    names = _resolve(root.get("/Names"))
    if isinstance(names, DictionaryObject) and "/JavaScript" in names:
        return True

    def is_js(action) -> bool:
        action = _resolve(action)
        return isinstance(action, DictionaryObject) and (action.get("/S") == "/JavaScript" or "/JS" in action)

    if is_js(root.get("/OpenAction")):
        return True
    for page in reader.pages:
        for annot in _resolve(page.get("/Annots")) or []:
            annot = _resolve(annot)
            if isinstance(annot, DictionaryObject) and (
                is_js(annot.get("/A")) or any(is_js(a) for a in (_resolve(annot.get("/AA")) or {}).values())
            ):
                return True
    return False


def _layers(reader: PdfReader) -> list[str]:
    props = _resolve(reader.trailer["/Root"].get("/OCProperties"))
    if not isinstance(props, DictionaryObject):
        return []
    return [str(_resolve(ocg).get("/Name", "(unnamed)")) for ocg in _resolve(props.get("/OCGs")) or []]


def _tagged(reader: PdfReader) -> bool:
    root = reader.trailer["/Root"]
    mark = _resolve(root.get("/MarkInfo"))
    return bool(isinstance(mark, DictionaryObject) and mark.get("/Marked")) or "/StructTreeRoot" in root


def _page_layout(path: Path, password: str | None, count: int) -> list[dict]:
    """Per page from pdfium: has text, image count, scan detection."""
    import pypdfium2 as pdfium

    document = _open_pdfium(path, password)
    pages = []
    try:
        for index in range(count):
            page = document[index]
            try:
                width, height = page.get_size()
                textpage = page.get_textpage()
                try:
                    text_chars = len(textpage.get_text_range().strip())
                finally:
                    textpage.close()
                areas = []
                for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=4):
                    left, bottom, right, top = image.get_bounds()
                    areas.append(max(0.0, min(right, width) - max(left, 0)) * max(0.0, min(top, height) - max(bottom, 0)))
            finally:
                page.close()
            page_area = max(width * height, 1)
            full_page_image = len(areas) == 1 and areas[0] >= 0.85 * page_area
            mostly_image = sum(areas) >= 0.5 * page_area and text_chars == 0
            pages.append({"has_text": text_chars > 0, "images": len(areas), "scan": full_page_image or mostly_image})
    finally:
        document.close()
    return pages


def inspect(path: Path, reader: PdfReader, password: str | None = None) -> dict:
    """Everything worth knowing about a PDF, as plain JSON-ready data."""
    root = reader.trailer["/Root"]
    count = len(reader.pages)
    layout = _page_layout(path, password, count)

    pages: list[dict] = []
    fonts: dict = {}
    images: dict = {}
    links = 0
    for number, page in enumerate(reader.pages, start=1):
        box = page.cropbox
        width, height = float(box.width), float(box.height)
        rotation = page.rotation % 360
        shown = (height, width) if rotation in (90, 270) else (width, height)
        pages.append({
            "number": number,
            "width_mm": round(shown[0] * _MM_PER_PT, 1),
            "height_mm": round(shown[1] * _MM_PER_PT, 1),
            "width_in": round(shown[0] / 72, 2),
            "height_in": round(shown[1] / 72, 2),
            "size": describe_size(*shown),
            "rotation": rotation,
            **layout[number - 1],
        })
        for key, font in _page_fonts(page):
            entry = fonts.setdefault(key, {**_font_details(font), "pages": []})
            if number not in entry["pages"]:
                entry["pages"].append(number)
        for key, image in _page_images(page):
            entry = images.setdefault(key, {
                "width": int(image.get("/Width", 0)),
                "height": int(image.get("/Height", 0)),
                "filter": "+".join(_filters(image)) or "none",
                "pages": [],
            })
            entry["pages"].append(number)
        for annot in _resolve(page.get("/Annots")) or []:
            annot = _resolve(annot)
            if isinstance(annot, DictionaryObject) and annot.get("/Subtype") == "/Link":
                links += 1

    groups: list[dict] = []
    for page in pages:
        if groups and groups[-1]["size"] == page["size"] and groups[-1]["last"] == page["number"] - 1:
            groups[-1]["last"] = page["number"]
        else:
            groups.append({"first": page["number"], "last": page["number"], "size": page["size"]})

    # Merge fonts that are the same face referenced from several objects.
    merged: dict = {}
    for font in fonts.values():
        key = (font["name"], font["type"], font["embedded"])
        if key in merged:
            merged[key]["pages"] = sorted(set(merged[key]["pages"]) | set(font["pages"]))
        else:
            merged[key] = font
    font_list = sorted(merged.values(), key=lambda f: f["name"].lower())
    for font in font_list:
        font["pages"] = sorted(font["pages"])

    image_list = list(images.values())
    largest = max(image_list, key=lambda i: i["width"] * i["height"], default=None)
    filters = Counter(i["filter"] for i in image_list)

    attachments = []
    try:
        for name, contents in reader.attachments.items():
            for data in contents:
                attachments.append({"name": name, "size": len(data)})
    except Exception:  # broken name trees should not stop the report
        pass

    try:
        bookmarks = _count_outline(reader.outline)
    except Exception:
        bookmarks = 0
    try:
        form_fields = len(reader.get_fields() or {})
    except Exception:
        form_fields = 0

    metadata = {}
    for key, value in (reader.metadata or {}).items():
        value = _resolve(value)
        if value not in (None, ""):
            metadata[key.lstrip("/")] = str(value)

    version = reader.pdf_header.replace("%PDF-", "")
    if "/Version" in root:
        version = max(version, _name(root["/Version"]))

    return {
        "file": {"name": path.name, "size": path.stat().st_size},
        "version": version,
        "page_count": count,
        "encrypted": reader.is_encrypted,
        "encryption": _encryption(reader),
        "metadata": metadata,
        "xmp": "/Metadata" in root,
        "page_sizes": groups,
        "pages": pages,
        "scanned_pages": [p["number"] for p in pages if p["scan"]],
        "pages_without_text": [p["number"] for p in pages if not p["has_text"]],
        "fonts": font_list,
        "images": {
            "count": sum(p["images"] for p in pages),
            "unique": len(image_list),
            "largest": {"width": largest["width"], "height": largest["height"], "page": largest["pages"][0]} if largest else None,
            "filters": dict(filters.most_common()),
        },
        "attachments": attachments,
        "bookmarks": bookmarks,
        "form_fields": form_fields,
        "links": links,
        "javascript": _has_javascript(reader),
        "layers": _layers(reader),
        "tagged": _tagged(reader),
    }


def _span(first: int, last: int) -> str:
    return f"{first}" if first == last else f"{first}–{last}"


def format_report(info: dict) -> str:
    """The info as a readable plain-text report."""
    yes = lambda flag: "yes" if flag else "no"  # noqa: E731
    lines = [info["file"]["name"], ""]
    lines.append("Overview")
    lines.append(f"  File size:      {human_size(info['file']['size'])}")
    lines.append(f"  PDF version:    {info['version']}")
    lines.append(f"  Pages:          {info['page_count']}")
    enc = info["encryption"]
    lines.append(f"  Encrypted:      {'yes, ' + enc['method'] if enc else 'no'}")
    if enc:
        lines.append(f"  Allowed:        {', '.join(enc['allowed']) or 'nothing'}")
        if enc["denied"]:
            lines.append(f"  Not allowed:    {', '.join(enc['denied'])}")
    lines.append(f"  Tagged PDF:     {yes(info['tagged'])}")
    lines.append(f"  XMP metadata:   {yes(info['xmp'])}")
    for key, value in info["metadata"].items():
        lines.append(f"  {key + ':':<15} {value}")

    lines += ["", "Pages"]
    for group in info["page_sizes"]:
        lines.append(f"  {_span(group['first'], group['last'])}: {group['size']}")
    rotated = [p["number"] for p in info["pages"] if p["rotation"]]
    if rotated:
        lines.append(f"  Rotated:        {ranges(rotated)}")
    lines.append(f"  Scanned pages:  {ranges(info['scanned_pages']) or 'none'}")
    lines.append(f"  Without text:   {ranges(info['pages_without_text']) or 'none'}")

    lines += ["", "Fonts"]
    if not info["fonts"]:
        lines.append("  none")
    for font in info["fonts"]:
        state = "embedded subset" if font["subset"] else ("embedded" if font["embedded"] else "not embedded")
        lines.append(f"  {font['name']} ({font['type']}, {state}), pages {ranges(font['pages'])}")

    images = info["images"]
    lines += ["", "Images"]
    lines.append(f"  On pages:       {images['count']} ({images['unique']} distinct)")
    if images["largest"]:
        big = images["largest"]
        lines.append(f"  Largest:        {big['width']} × {big['height']} px (page {big['page']})")
    if images["filters"]:
        lines.append("  Formats:        " + ", ".join(f"{k} ({v})" for k, v in images["filters"].items()))

    lines += ["", "Extras"]
    lines.append(f"  Bookmarks:      {info['bookmarks']}")
    lines.append(f"  Form fields:    {info['form_fields']}")
    lines.append(f"  Links:          {info['links']}")
    lines.append(f"  JavaScript:     {yes(info['javascript'])}")
    lines.append(f"  Layers:         {', '.join(info['layers']) if info['layers'] else 'none'}")
    lines.append(f"  Attachments:    {len(info['attachments']) or 'none'}")
    for item in info["attachments"]:
        lines.append(f"    {item['name']} ({human_size(item['size'])})")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------
# Extract images, attachments and links
# --------------------------------------------------------------------------------------------

@dataclass
class Extracted:
    images: int = 0
    duplicates: int = 0
    small: int = 0
    attachments: int = 0
    links: int = 0

    def summary(self) -> str:
        parts = [f"{self.images} images", f"{self.attachments} attachments", f"{self.links} links"]
        skipped = []
        if self.duplicates:
            skipped.append(f"{self.duplicates} duplicate")
        if self.small:
            skipped.append(f"{self.small} small")
        return ", ".join(parts) + (f"; skipped {' and '.join(skipped)} images" if skipped else "")


_DIRECT = {"DCTDecode": "jpg", "JPXDecode": "jp2"}


def _image_bytes(xobject) -> tuple[bytes, str] | None:
    """Original JPEG/JPEG 2000 bytes where possible, otherwise a PNG; None if it can't be decoded."""
    filters = _filters(xobject)
    if filters and filters[-1] in _DIRECT:
        try:
            return xobject.get_data(), _DIRECT[filters[-1]]  # earlier filters (e.g. Flate) are undone
        except Exception:
            return None
    try:
        image = xobject.decode_as_image()
    except Exception:
        return None
    if image is None:
        return None
    if image.mode not in ("1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"):
        image = image.convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=6)
    return buffer.getvalue(), "png"


def _safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name.strip()).strip(". ")
    return name[:150] or "attachment"


def _unique(name: str, used: set[str]) -> str:
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    candidate, n = name, 2
    while candidate.lower() in used:
        candidate = f"{stem} ({n}).{ext}" if ext else f"{stem} ({n})"
        n += 1
    used.add(candidate.lower())
    return candidate


def _destination_page(reader: PdfReader, dest) -> int | None:
    dest = _resolve(dest)
    try:
        if isinstance(dest, (str, bytes)) or hasattr(dest, "original_bytes"):
            named = reader.named_destinations.get(str(dest))
            return reader.get_destination_page_number(named) + 1 if named else None
        if isinstance(dest, DictionaryObject) and "/D" in dest:
            return _destination_page(reader, dest["/D"])
        if isinstance(dest, ArrayObject) and dest:
            target = dest[0]
            if isinstance(target, int):
                return int(target) + 1
            index = reader.get_page_number(_resolve(target))
            return index + 1 if index is not None and index >= 0 else None
    except Exception:
        return None
    return None


def _link_rows(reader: PdfReader, pages: Iterable[int]) -> list[list]:
    rows = []
    for number in pages:
        for annot in _resolve(reader.pages[number - 1].get("/Annots")) or []:
            annot = _resolve(annot)
            if not isinstance(annot, DictionaryObject) or annot.get("/Subtype") != "/Link":
                continue
            rect = [round(float(v), 1) for v in (_resolve(annot.get("/Rect")) or [0, 0, 0, 0])]
            action = _resolve(annot.get("/A"))
            kind, target = "other", ""
            if isinstance(action, DictionaryObject):
                s = action.get("/S")
                if s == "/URI":
                    kind, target = "url", str(_resolve(action.get("/URI", "")))
                elif s == "/GoTo":
                    page = _destination_page(reader, action.get("/D"))
                    kind, target = "page", f"page {page}" if page else str(_resolve(action.get("/D")))
                elif s in ("/GoToR", "/Launch", "/GoToE"):
                    spec = _resolve(action.get("/F"))
                    if isinstance(spec, DictionaryObject):
                        spec = spec.get("/UF") or spec.get("/F")
                    kind, target = "file", str(_resolve(spec) or "")
                elif s is not None:
                    kind, target = _name(s).lower(), ""
            elif annot.get("/Dest") is not None:
                page = _destination_page(reader, annot.get("/Dest"))
                kind, target = "page", f"page {page}" if page else str(_resolve(annot.get("/Dest")))
            rows.append([number, kind, target, *rect[:4]])
    return rows


def extract_parts(
    reader: PdfReader,
    pages: list[int],
    images: bool = True,
    attachments: bool = True,
    links: bool = True,
    min_size: int = 32,
) -> tuple[list[tuple[str, bytes]], Extracted]:
    """(file name, bytes) pairs to save, and counts of what was found."""
    counts = Extracted()
    parts: list[tuple[str, bytes]] = []
    if images:
        seen_refs: set = set()
        seen_hashes: set[str] = set()
        for number in pages:
            n = 0
            for key, xobject in _page_images(reader.pages[number - 1]):
                if key in seen_refs:
                    continue  # same image object shown on several pages
                seen_refs.add(key)
                if xobject.get("/ImageMask"):
                    continue  # a stencil mask, not a picture
                if int(xobject.get("/Width", 0)) < min_size or int(xobject.get("/Height", 0)) < min_size:
                    counts.small += 1
                    continue
                digest = hashlib.sha256(xobject._data or b"").hexdigest()
                if digest in seen_hashes:
                    counts.duplicates += 1
                    continue
                seen_hashes.add(digest)
                result = _image_bytes(xobject)
                if result is None:
                    continue
                n += 1
                data, ext = result
                parts.append((f"p{number}-img{n}.{ext}", data))
                counts.images += 1
    if attachments:
        used: set[str] = set()
        try:
            found = list(reader.attachments.items())
        except Exception:
            found = []
        for name, contents in found:
            for data in contents:
                parts.append((f"attachments/{_unique(_safe_name(name), used)}", data))
                counts.attachments += 1
    if links:
        rows = _link_rows(reader, pages)
        if rows:
            buffer = io.StringIO()
            writer = csv.writer(buffer, lineterminator="\n")
            writer.writerow(["page", "type", "target", "left", "bottom", "right", "top"])
            writer.writerows(rows)
            parts.append(("links.csv", buffer.getvalue().encode("utf-8-sig")))
        counts.links = len(rows)
    return parts, counts


def save_tree(parts: Iterable[tuple[str, bytes]], output: Path) -> list[Path]:
    """Like operations.save_parts, but names may contain sub-folders (e.g. 'attachments/a.txt')."""
    parts = list(parts)
    if not parts:
        return []
    if output.suffix.lower() == ".zip":
        output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in parts:
                archive.writestr(name, data)
        return [output / name for name, _ in parts]
    written = []
    for name, data in parts:
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written.append(target)
    return written


# --------------------------------------------------------------------------------------------
# Bookmarks
# --------------------------------------------------------------------------------------------

@dataclass
class Bookmark:
    title: str
    page: int | None
    level: int


def read_outline(reader: PdfReader) -> list[Bookmark]:
    result: list[Bookmark] = []

    def walk(items, level: int) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
                continue
            try:
                page = reader.get_destination_page_number(item)
                page = page + 1 if page is not None and page >= 0 else None
            except Exception:
                page = None
            result.append(Bookmark(str(item.title or "").strip() or "(untitled)", page, level))

    try:
        walk(reader.outline, 0)
    except Exception as error:
        raise DocToolsError(f"Could not read the bookmarks: {error}") from None
    return result


def format_outline(entries: list[Bookmark]) -> str:
    """Same format --set reads: 'Title | page', two spaces per level."""
    return "".join(f"{'  ' * e.level}{e.title} | {e.page if e.page else '?'}\n" for e in entries)


def parse_outline(text: str, total: int) -> list[Bookmark]:
    """Parse 'Title | page' lines; indentation (2 spaces or a tab per level) sets nesting."""
    entries: list[Bookmark] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if not line.strip() or (line.lstrip().startswith("#") and "|" not in line):
            continue  # blank line or comment
        indent = line[: len(line) - len(line.lstrip(" \t"))]
        spaces = indent.count(" ")
        if spaces % 2:
            raise DocToolsError(f"Line {number}: indent with 2 spaces or a tab per level")
        level = indent.count("\t") + spaces // 2
        previous = entries[-1].level if entries else -1
        if level > previous + 1:
            raise DocToolsError(
                f"Line {number}: indented more than one level below the line above"
                if entries else f"Line {number}: the first bookmark must not be indented"
            )
        body = line.strip()
        if "|" not in body:
            raise DocToolsError(f"Line {number}: expected 'Title | page'")
        title, page_text = (part.strip() for part in body.rsplit("|", 1))
        if not title:
            raise DocToolsError(f"Line {number}: the title is empty")
        try:
            page = int(page_text)
        except ValueError:
            raise DocToolsError(f"Line {number}: '{page_text}' is not a page number") from None
        if not 1 <= page <= total:
            raise DocToolsError(f"Line {number}: page {page} is outside 1-{total}")
        entries.append(Bookmark(title, page, level))
    return entries


def write_outline(reader: PdfReader, entries: list[Bookmark], output: Path) -> Path:
    """Copy of the PDF with its bookmarks replaced by entries (none = all removed)."""
    writer = PdfWriter(clone_from=reader)
    root = writer._root_object
    if "/Outlines" in root:
        del root["/Outlines"]
    if root.get("/PageMode") == "/UseOutlines":
        del root["/PageMode"]
    parents: list = []
    for entry in entries:
        parent = parents[entry.level - 1] if entry.level else None
        item = writer.add_outline_item(title=entry.title, page_number=entry.page - 1, parent=parent)
        del parents[entry.level:]
        parents.append(item)
    if entries:
        writer.page_mode = "/UseOutlines"
    with output.open("wb") as handle:
        writer.write(handle)
    return output


def _lines(page) -> list[dict]:
    """Words grouped into lines: text, size (most common), bold, x0, top, bottom, words."""
    words = page.extract_words(extra_attrs=["size", "fontname"], keep_blank_chars=False, use_text_flow=False)
    words.sort(key=lambda w: (round(w["top"]), w["x0"]))
    lines: list[dict] = []
    for word in words:
        line = lines[-1] if lines else None
        if line and abs(word["top"] - line["top"]) <= max(2.0, 0.3 * word["size"]):
            line["words"].append(word)
            line["bottom"] = max(line["bottom"], word["bottom"])
        else:
            lines.append({"top": word["top"], "bottom": word["bottom"], "words": [word]})
    for line in lines:
        line["words"].sort(key=lambda w: w["x0"])
        sizes = Counter()
        bold = 0
        for word in line["words"]:
            sizes[round(word["size"] * 2) / 2] += len(word["text"])
            if _is_bold(word["fontname"]):
                bold += len(word["text"])
        total = sum(len(w["text"]) for w in line["words"]) or 1
        line["size"] = sizes.most_common(1)[0][0]
        line["bold"] = bold / total > 0.6
        line["x0"] = line["words"][0]["x0"]
        line["text"] = " ".join(w["text"] for w in line["words"])
    return lines


def _is_bold(fontname: str) -> bool:
    return bool(re.search(r"bold|black|heavy|semibold|demi", fontname or "", re.I))


def _body_size(all_lines: list[dict]) -> float:
    weights = Counter()
    for line in all_lines:
        weights[line["size"]] += len(line["text"])
    return weights.most_common(1)[0][0] if weights else 0.0


def _heading_sizes(all_lines: list[dict], body: float, levels: int) -> list[float]:
    sizes = {line["size"] for line in all_lines if line["size"] >= body * 1.15 and _heading_like(line["text"])}
    return sorted(sizes, reverse=True)[:levels]


def _heading_like(text: str) -> bool:
    text = text.strip()
    return 1 < len(text) <= 120 and not re.fullmatch(r"[\d\W]+", text)


def suggest_outline(path: Path, pages: list[int], password: str | None = None, levels: int = 3) -> list[Bookmark]:
    """Best-effort bookmarks from lines set in a notably larger font than the body text."""
    with _plumber(path, password) as pdf:
        per_page = [(n, _lines(pdf.pages[n - 1])) for n in pages]
    all_lines = [line for _, lines in per_page for line in lines]
    body = _body_size(all_lines)
    sizes = _heading_sizes(all_lines, body, levels)
    entries: list[Bookmark] = []
    for number, lines in per_page:
        last = None
        for line in lines:
            if line["size"] not in sizes or not _heading_like(line["text"]):
                last = None
                continue
            level = sizes.index(line["size"])
            # A heading wrapped over two lines becomes one bookmark.
            if last and last.level == level and last.page == number and line["top"] - prev_bottom < line["size"]:
                last.title = f"{last.title} {line['text']}"
            else:
                last = Bookmark(line["text"], number, level)
                entries.append(last)
            prev_bottom = line["bottom"]
    # Levels may skip (a document with only level-1 and level-3 sizes); keep nesting valid.
    previous = -1
    for entry in entries:
        entry.level = min(entry.level, previous + 1)
        previous = entry.level
    return entries


# --------------------------------------------------------------------------------------------
# PDF to text / Markdown
# --------------------------------------------------------------------------------------------

def plain_text(reader: PdfReader, pages: list[int], layout: bool = False) -> tuple[str, list[int]]:
    """Text of each page with '--- Page n ---' separators, and the pages that had no text."""
    chunks, empty = [], []
    for number in pages:
        page = reader.pages[number - 1]
        try:
            text = page.extract_text(extraction_mode="layout") if layout else page.extract_text()
        except Exception:
            text = ""
        text = (text or "").rstrip() if layout else (text or "").strip()
        if not text.strip():
            empty.append(number)
        chunks.append(f"--- Page {number} ---\n{text}\n")
    return "\n".join(chunks), empty


_BULLET = re.compile(r"^([•◦▪‣●○■□\-*–·])\s+(.*)$")
_NUMBERED = re.compile(r"^(\d{1,3})[.)]\s+(.*)$")


def _inline(line: dict) -> str:
    """Line text with bold runs wrapped in ** (whole-line bold too)."""
    out: list[str] = []
    run: list[str] = []
    for word in line["words"]:
        if _is_bold(word["fontname"]):
            run.append(word["text"])
            continue
        if run:
            out.append(f"**{' '.join(run)}**")
            run = []
        out.append(word["text"])
    if run:
        out.append(f"**{' '.join(run)}**")
    return " ".join(out)


def _list_item(line: dict, bullet, numbered) -> str:
    words = line["words"]
    marker = bullet.group(1) if bullet else words[0]["text"][: len(numbered.group(1)) + 1]
    if words[0]["text"] == marker:
        rest = words[1:]
    else:
        rest = [{**words[0], "text": words[0]["text"][len(marker):].lstrip()}, *words[1:]]
    content = _inline({"words": [w for w in rest if w["text"]]})
    return f"{numbered.group(1)}. {content}" if numbered else f"- {content}"


def _join(pieces: list[str]) -> str:
    text = pieces[0]
    for piece in pieces[1:]:
        if text.endswith("-") and piece[:1].islower():
            text = text[:-1] + piece  # word hyphenated across the line break
        else:
            text = f"{text} {piece}"
    return text


def _markdown_page(lines: list[dict], sizes: list[float]) -> str:
    blocks: list[tuple[str, str]] = []  # (kind, text): kind is "h", "p" or "li"
    current: list[str] = []
    kind = ""
    start_x0 = 0.0
    last: dict | None = None

    def flush() -> None:
        nonlocal current
        if current:
            blocks.append((kind, _join(current)))
        current = []

    for line in lines:
        if line["size"] in sizes and _heading_like(line["text"]):
            level = sizes.index(line["size"]) + 1
            if (not current and blocks and last is not None and last.get("heading") == level
                    and line["top"] - last["bottom"] < line["size"]):
                blocks[-1] = ("h", f"{blocks[-1][1]} {line['text']}")  # heading wrapped onto two lines
            else:
                flush()
                blocks.append(("h", f"{'#' * level} {line['text']}"))
            line["heading"] = level
            last = line
            continue
        bullet, numbered = _BULLET.match(line["text"]), _NUMBERED.match(line["text"])
        gap = line["top"] - last["bottom"] if last is not None else 0.0
        continues = (
            current and last is not None and not last.get("heading")
            and gap <= max(line["size"], last["size"]) * 0.9
            and (kind == "p" or line["x0"] > start_x0 + 2)  # list items continue on indented lines
        )
        if bullet or numbered:
            flush()
            current, kind, start_x0 = [_list_item(line, bullet, numbered)], "li", line["x0"]
        elif continues:
            current.append(_inline(line))
        else:
            flush()
            current, kind, start_x0 = [_inline(line)], "p", line["x0"]
        last = line
    flush()

    out = ""
    for index, (block_kind, text) in enumerate(blocks):
        if index:
            out += "\n" if block_kind == "li" and blocks[index - 1][0] == "li" else "\n\n"
        out += text
    return out


def markdown(path: Path, pages: list[int], password: str | None = None) -> tuple[str, list[int]]:
    """Markdown from font sizes: headings, bold runs, joined paragraphs, bullets, '---' page breaks."""
    with _plumber(path, password) as pdf:
        per_page = [(n, _lines(pdf.pages[n - 1])) for n in pages]
    all_lines = [line for _, lines in per_page for line in lines]
    sizes = _heading_sizes(all_lines, _body_size(all_lines), 3)
    empty = [n for n, lines in per_page if not lines]
    text = "\n\n---\n\n".join(_markdown_page(lines, sizes) for _, lines in per_page)
    return text.strip() + "\n", empty
