"""Flatten a PDF: draw form fields and comments into the page so they can no longer be changed.

Each annotation to flatten is drawn from its normal appearance stream (/AP /N, the /AS state for
check boxes and radio buttons) as a Form XObject placed on its /Rect with the algorithm of PDF
32000 section 12.5.5 (the appearance /BBox, transformed by its /Matrix, is mapped onto /Rect).
The annotation is then removed from /Annots and its field from /AcroForm.

Hidden annotations (/F Hidden or NoView) are removed without being drawn. Fields without an
appearance get one generated first (text and choice fields with pypdf, check boxes and radio buttons
with a ZapfDingbats mark). Comments without an appearance are left in place and reported, since
there is nothing to draw for them.

``rasterize=True`` instead renders each page with pdfium (forms and annotations drawn) and replaces
it with that image: nothing survives as an editable object, and nothing as selectable text either.
"""

import io
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    IndirectObject,
    NameObject,
    NumberObject,
    StreamObject,
    TextStringObject,
)

from doctools.errors import DocToolsError

HIDDEN = 2
NO_ROTATE = 16
NO_VIEW = 32
PUSH_BUTTON = 1 << 16
RADIO = 1 << 15
SKIP_SUBTYPES = {"/Link", "/Widget", "/Popup"}
FIELD_KINDS = ("text", "checkbox", "radio", "choice", "button", "signature")
_MAX_DEPTH = 50


# ---------------------------------------------------------------- small helpers

def _obj(value):
    return value.get_object() if value is not None and hasattr(value, "get_object") else value


def _get(obj, key, default=None):
    if not isinstance(obj, DictionaryObject):
        return default
    return _obj(obj.get(key, default))


def _inherited(node, key):
    for _ in range(_MAX_DEPTH):
        if not isinstance(node, DictionaryObject):
            return None
        if key in node:
            return _obj(node[key])
        node = _get(node, "/Parent")
    return None


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def ranges(numbers: Iterable[int]) -> str:
    """[1, 2, 3, 5] -> '1-3, 5'."""
    parts: list[list[int]] = []
    for n in sorted(set(numbers)):
        if parts and parts[-1][1] == n - 1:
            parts[-1][1] = n
        else:
            parts.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in parts)


def _on_pages(pages: Iterable[int]) -> str:
    pages = sorted(set(pages))
    return f"on page {pages[0]}" if len(pages) == 1 else f"on {len(pages)} pages"


