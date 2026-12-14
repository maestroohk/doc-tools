"""Fill PDF forms: list AcroForm fields, fill them from a dict, a CSV or an Excel sheet, optionally flatten."""

from __future__ import annotations

import csv
import difflib
import io
import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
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

# Field flags (PDF 32000-1, 12.7.3 and 12.7.4).
READ_ONLY = 1
REQUIRED = 1 << 1
MULTILINE = 1 << 12
PASSWORD = 1 << 13
RADIO = 1 << 15
PUSH_BUTTON = 1 << 16
COMBO = 1 << 17
EDIT = 1 << 18
MULTI_SELECT = 1 << 21

# Annotation flags.
HIDDEN = 1 << 1
NO_VIEW = 1 << 5

TYPE_LABELS = {
    "text": "text",
    "multiline": "multiline text",
    "checkbox": "checkbox",
    "radio": "radio group",
    "dropdown": "dropdown",
    "listbox": "list box",
    "signature": "signature",
    "button": "button",
}
FILLABLE = {"text", "multiline", "checkbox", "radio", "dropdown", "listbox"}
_INHERITED = ("/FT", "/Ff", "/V", "/DV", "/Opt", "/MaxLen", "/DA")
TRUE_WORDS = {"true", "yes", "y", "on", "1", "x", "checked"}
FALSE_WORDS = {"false", "no", "n", "off", "0", "unchecked", ""}


@dataclass
class Widget:
    page: int | None  # 1-based
    rect: list[float] | None  # [left, top, width, height] as fractions of the visible page
    annotation: DictionaryObject = field(repr=False)


@dataclass
class Field:
    name: str
    kind: str
    label: str | None
    value: object
    options: list[dict] = field(default_factory=list)  # [{"value", "label"}]
    required: bool = False
    read_only: bool = False
    max_length: int | None = None
    editable: bool = False
    multi_select: bool = False
    widgets: list[Widget] = field(default_factory=list)
    node: DictionaryObject | None = field(default=None, repr=False)
    states: dict[str, str] = field(default_factory=dict, repr=False)  # option value -> appearance state name

    @property
    def type_label(self) -> str:
        return TYPE_LABELS[self.kind]

    @property
    def pages(self) -> list[int]:
        return sorted({w.page for w in self.widgets if w.page})

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind,
            "type": self.type_label,
            "label": self.label,
            "value": self.value,
            "options": self.options,
            "required": self.required,
            "read_only": self.read_only,
            "max_length": self.max_length,
            "editable": self.editable,
            "multi_select": self.multi_select,
            "pages": self.pages,
            "widgets": [{"page": w.page, "rect": w.rect} for w in self.widgets],
        }


@dataclass
class Form:
    fields: list[Field]
    xfa: str  # "none", "hybrid" (XFA plus AcroForm fields) or "only" (XFA without AcroForm fields)

    @property
    def note(self) -> str | None:
        if self.xfa == "only":
            return (
                "This is an XFA form (made with Adobe LiveCycle Designer). XFA forms are not supported, "
                "and this file has no regular form fields to fall back on. Open it in Adobe Acrobat Reader to fill it."
            )
        if self.xfa == "hybrid":
            return (
                "This form also contains an XFA version. The regular form fields are used; the XFA part is "
                "removed from filled copies so every viewer shows the filled values."
            )
        if not self.fields:
            return "This PDF has no form fields. To type or sign anywhere on the page, use Fill & sign."
        return None

    def get(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)

    def to_json(self) -> dict:
        return {"fields": [f.to_json() for f in self.fields], "xfa": self.xfa, "note": self.note}


# ---------------------------------------------------------------------------------------------------
# Reading fields


def _text(value) -> str:
    if value is None:
        return ""
    value = value.get_object() if isinstance(value, IndirectObject) else value
    if isinstance(value, StreamObject):  # rich text values are stored as streams
        return value.get_data().decode("utf-8", "replace")
    return str(value)


def _state(name) -> str:
    """An appearance state name without its slash ('/Yes' -> 'Yes')."""
    return str(name)[1:] if str(name).startswith("/") else str(name)