def _rect(annot) -> tuple[float, float, float, float] | None:
    rect = _get(annot, "/Rect")
    try:
        x0, y0, x1, y1 = (float(v) for v in rect)
    except Exception:  # noqa: BLE001 - missing or malformed /Rect
        return None
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _flags(annot) -> int:
    try:
        return int(_get(annot, "/F", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _hidden(annot) -> bool:
    return bool(_flags(annot) & (HIDDEN | NO_VIEW))


def _terminal_field(widget):
    if "/T" in widget or "/Parent" not in widget:
        return widget
    return _get(widget, "/Parent")


def field_kind(fld) -> str:
    ft = _inherited(fld, "/FT")
    flags = int(_inherited(fld, "/Ff") or 0)
    if ft == "/Btn":
        if flags & PUSH_BUTTON:
            return "button"
        return "radio" if flags & RADIO else "checkbox"
    return {"/Tx": "text", "/Ch": "choice", "/Sig": "signature"}.get(ft, "text")


def _filled(kind: str, fld, widget) -> bool:
    value = _inherited(fld, "/V")
    if kind in ("checkbox", "radio"):
        state = value if isinstance(value, NameObject) else _get(widget, "/AS")
        return isinstance(state, NameObject) and state != "/Off"
    if kind in ("text", "choice"):
        if isinstance(value, ArrayObject):
            return any(str(v) for v in value)
        return value is not None and str(value) != ""
    if kind == "signature":
        return value is not None
    return False


def _appearance(annot) -> tuple[bool, StreamObject | None]:
    """(has an /AP /N, the stream to draw or None when the current state draws nothing)."""
    normal = _get(_get(annot, "/AP"), "/N")
    if isinstance(normal, StreamObject):
        return True, normal
    if isinstance(normal, DictionaryObject):
        state = _get(annot, "/AS")
        if not isinstance(state, NameObject):
            value = _inherited(annot, "/V")
            state = value if isinstance(value, NameObject) else None
        stream = _get(normal, state) if state is not None and state in normal else None
        return True, stream if isinstance(stream, StreamObject) else None
    return False, None


def _annot_refs(page) -> list:
    annots = _get(page, "/Annots")
    return list(annots) if isinstance(annots, ArrayObject) else []


# ---------------------------------------------------------------- scan

@dataclass
class Scan:
    pages: int = 0
    fields: dict[str, dict[str, int]] = field(default_factory=lambda: {k: {"filled": 0, "empty": 0} for k in FIELD_KINDS})
    field_pages: set[int] = field(default_factory=set)
    fields_no_appearance: int = 0
    annotations: dict[str, int] = field(default_factory=dict)
    annotation_pages: dict[int, dict[str, int]] = field(default_factory=dict)
    annotations_no_appearance: int = 0
    hidden: int = 0
    popups: int = 0
    links: int = 0
    link_pages: set[int] = field(default_factory=set)

    @property
    def field_count(self) -> int:
        return sum(v["filled"] + v["empty"] for v in self.fields.values())

    @property
    def annotation_count(self) -> int:
        return sum(self.annotations.values())

    def as_dict(self) -> dict:
        filled = sum(v["filled"] for v in self.fields.values())
        affected = sorted(self.field_pages | set(self.annotation_pages))
        return {
            "pages": self.pages,
            "forms": {
                "total": self.field_count,
                "filled": filled,
                "empty": self.field_count - filled,
                "by_type": {k: v for k, v in self.fields.items() if v["filled"] or v["empty"]},
                "pages": sorted(self.field_pages),
                "no_appearance": self.fields_no_appearance,
            },
            "annotations": {
                "total": self.annotation_count,
                "by_type": dict(sorted(self.annotations.items())),
                "by_page": {str(p): dict(sorted(c.items())) for p, c in sorted(self.annotation_pages.items())},
                "pages": sorted(self.annotation_pages),
                "no_appearance": self.annotations_no_appearance,
                "hidden": self.hidden,
                "popups": self.popups,
            },
            "links": {"total": self.links, "pages": sorted(self.link_pages)},
            "first_affected_page": affected[0] if affected else None,
        }


def scan(reader: PdfReader, pages: Iterable[int] | None = None) -> Scan:
    result = Scan(pages=len(reader.pages))
    seen_fields: set[int] = set()
    numbers = list(pages) if pages is not None else range(1, len(reader.pages) + 1)
    for number in numbers:
        for ref in _annot_refs(reader.pages[number - 1]):
            annot = _obj(ref)
            if not isinstance(annot, DictionaryObject):
                continue
            subtype = _get(annot, "/Subtype")
            if subtype == "/Link":
                result.links += 1
                result.link_pages.add(number)
            elif subtype == "/Popup":
                result.popups += 1
            elif subtype == "/Widget":
                fld = _terminal_field(annot)
                kind = field_kind(fld)
                has_ap, _ = _appearance(annot)
                if not has_ap and kind != "button":
                    result.fields_no_appearance += 1
                result.field_pages.add(number)
                if id(fld) in seen_fields:
                    continue
                seen_fields.add(id(fld))
                result.fields[kind]["filled" if _filled(kind, fld, annot) else "empty"] += 1
            else:
                name = str(subtype or "/Unknown").lstrip("/")
                result.annotations[name] = result.annotations.get(name, 0) + 1
                per_page = result.annotation_pages.setdefault(number, {})
                per_page[name] = per_page.get(name, 0) + 1
                if _hidden(annot):
                    result.hidden += 1
                elif not _appearance(annot)[0]:
                    result.annotations_no_appearance += 1
    return result


# ---------------------------------------------------------------- generated appearances

def _check_appearance(writer: PdfWriter, widget, radio: bool) -> StreamObject | None:
    rect = _rect(widget)
    if rect is None:
        return None
    width, height = rect[2] - rect[0], rect[3] - rect[1]
    size = max(1.0, min(width, height) * 0.8)
    glyph, advance = ("l", 0.791) if radio else ("4", 0.846)
    x = (width - advance * size) / 2
    y = (height - 0.7 * size) / 2
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/ZapfDingbats"),
    })
    stream = DecodedStreamObject()
    stream.set_data(f"q BT 0 g /ZaDb {size:.2f} Tf {x:.2f} {y:.2f} Td ({glyph}) Tj ET Q".encode())
    stream.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Form"),
        NameObject("/BBox"): ArrayObject([FloatObject(0), FloatObject(0), FloatObject(width), FloatObject(height)]),
        NameObject("/Resources"): DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/ZaDb"): writer._add_object(font)}),
        }),
    })
    return stream


def _generate(writer: PdfWriter, page, widget, fld, kind: str) -> StreamObject | None:
    """An appearance for a field that has none, or None when that isn't possible."""
    if kind in ("checkbox", "radio"):
        return _check_appearance(writer, widget, kind == "radio")
    if kind in ("text", "choice"):
        from pypdf.generic._appearance_stream import TextStreamAppearance

        acro_form = _get(writer._root_object, "/AcroForm")
        if not isinstance(acro_form, DictionaryObject):
            acro_form = DictionaryObject()
        try:
            return TextStreamAppearance.from_text_annotation(writer, page, False, acro_form, fld, widget)
        except Exception:  # noqa: BLE001 - pypdf can fail on unusual fonts; the field is then left as is
            return None
    return None


# ---------------------------------------------------------------- drawing into the page

def _apply(m: list[float], x: float, y: float) -> tuple[float, float]:
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def _placement(stream: StreamObject, rect: tuple[float, float, float, float],
               rotate_about: tuple[float, float, int] | None) -> list[float] | None:
    """The cm that maps the appearance (BBox transformed by Matrix) onto the annotation's Rect."""
    try:
        bbox = [float(v) for v in _get(stream, "/BBox")]
        matrix = [float(v) for v in (_get(stream, "/Matrix") or [1, 0, 0, 1, 0, 0])]
    except Exception:  # noqa: BLE001
        return None
    if len(bbox) != 4 or len(matrix) != 6:
        return None
    corners = [_apply(matrix, x, y) for x in (bbox[0], bbox[2]) for y in (bbox[1], bbox[3])]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    bw, bh = max(xs) - min(xs), max(ys) - min(ys)
    rx0, ry0, rx1, ry1 = rect
    sx = (rx1 - rx0) / bw if bw > 1e-9 else 1.0
    sy = (ry1 - ry0) / bh if bh > 1e-9 else 1.0
    cm = [sx, 0.0, 0.0, sy, rx0 - min(xs) * sx, ry0 - min(ys) * sy]
    if rotate_about is not None:
        # NoRotate on a rotated page: keep the appearance upright, pivoting on the Rect's top-left corner.
        import math

        px, py, degrees = rotate_about
        a = math.radians(degrees)
        c, s = math.cos(a), math.sin(a)
        rot = [c, s, -s, c, px - c * px + s * py, py - s * px - c * py]
        cm = [
            cm[0] * rot[0] + cm[1] * rot[2], cm[0] * rot[1] + cm[1] * rot[3],
            cm[2] * rot[0] + cm[3] * rot[2], cm[2] * rot[1] + cm[3] * rot[3],
            cm[4] * rot[0] + cm[5] * rot[2] + rot[4], cm[4] * rot[1] + cm[5] * rot[3] + rot[5],
        ]
    return cm