def _page_boxes(pages) -> list[tuple[tuple[float, float, float, float], int]]:
    boxes = []
    for page in pages:
        box = page.cropbox
        boxes.append(((float(box.left), float(box.bottom), float(box.right), float(box.top)), int(page.rotation or 0) % 360))
    return boxes


def _fraction_rect(rect, box, rotation) -> list[float] | None:
    try:
        x1, y1, x2, y2 = (float(v) for v in rect)
    except (TypeError, ValueError):
        return None
    bx1, by1, bx2, by2 = box
    width, height = bx2 - bx1, by2 - by1
    if width <= 0 or height <= 0:
        return None
    left = (min(x1, x2) - bx1) / width
    top = (by2 - max(y1, y2)) / height
    w = abs(x2 - x1) / width
    h = abs(y2 - y1) / height
    # Turn into the coordinates of the page as it is displayed (viewers apply /Rotate clockwise).
    if rotation == 90:
        left, top, w, h = 1 - (top + h), left, h, w
    elif rotation == 180:
        left, top = 1 - (left + w), 1 - (top + h)
    elif rotation == 270:
        left, top, w, h = top, 1 - (left + w), h, w
    return [round(v, 5) for v in (left, top, w, h)]


def _ref_id(ref) -> int | None:
    if isinstance(ref, IndirectObject):
        return ref.idnum
    reference = getattr(ref, "indirect_reference", None)
    return reference.idnum if reference is not None else None


def _on_states(widget: DictionaryObject) -> list[str]:
    ap = widget.get("/AP")
    normal = ap.get_object().get("/N") if ap is not None else None
    normal = normal.get_object() if normal is not None else None
    if isinstance(normal, DictionaryObject) and not isinstance(normal, StreamObject):
        return [_state(k) for k in normal if k != "/Off"]
    return []


def _choice_options(opt) -> list[dict]:
    options = []
    for item in opt.get_object() if opt is not None else []:
        item = item.get_object()
        if isinstance(item, ArrayObject) and len(item) >= 2:
            options.append({"value": _text(item[0]), "label": _text(item[1])})
        else:
            options.append({"value": _text(item), "label": _text(item)})
    return options


def _build_field(name: str, attrs: dict, widgets: list[Widget], node: DictionaryObject) -> Field:
    ft = attrs.get("/FT")
    flags = int(attrs.get("/Ff", 0) or 0)
    label = _text(node.get("/TU")).strip() or None  # tooltips are not inherited from parents
    max_length = attrs.get("/MaxLen")
    result = Field(
        name=name,
        kind="text",
        label=label,
        value=None,
        required=bool(flags & REQUIRED),
        read_only=bool(flags & READ_ONLY),
        max_length=int(max_length) if max_length is not None else None,
        widgets=widgets,
        node=node,
    )
    raw = attrs.get("/V")
    raw = raw.get_object() if isinstance(raw, IndirectObject) else raw
    if ft == "/Btn":
        if flags & PUSH_BUTTON:
            result.kind = "button"
            return result
        result.kind = "radio" if flags & RADIO else "checkbox"
        export = [_text(v) for v in attrs.get("/Opt", ArrayObject()).get_object()] if "/Opt" in attrs else []
        for widget in widgets:
            for state in _on_states(widget.annotation):
                value = export[int(state)] if state.isdigit() and int(state) < len(export) else state
                if value not in result.states:
                    result.states[value] = state
        if not result.states and result.kind == "checkbox":
            result.states["Yes"] = "Yes"
        result.options = [{"value": v, "label": v} for v in result.states]
        current = _state(raw) if raw is not None else None
        if current is None:  # no /V: fall back to what the widgets show
            current = next((_state(w.annotation["/AS"]) for w in widgets if w.annotation.get("/AS") not in (None, "/Off")), None)
        selected = next((v for v, s in result.states.items() if s == current), None)
        result.value = selected is not None if result.kind == "checkbox" else selected
    elif ft == "/Ch":
        result.kind = "dropdown" if flags & COMBO else "listbox"
        result.editable = bool(flags & COMBO and flags & EDIT)
        result.multi_select = bool(flags & MULTI_SELECT) and not flags & COMBO
        result.options = _choice_options(attrs.get("/Opt"))
        if isinstance(raw, ArrayObject):
            values = [_text(v) for v in raw]
            result.value = values if result.multi_select else (values[0] if values else "")
        else:
            value = _text(raw)
            result.value = ([value] if value else []) if result.multi_select else value
    elif ft == "/Sig":
        result.kind = "signature"
    else:
        result.kind = "multiline" if flags & MULTILINE else "text"
        result.value = _text(raw)
    return result


def _root(doc):
    return doc.root_object


def read_form(doc: PdfReader | PdfWriter) -> Form:
    """Every terminal AcroForm field of a reader or writer, in document order."""
    root = _root(doc)
    acro = root.get("/AcroForm")
    acro = acro.get_object() if acro is not None else None
    if not isinstance(acro, DictionaryObject):
        return Form([], "none")
    pages = list(doc.pages)
    boxes = _page_boxes(pages)
    annot_page: dict[int, int] = {}
    page_ids: dict[int, int] = {}
    for index, page in enumerate(pages):
        page_id = _ref_id(page)
        if page_id is not None:
            page_ids[page_id] = index
        for ref in page.get("/Annots", None) or []:
            ref_id = _ref_id(ref)
            if ref_id is not None:
                annot_page.setdefault(ref_id, index)

    def widget_of(ref) -> Widget:
        annotation = ref.get_object()
        index = annot_page.get(_ref_id(ref))
        if index is None and "/P" in annotation:
            index = page_ids.get(_ref_id(annotation.raw_get("/P")))
        rect = None
        if index is not None and "/Rect" in annotation:
            rect = _fraction_rect(annotation["/Rect"], *boxes[index])
        return Widget(page=None if index is None else index + 1, rect=rect, annotation=annotation)

    fields: list[Field] = []
    seen: set[int] = set()

    def walk(ref, parent_name: str, inherited: dict) -> None:
        node = ref.get_object()
        if not isinstance(node, DictionaryObject):
            return
        node_id = _ref_id(ref)
        if node_id is not None:
            if node_id in seen:
                return
            seen.add(node_id)
        partial = _text(node.get("/T")) if "/T" in node else ""
        name = f"{parent_name}.{partial}" if parent_name and partial else partial or parent_name
        attrs = dict(inherited)
        for key in _INHERITED:
            if key in node:
                attrs[key] = node[key]
        kids = list(node.get("/Kids", None) or [])
        child_fields = [k for k in kids if isinstance(k.get_object(), DictionaryObject) and "/T" in k.get_object()]
        if child_fields:
            for kid in child_fields:
                walk(kid, name, attrs)
            return
        if not name or "/FT" not in attrs:
            return
        widgets = [widget_of(k) for k in kids] if kids else [widget_of(ref)] if node.get("/Subtype") == "/Widget" or "/Rect" in node else []
        fields.append(_build_field(name, attrs, widgets, node))

    for ref in acro.get("/Fields", None) or []:
        walk(ref, "", {})

    xfa = "none"
    if "/XFA" in acro:
        xfa = "hybrid" if fields else "only"
    return Form(fields, xfa)


# ---------------------------------------------------------------------------------------------------
# Values


def _suggest(name: str, form: Form) -> str:
    names = [f.name for f in form.fields]
    by_label = {f.label.lower(): f.name for f in form.fields if f.label}
    close = difflib.get_close_matches(name, names, n=3, cutoff=0.5)
    close += [by_label[m] for m in difflib.get_close_matches(name.lower(), list(by_label), n=3, cutoff=0.6)]
    close = list(dict.fromkeys(close))[:3]
    if close:
        return f"No field named '{name}'. Did you mean {', '.join(repr(c) for c in close)}?"
    return f"No field named '{name}'. Run `doctools pdf form-fields` to list the field names."