def _num(value: float) -> str:
    text = f"{value:.5f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


class _PageDrawer:
    """Collects Do operators for one page, then appends them after the page's own content."""

    def __init__(self, writer: PdfWriter, page) -> None:
        self.writer = writer
        self.page = page
        self.ops: list[str] = []
        self.names: dict[int, str] = {}
        self.resources: DictionaryObject | None = None
        self.rotate = int(page.rotation or 0) % 360

    def _sub(self, category: str) -> DictionaryObject:
        if self.resources is None:
            resources = _obj(self.page.get_inherited("/Resources", None) if hasattr(self.page, "get_inherited") else None)
            self.resources = DictionaryObject(resources) if isinstance(resources, DictionaryObject) else DictionaryObject()
            self.page[NameObject("/Resources")] = self.resources
        current = _get(self.resources, category)
        copy = DictionaryObject(current) if isinstance(current, DictionaryObject) else DictionaryObject()
        self.resources[NameObject(category)] = copy
        return copy

    def _name(self, category: str, prefix: str, value) -> str:
        sub = self._sub(category)
        n = len(sub) + 1
        while NameObject(f"/{prefix}{n}") in sub:
            n += 1
        name = NameObject(f"/{prefix}{n}")
        sub[name] = value
        return name

    def draw(self, annot, stream: StreamObject, rect) -> bool:
        if "/Subtype" not in stream:
            stream[NameObject("/Subtype")] = NameObject("/Form")
        stream[NameObject("/Type")] = NameObject("/XObject")
        if "/BBox" not in stream:
            stream[NameObject("/BBox")] = ArrayObject([FloatObject(0), FloatObject(0),
                                                       FloatObject(rect[2] - rect[0]), FloatObject(rect[3] - rect[1])])
        pivot = (rect[0], rect[3], self.rotate) if self.rotate and _flags(annot) & NO_ROTATE else None
        cm = _placement(stream, rect, pivot)
        if cm is None:
            return False
        ref = getattr(stream, "indirect_reference", None)
        ref = ref if isinstance(ref, IndirectObject) else None
        if ref is None:
            ref = self.writer._add_object(stream)
        key = ref.idnum
        if key not in self.names:
            self.names[key] = self._name("/XObject", "DtFlat", ref)
        ops = ["q"]
        opacity = _get(annot, "/CA")
        if isinstance(opacity, (int, float)) and 0 <= float(opacity) < 1 and _get(annot, "/Subtype") != "/Widget":
            gs = DictionaryObject({NameObject("/CA"): FloatObject(opacity), NameObject("/ca"): FloatObject(opacity)})
            ops.append(f"{self._name('/ExtGState', 'DtFlatGS', gs)} gs")
        optional = annot.raw_get("/OC") if "/OC" in annot else None
        if optional is not None:
            ops.append(f"/OC {self._name('/Properties', 'DtFlatOC', optional)} BDC")
        ops.append(" ".join(_num(v) for v in cm) + " cm")
        ops.append(f"{self.names[key]} Do")
        if optional is not None:
            ops.append("EMC")
        ops.append("Q")
        self.ops.append("\n".join(ops))
        return True

    def finish(self) -> None:
        if not self.ops:
            return
        before, after = DecodedStreamObject(), DecodedStreamObject()
        before.set_data(b"q\n")
        after.set_data(("\nQ\n" + "\n".join(self.ops) + "\n").encode("latin-1"))
        contents = _obj(self.page.get("/Contents"))
        if isinstance(contents, ArrayObject):
            existing = list(contents)
        elif contents is not None:
            existing = [self.page.raw_get("/Contents")]
        else:
            existing = []
        existing = [ref if isinstance(ref, IndirectObject) else self.writer._add_object(_obj(ref)) for ref in existing]
        self.page[NameObject("/Contents")] = ArrayObject(
            [self.writer._add_object(before), *existing, self.writer._add_object(after)])