def _option_value(field_: Field, text: str) -> str | None:
    """The export value of the option matching text (by value, then by label, case-insensitively)."""
    for option in field_.options:
        if option["value"] == text:
            return option["value"]
    lowered = text.strip().lower()
    for key in ("value", "label"):
        for option in field_.options:
            if option[key].strip().lower() == lowered:
                return option["value"]
    return None


def _choices(field_: Field) -> str:
    shown = [o["value"] for o in field_.options][:10]
    more = "…" if len(field_.options) > 10 else ""
    return ", ".join(shown) + more


def normalize(field_: Field, value) -> object:
    """Check a value for a field; returns the value to store (str, bool, list or None to clear)."""
    name = field_.name
    if field_.kind not in FILLABLE:
        raise DocToolsError(f"'{name}' is a {field_.type_label} field and can't be filled here")
    if field_.read_only:
        raise DocToolsError(f"'{name}' is read-only")
    if field_.kind == "checkbox":
        if isinstance(value, bool) or value is None:
            return bool(value)
        if isinstance(value, (int, float)):
            return bool(value)
        text = str(value).strip()
        if text.lower() in TRUE_WORDS:
            return True
        if text.lower() in FALSE_WORDS:
            return False
        if _option_value(field_, text) is not None:
            return True
        raise DocToolsError(f"'{name}' is a checkbox: use true or false (or its export value {_choices(field_)})")
    if field_.kind == "radio":
        text = "" if value is None or value is False else str(value).strip()
        if not text or text.lower() == "off":
            return None
        option = _option_value(field_, text)
        if option is None:
            raise DocToolsError(f"'{text}' is not an option of '{name}'; choose one of {_choices(field_)}")
        return option
    if field_.kind == "listbox" and field_.multi_select:
        items = value if isinstance(value, list) else [] if value in (None, "") else [v for v in str(value).split(";")]
        chosen = []
        for item in items:
            option = _option_value(field_, str(item))
            if option is None:
                raise DocToolsError(f"'{item}' is not an option of '{name}'; choose from {_choices(field_)}")
            chosen.append(option)
        return chosen
    if isinstance(value, list):
        raise DocToolsError(f"'{name}' takes a single value, not a list")
    if isinstance(value, bool):
        value = "Yes" if value else ""
    text = "" if value is None else str(value) if not isinstance(value, float) or not value.is_integer() else str(int(value))
    if field_.kind in ("dropdown", "listbox") and text:
        option = _option_value(field_, text)
        if option is None:
            if not field_.editable:
                raise DocToolsError(f"'{text}' is not an option of '{name}'; choose one of {_choices(field_)}")
            return text
        return option
    if field_.max_length is not None and len(text) > field_.max_length:
        raise DocToolsError(f"'{name}' takes at most {field_.max_length} characters ({len(text)} given)")
    if field_.kind == "text":
        text = text.replace("\r\n", " ").replace("\n", " ")
    return text


def resolve(form: Form, values: dict) -> list[tuple[Field, object]]:
    if form.xfa == "only":
        raise DocToolsError(form.note or "XFA forms are not supported")
    if not form.fields:
        raise DocToolsError("This PDF has no form fields to fill. To type or sign anywhere on the page, use Fill & sign")
    plan = []
    for name, value in values.items():
        target = form.get(name)
        if target is None:
            raise DocToolsError(_suggest(name, form))
        plan.append((target, normalize(target, value)))
    return plan


# ---------------------------------------------------------------------------------------------------
# Filling


@contextmanager
def _quiet_pypdf():
    logger = logging.getLogger("pypdf")
    level = logger.level
    logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        logger.setLevel(level)


def _set_button(field_: Field, value) -> None:
    if field_.kind == "checkbox":
        state = next(iter(field_.states.values()), "Yes") if value else None
        if value and isinstance(value, str) and value in field_.states:
            state = field_.states[value]
    else:
        state = field_.states.get(value) if value else None
    field_.node[NameObject("/V")] = NameObject(f"/{state}" if state else "/Off")
    for widget in field_.widgets:
        annotation = widget.annotation
        states = _on_states(annotation)
        annotation[NameObject("/AS")] = NameObject(f"/{state}" if state and (state in states or not states) else "/Off")