# ---------------------------------------------------------------- form tree cleanup

def _prune_fields(writer: PdfWriter, flattened_any_field: bool, keep_need_appearances: bool) -> None:
    """Drop fields with no widget left on any page; drop /AcroForm when nothing is left."""
    root = writer._root_object
    acro_form = _get(root, "/AcroForm")
    if not isinstance(acro_form, DictionaryObject):
        return
    remaining = {id(_obj(ref)) for page in writer.pages for ref in _annot_refs(page)}

    def keep(node, depth: int) -> bool:
        if depth > _MAX_DEPTH or not isinstance(node, DictionaryObject):
            return False
        kids = _get(node, "/Kids")
        alive = id(node) in remaining
        if isinstance(kids, ArrayObject):
            kept = ArrayObject(ref for ref in kids if keep(_obj(ref), depth + 1))
            if kept:
                node[NameObject("/Kids")] = kept
                alive = True
            else:
                del node["/Kids"]
        return alive

    fields = _get(acro_form, "/Fields")
    kept = ArrayObject(ref for ref in fields if keep(_obj(ref), 0)) if isinstance(fields, ArrayObject) else ArrayObject()
    if not kept:
        del root["/AcroForm"]
        return
    acro_form[NameObject("/Fields")] = kept
    order = _get(acro_form, "/CO")
    if isinstance(order, ArrayObject):
        still = ArrayObject(ref for ref in order if id(_obj(ref)) in remaining or keep(_obj(ref), 0))
        if still:
            acro_form[NameObject("/CO")] = still
        else:
            del acro_form["/CO"]
    if flattened_any_field:
        acro_form.pop("/XFA", None)
        if not keep_need_appearances:
            acro_form.pop("/NeedAppearances", None)


# ---------------------------------------------------------------- flatten

@dataclass
class Result:
    fields: int = 0
    comments: int = 0
    pages: set[int] = field(default_factory=set)
    links_kept: int = 0
    links_removed: int = 0
    skipped_fields: int = 0
    skipped_comments: int = 0
    rasterized: int = 0
    dpi: int = 0
    first_affected_page: int | None = None

    def summary(self) -> str:
        parts = []
        what = " and ".join(p for p in (
            _plural(self.fields, "form field") if self.fields else "",
            _plural(self.comments, "comment") if self.comments else "",
        ) if p)
        if self.rasterized:
            head = f"turned {_plural(self.rasterized, 'page')} into images at {self.dpi} dpi"
            parts.append(f"{head} with {what}" if what else head)
        elif what:
            parts.append(f"flattened {what} {_on_pages(self.pages)}")
        if self.links_removed:
            parts.append(f"removed {_plural(self.links_removed, 'link')}")
        if self.links_kept:
            parts.append(f"kept {_plural(self.links_kept, 'link')}")
        if self.skipped_fields:
            parts.append(f"left {_plural(self.skipped_fields, 'form field')} that "
                         f"{'has' if self.skipped_fields == 1 else 'have'} no appearance")
        if self.skipped_comments:
            parts.append(f"left {_plural(self.skipped_comments, 'comment')} that "
                         f"{'has' if self.skipped_comments == 1 else 'have'} no appearance")
        if self.rasterized:
            parts.append("text is no longer selectable; use OCR to make it searchable")
        return "; ".join(parts)


def _process_page(writer: PdfWriter, page, number: int, *, forms: bool, annotations: bool,
                  keep_links: bool, result: Result) -> None:
    refs = _annot_refs(page)
    if not refs:
        return
    drawer = _PageDrawer(writer, page)
    removed: set[int] = set()
    fields_done: set[int] = set()
    fields_skipped: set[int] = set()
    touched = False
    for ref in refs:
        annot = _obj(ref)
        if not isinstance(annot, DictionaryObject):
            continue
        subtype = _get(annot, "/Subtype")
        if subtype == "/Popup":
            continue
        if subtype == "/Link":
            if keep_links:
                result.links_kept += 1
                continue
            hidden = _hidden(annot)
            _, stream = _appearance(annot)
            rect = _rect(annot)
            if stream is not None and rect is not None and not hidden:
                drawer.draw(annot, stream, rect)
            removed.add(id(annot))
            result.links_removed += 1
            continue
        if subtype == "/Widget":
            if not forms:
                continue
            fld = _terminal_field(annot)
            kind = field_kind(fld)
            has_ap, stream = _appearance(annot)
            rect = _rect(annot)
            if not _hidden(annot) and rect is not None:
                if not has_ap and kind != "button" and _filled(kind, fld, annot):
                    stream = _generate(writer, page, annot, fld, kind)
                    if stream is None:
                        fields_skipped.add(id(fld))
                        continue
                if stream is not None and not drawer.draw(annot, stream, rect):
                    fields_skipped.add(id(fld))
                    continue
            removed.add(id(annot))
            fields_done.add(id(fld))
            touched = True
            continue
        if not annotations:
            continue
        has_ap, stream = _appearance(annot)
        rect = _rect(annot)
        if not _hidden(annot):
            if not has_ap or rect is None:
                result.skipped_comments += 1
                continue
            if stream is not None and not drawer.draw(annot, stream, rect):
                result.skipped_comments += 1
                continue
        removed.add(id(annot))
        result.comments += 1
        touched = True

    # Popups go with their parent; popups with no parent (or one elsewhere) go with the comments.
    present = {id(_obj(ref)) for ref in refs}
    for ref in refs:
        annot = _obj(ref)
        if isinstance(annot, DictionaryObject) and _get(annot, "/Subtype") == "/Popup":
            parent = _get(annot, "/Parent")
            if id(parent) in removed or (annotations and (parent is None or id(parent) not in present)):
                removed.add(id(annot))

    drawer.finish()
    result.fields += len(fields_done - fields_skipped)
    result.skipped_fields += len(fields_skipped - fields_done)
    if touched:
        result.pages.add(number)
    if removed:
        kept = ArrayObject(ref for ref in refs if id(_obj(ref)) not in removed)
        if kept:
            page[NameObject("/Annots")] = kept
        else:
            del page["/Annots"]


def _rasterize_pages(writer: PdfWriter, path: Path, password: str | None, numbers: list[int], dpi: int,
                     keep_links: bool, result: Result, progress: Callable[[int, int], None] | None) -> None:
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(str(path), password=password or None)
    except pdfium.PdfiumError as error:
        raise DocToolsError(f"Could not open {path.name}: {error}") from None
    try:
        document.init_forms()
        for done, number in enumerate(numbers, start=1):
            page = writer.pages[number - 1]
            source = document[number - 1]
            try:
                image = source.render(scale=dpi / 72, may_draw_forms=True, draw_annots=True).to_pil()
            finally:
                source.close()
            if image.mode != "RGB":
                image = image.convert("RGB")
            _replace_with_image(writer, page, image, keep_links, result)
            result.pages.add(number)
            if progress:
                progress(done, len(numbers))
    finally:
        document.close()
    result.rasterized = len(numbers)
    result.dpi = dpi