def _set_text_values(writer: PdfWriter, form: Form, items: list[tuple[Field, object]]) -> None:
    """Text and dropdown values, with appearance streams generated by pypdf."""
    # pypdf matches a key against a widget's full name *or* its last name part, so a key like
    # "name" would also hit "person.name". Rename such other fields while each key is filled.
    by_partial: dict[str, list[Field]] = {}
    for other in form.fields:
        by_partial.setdefault(_text(other.node.get("/T")), []).append(other)
    for field_, value in items:
        clashes = [o.node for o in by_partial.get(field_.name, []) if o.name != field_.name]
        saved = [(node, node["/T"]) for node in clashes]
        try:
            for i, node in enumerate(clashes):
                node[NameObject("/T")] = type(node["/T"])(f"\u0000doctools{i}")
            pages = sorted({w.page for w in field_.widgets if w.page})
            target = [writer.pages[n - 1] for n in pages] or None
            writer.update_page_form_field_values(target, {field_.name: value}, auto_regenerate=None)
        finally:
            for node, original in saved:
                node[NameObject("/T")] = original


_DA = re.compile(r"/([^\s/\[\]()<>{}%]+)\s+([\d.]+)\s+Tf")


def _pdf_string(text: str) -> str:
    encoded = text.encode("cp1252", "replace").decode("latin-1")
    return "(" + encoded.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def _font_for(writer: PdfWriter, field_: Field) -> tuple[str, float, DictionaryObject, str]:
    """Font resource name, size (0 = auto), font dictionary and colour operator from the field's /DA."""
    acro = writer.root_object["/AcroForm"].get_object()
    da = _text(field_.node.get_inherited("/DA", acro.get("/DA")) if hasattr(field_.node, "get_inherited") else acro.get("/DA"))
    match = _DA.search(da)
    name, size = (match.group(1), float(match.group(2))) if match else ("Helv", 0.0)
    colour = da[match.end():].strip() if match else "0 g"
    fonts = acro.get("/DR", DictionaryObject()).get_object().get("/Font", DictionaryObject()).get_object()
    font = fonts.get(f"/{name}")
    if font is None:
        name = "Helv"
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        })
    return name, size, font, colour or "0 g"


def _set_listbox(writer: PdfWriter, field_: Field, value) -> None:
    """A list box shows every option, one per line, with the chosen ones highlighted."""
    chosen = value if isinstance(value, list) else [value] if value else []
    if field_.multi_select:
        field_.node[NameObject("/V")] = ArrayObject(TextStringObject(v) for v in chosen)
    else:
        field_.node[NameObject("/V")] = TextStringObject(chosen[0] if chosen else "")
    indices = [i for i, o in enumerate(field_.options) if o["value"] in chosen]
    if indices:
        field_.node[NameObject("/I")] = ArrayObject(NumberObject(i) for i in indices)
    else:
        field_.node.pop("/I", None)
    name, size, font, colour = _font_for(writer, field_)
    for widget in field_.widgets:
        x1, y1, x2, y2 = (float(v) for v in widget.annotation["/Rect"])
        width, height = abs(x2 - x1), abs(y2 - y1)
        line = size * 1.15 if size else max(8.0, min(14.0, height / max(1, len(field_.options))))
        font_size = size or line / 1.15
        ops_ = ["/Tx BMC", "q", f"1 1 {width - 2:.2f} {height - 2:.2f} re W n"]
        for i, option in enumerate(field_.options):
            top = height - 1 - i * line
            if top - line < 0:
                break
            if i in indices:
                ops_.append(f"0.6 0.75 0.95 rg 1 {top - line:.2f} {width - 2:.2f} {line:.2f} re f")
            ops_.append(f"BT /{name} {font_size:.2f} Tf {colour} 3 {top - line + line * 0.25:.2f} Td {_pdf_string(option['label'])} Tj ET")
        ops_ += ["Q", "EMC"]
        stream = DecodedStreamObject()
        stream.set_data("\n".join(ops_).encode("latin-1"))
        stream.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): ArrayObject([NumberObject(0), NumberObject(0), FloatObject(width), FloatObject(height)]),
            NameObject("/Resources"): DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject(f"/{name}"): font}),
            }),
        })
        widget.annotation[NameObject("/AP")] = DictionaryObject({NameObject("/N"): writer._add_object(stream)})