def _replace_with_image(writer: PdfWriter, page, image, keep_links: bool, result: Result) -> None:
    box = page.cropbox
    cx0, cy0 = float(box.left), float(box.bottom)
    cw, ch = float(box.width), float(box.height)
    rotate = int(page.rotation or 0) % 360
    width, height = (ch, cw) if rotate in (90, 270) else (cw, ch)

    def move(x: float, y: float) -> tuple[float, float]:
        u, v = x - cx0, y - cy0
        return {0: (u, v), 90: (v, cw - u), 180: (cw - u, ch - v), 270: (ch - v, u)}.get(rotate, (u, v))

    links = ArrayObject()
    for ref in _annot_refs(page):
        annot = _obj(ref)
        if not isinstance(annot, DictionaryObject):
            continue
        subtype = _get(annot, "/Subtype")
        if subtype == "/Link":
            rect = _rect(annot)
            if keep_links and rect is not None:
                (ax, ay), (bx, by) = move(rect[0], rect[1]), move(rect[2], rect[3])
                annot[NameObject("/Rect")] = ArrayObject(FloatObject(round(v, 3)) for v in
                                                         (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
                annot.pop("/QuadPoints", None)
                links.append(ref)
                result.links_kept += 1
            else:
                result.links_removed += 1
        elif subtype == "/Widget":
            result.fields += 1
        elif subtype != "/Popup":
            result.comments += 1

    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85, optimize=True)
    picture = StreamObject()
    picture._data = buffer.getvalue()
    picture.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(image.width),
        NameObject("/Height"): NumberObject(image.height),
        NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
        NameObject("/BitsPerComponent"): NumberObject(8),
        NameObject("/Filter"): NameObject("/DCTDecode"),
    })
    content = DecodedStreamObject()
    content.set_data(f"q {_num(width)} 0 0 {_num(height)} 0 0 cm /Page Do Q".encode())
    for key in ("/CropBox", "/BleedBox", "/TrimBox", "/ArtBox", "/Rotate", "/Annots", "/Group",
                "/UserUnit", "/Thumb", "/PieceInfo", "/StructParents", "/Tabs", "/AA", "/VP"):
        page.pop(key, None)
    page[NameObject("/MediaBox")] = ArrayObject([NumberObject(0), NumberObject(0), FloatObject(width), FloatObject(height)])
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/XObject"): DictionaryObject({NameObject("/Page"): writer._add_object(picture)}),
    })
    page[NameObject("/Contents")] = writer._add_object(content)
    if links:
        page[NameObject("/Annots")] = links


def flatten(reader: PdfReader, output: Path, *, pages: list[int] | None = None, forms: bool = True,
            annotations: bool = True, keep_links: bool = True, rasterize: bool = False, dpi: int = 200,
            path: Path | None = None, password: str | None = None,
            progress: Callable[[int, int], None] | None = None) -> Result:
    """Write a flattened copy of the document to `output`."""
    numbers = list(pages) if pages is not None else list(range(1, len(reader.pages) + 1))
    found = scan(reader, numbers)
    result = Result()
    affected = found.as_dict()["first_affected_page"]
    result.first_affected_page = affected

    writer = PdfWriter(clone_from=reader)
    if rasterize:
        if not 36 <= dpi <= 600:
            raise DocToolsError("DPI must be between 36 and 600")
        if path is None:
            raise DocToolsError("Turning pages into images needs the source file")
        _rasterize_pages(writer, path, password, numbers, dpi, keep_links, result, progress)
        result.first_affected_page = affected or (numbers[0] if numbers else None)
        _prune_fields(writer, True, False)
    else:
        wanted = (found.field_count if forms else 0) + (found.annotation_count + found.popups if annotations else 0)
        if not wanted and (keep_links or not found.links):
            where = "on the chosen pages" if pages is not None else "in this PDF"
            kinds = " or ".join(k for k, on in (("form fields", forms), ("comments", annotations)) if on)
            raise DocToolsError(f"Nothing to flatten: no {kinds or 'annotations'} {where}")
        for number in numbers:
            _process_page(writer, writer.pages[number - 1], number, forms=forms, annotations=annotations,
                          keep_links=keep_links, result=result)
        if not (result.fields or result.comments or result.links_removed):
            if result.skipped_fields or result.skipped_comments:
                raise DocToolsError("Nothing could be flattened: the form fields and comments here have no appearance to draw")
        _prune_fields(writer, forms and bool(result.fields), keep_need_appearances=bool(result.skipped_fields))
        if not result.pages and result.links_removed:
            result.first_affected_page = None

    writer.compress_identical_objects(remove_duplicates=False, remove_unreferenced=True)
    with output.open("wb") as handle:
        writer.write(handle)
    return result