def _apply(writer: PdfWriter, form: Form, plan: list[tuple[Field, object]]) -> None:
    with _quiet_pypdf():
        _set_text_values(writer, form, [(f, v) for f, v in plan if f.kind in ("text", "multiline", "dropdown")])
        for field_, value in plan:
            if field_.kind in ("checkbox", "radio"):
                _set_button(field_, value)
            elif field_.kind == "listbox":
                _set_listbox(writer, field_, value)


def _missing_appearances(form: Form, filled: set[str]) -> list[tuple[Field, object]]:
    """Fields that hold a value but have no appearance to show it (they would vanish when flattened)."""
    missing = []
    for f in form.fields:
        if f.name in filled or f.kind not in ("text", "multiline", "dropdown", "listbox") or f.value in ("", None, []):
            continue
        if any(_normal_appearance(w.annotation) is None for w in f.widgets):
            missing.append((f, f.value))
    return missing


def _fill_writer(reader: PdfReader, values: dict, flatten: bool = False) -> tuple[PdfWriter, int]:
    writer = PdfWriter(clone_from=reader)
    form = read_form(writer)
    plan = resolve(form, values)
    _apply(writer, form, plan)
    if flatten:
        _apply(writer, form, _missing_appearances(form, {f.name for f, _ in plan}))
        flatten_form(writer)
    else:
        writer.set_need_appearances_writer(True)
        writer.root_object["/AcroForm"].get_object().pop("/XFA", None)
    return writer, len(plan)


def fill(reader: PdfReader, values: dict, output: Path, flatten: bool = False) -> int:
    """Fill the fields named in values; returns how many fields were filled."""
    writer, count = _fill_writer(reader, values, flatten)
    with output.open("wb") as handle:
        writer.write(handle)
    return count


# ---------------------------------------------------------------------------------------------------
# Flattening


def _normal_appearance(annotation: DictionaryObject) -> StreamObject | None:
    ap = annotation.get("/AP")
    if ap is None:
        return None
    normal = ap.get_object().get("/N")
    normal = normal.get_object() if normal is not None else None
    if isinstance(normal, StreamObject):
        return normal
    if isinstance(normal, DictionaryObject):
        state = annotation.get("/AS")
        if state is None:
            return None
        stream = normal.get(state)
        stream = stream.get_object() if stream is not None else None
        return stream if isinstance(stream, StreamObject) else None
    return None


def _page_resources(page) -> DictionaryObject:
    resources = page.get("/Resources")
    if resources is None:
        inherited = page.get_inherited("/Resources", None)
        resources = DictionaryObject(inherited.get_object()) if inherited is not None else DictionaryObject()
        page[NameObject("/Resources")] = resources
    return resources.get_object()


def _stamp_matrix(stream: StreamObject, rect) -> tuple[float, ...] | None:
    """Matrix that maps an appearance's (transformed) bounding box onto the widget rectangle."""
    try:
        bx1, by1, bx2, by2 = (float(v) for v in stream["/BBox"])
        a, b, c, d, e, f = (float(v) for v in stream.get("/Matrix", [1, 0, 0, 1, 0, 0]))
        rx1, ry1, rx2, ry2 = (float(v) for v in rect)
    except (KeyError, TypeError, ValueError):
        return None
    corners = [(a * x + c * y + e, b * x + d * y + f) for x in (bx1, bx2) for y in (by1, by2)]
    xs, ys = [p[0] for p in corners], [p[1] for p in corners]
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    rx1, rx2 = sorted((rx1, rx2))
    ry1, ry2 = sorted((ry1, ry2))
    if width <= 0 or height <= 0 or rx2 <= rx1 or ry2 <= ry1:
        return None
    sx, sy = (rx2 - rx1) / width, (ry2 - ry1) / height
    return sx, 0, 0, sy, rx1 - min(xs) * sx, ry1 - min(ys) * sy


def flatten_form(writer: PdfWriter) -> int:
    """Draw every visible form field's appearance into its page and remove the fields; returns widgets drawn."""
    drawn = 0
    for page_number, page in enumerate(writer.pages, 1):
        annots = page.get("/Annots")
        if annots is None:
            continue
        keep = ArrayObject()
        stamps: list[tuple[StreamObject, tuple[float, ...]]] = []
        for ref in annots.get_object():
            annotation = ref.get_object()
            if not isinstance(annotation, DictionaryObject) or annotation.get("/Subtype") != "/Widget":
                keep.append(ref)
                continue
            if int(annotation.get("/F", 0) or 0) & (HIDDEN | NO_VIEW):
                continue
            stream = _normal_appearance(annotation)
            matrix = _stamp_matrix(stream, annotation.get("/Rect")) if stream is not None else None
            if matrix is not None:
                stamps.append((stream, matrix))
        if keep:
            page[NameObject("/Annots")] = keep
        else:
            del page["/Annots"]
        if not stamps:
            continue
        resources = _page_resources(page)
        if "/XObject" not in resources:
            resources[NameObject("/XObject")] = DictionaryObject()
        xobjects = resources["/XObject"].get_object()
        commands = []
        for i, (stream, matrix) in enumerate(stamps):
            stream[NameObject("/Type")] = NameObject("/XObject")
            stream[NameObject("/Subtype")] = NameObject("/Form")
            name = f"/DTField{page_number}_{i}"
            reference = stream.indirect_reference or writer._add_object(stream)
            xobjects[NameObject(name)] = reference
            numbers = " ".join(f"{v:.4f}".rstrip("0").rstrip(".") for v in matrix)
            commands.append(f"q {numbers} cm {name} Do Q")
        contents = page.get_contents()
        original = contents.get_data() if contents is not None else b""
        content = DecodedStreamObject()
        content.set_data(b"q\n" + original + b"\nQ\n" + "\n".join(commands).encode("latin-1") + b"\n")
        page[NameObject("/Contents")] = writer._add_object(content)
        drawn += len(stamps)
    writer.root_object.pop("/AcroForm", None)
    for page in writer.pages:
        try:
            page.compress_content_streams()
        except Exception:  # an odd content stream stays uncompressed; it is still valid
            pass
    return drawn


# ---------------------------------------------------------------------------------------------------
# Spreadsheets (mail merge)


@dataclass
class Sheet:
    columns: list[str]
    rows: list[dict[str, str]]


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if hasattr(value, "isoformat"):
        text = value.isoformat()
        return text[:10] if text.endswith("T00:00:00") else text
    return str(value).strip()


def _sheet(header: list, body: list[list]) -> Sheet:
    columns = [_cell(c) for c in header]
    while columns and not columns[-1]:
        columns.pop()
    if not columns:
        raise DocToolsError("The spreadsheet's first row should hold column names (the field names)")
    named = [c or f"Column {i + 1}" for i, c in enumerate(columns)]
    duplicates = {c for c in named if named.count(c) > 1}
    if duplicates:
        raise DocToolsError(f"Column names must be unique; repeated: {', '.join(sorted(duplicates))}")
    rows = []
    for raw in body:
        cells = [_cell(v) for v in raw]
        if not any(cells):
            continue
        rows.append({c: (cells[i] if i < len(cells) else "") for i, c in enumerate(named)})
    return Sheet(named, rows)


def read_sheet(path: Path) -> Sheet:
    """Rows of a .csv (UTF-8, with or without BOM) or the first sheet of an .xlsx file."""
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise DocToolsError("openpyxl is needed to read Excel files: pip install -e .[excel]") from None
        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except Exception as error:
            raise DocToolsError(f"{path.name} is not a readable Excel file: {error}") from None
        try:
            rows = [list(r) for r in workbook.worksheets[0].iter_rows(values_only=True)]
        finally:
            workbook.close()
    elif suffix in (".csv", ".txt"):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raise DocToolsError(f"{path.name} is not UTF-8 text; save it as 'CSV UTF-8' and try again") from None
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(text), dialect))
    else:
        raise DocToolsError(f"{path.name} is not a .csv or .xlsx file")
    if not rows:
        raise DocToolsError(f"{path.name} is empty")
    return _sheet(rows[0], rows[1:])


@dataclass
class Match:
    matched: dict[str, str]  # column -> field name
    unmatched: list[str]  # columns that match no field
    uncovered: list[str]  # fillable fields with no column


def match_columns(form: Form, columns: list[str]) -> Match:
    """Columns match field names exactly, then case-insensitively, then field labels case-insensitively."""
    fillable = [f for f in form.fields if f.kind in FILLABLE and not f.read_only]
    names = {f.name: f for f in fillable}
    by_lower: dict[str, list[Field]] = {}
    by_label: dict[str, list[Field]] = {}
    for f in fillable:
        by_lower.setdefault(f.name.lower(), []).append(f)
        if f.label:
            by_label.setdefault(f.label.strip().lower(), []).append(f)
    matched: dict[str, str] = {}
    unmatched = []
    for column in columns:
        key = column.strip().lower()
        target = names.get(column.strip())
        if target is None and len(by_lower.get(key, [])) == 1:
            target = by_lower[key][0]
        if target is None and len(by_label.get(key, [])) == 1:
            target = by_label[key][0]
        if target is None or target.name in matched.values():
            unmatched.append(column)
        else:
            matched[column] = target.name
    covered = set(matched.values())
    return Match(matched, unmatched, [f.name for f in fillable if f.name not in covered])


def row_values(row: dict[str, str], match: Match) -> dict[str, str]:
    """A row's values by field name. Empty cells leave the field as it is in the PDF."""
    return {name: row[column] for column, name in match.matched.items() if row.get(column, "").strip()}


def check_rows(form: Form, sheet: Sheet, match: Match, limit: int = 20) -> list[str]:
    problems = []
    for number, row in enumerate(sheet.rows, 2):
        for column, name in match.matched.items():
            value = row.get(column, "")
            if not value.strip():
                continue
            try:
                normalize(form.get(name), value)
            except DocToolsError as error:
                problems.append(f"Row {number}, column '{column}': {error}")
                if len(problems) >= limit:
                    return problems
    return problems


_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def file_names(sheet: Sheet, name_column: str | None, stem: str) -> list[str]:
    """One sanitized, unique .pdf name per row: from name_column, or numbered."""
    if name_column is not None and name_column not in sheet.columns:
        raise DocToolsError(f"No column named '{name_column}'; columns: {', '.join(sheet.columns)}")
    width = max(3, len(str(len(sheet.rows))))
    names, used = [], set()
    for index, row in enumerate(sheet.rows, 1):
        base = ""
        if name_column:
            base = _UNSAFE.sub("_", row.get(name_column, "")).strip().strip(".")
            base = re.sub(r"\s+", " ", base)[:100].rstrip()
        if not base:
            base = f"{stem}-{index:0{width}d}"
        name, n = f"{base}.pdf", 2
        while name.lower() in used:
            name, n = f"{base} ({n}).pdf", n + 1
        used.add(name.lower())
        names.append(name)
    return names


def batch_parts(
    data: bytes,
    password: str | None,
    sheet: Sheet,
    match: Match,
    names: list[str],
    flatten: bool = False,
    progress: Callable[[int, int], None] | None = None,
) -> Iterator[tuple[str, bytes]]:
    """(file name, filled PDF bytes) for every row."""
    total = len(sheet.rows)
    for index, (row, name) in enumerate(zip(sheet.rows, names), 1):
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt(password or "")
        try:
            writer, _ = _fill_writer(reader, row_values(row, match), flatten)
        except DocToolsError as error:
            raise DocToolsError(f"Row {index + 1}: {error}") from None
        buffer = io.BytesIO()
        writer.write(buffer)
        if progress:
            progress(index, total)
        yield name, buffer.getvalue()
