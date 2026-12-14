"""Find and remove watermarks that were added to a PDF on top of (or under) the page content.

Only watermarks the file marks as separate from the page can be removed reliably:

- watermark annotations (/Subtype /Watermark);
- marked-content blocks tagged ``/Artifact <</Subtype /Watermark>> BDC ... EMC`` (what Acrobat and
  ``doctools pdf watermark`` write), in the page or in Form XObjects it draws;
- content in optional content groups (layers) whose name contains "watermark";
- optionally (``text=...``), untagged text objects (BT ... ET) that show exactly the given text.

A watermark drawn into a scanned image is part of the picture and can't be taken out here.
Content streams are parsed with pypdf; only the removed operators are dropped, and streams with
nothing to remove are left untouched.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    ContentStream,
    DecodedStreamObject,
    DictionaryObject,
    IndirectObject,
    NameObject,
)

from doctools.errors import DocToolsError

# kind -> (singular, plural), in the order they are reported.
KINDS: dict[str, tuple[str, str]] = {
    "annotations": ("watermark annotation", "watermark annotations"),
    "tagged": ("tagged block", "tagged blocks"),
    "layers": ("watermark layer block", "watermark layer blocks"),
    "text": ("text match", "text matches"),
}

# Operators that only change the graphics or text state: a q ... Q holding nothing else around a
# matched text object is removed with it.
_STATE_OPS = {
    b"cm", b"w", b"J", b"j", b"M", b"d", b"ri", b"i", b"gs", b"CS", b"cs", b"SC", b"SCN", b"sc", b"scn",
    b"G", b"g", b"RG", b"rg", b"K", b"k", b"Tc", b"Tw", b"Tz", b"TL", b"Tf", b"Tr", b"Ts",
}
_SHOW_OPS = {b"Tj", b"TJ", b"'", b'"'}
# Resource category of the name each operator uses, for dropping resources nothing uses any more.
_NAME_OPS = {b"Do": "/XObject", b"gs": "/ExtGState", b"Tf": "/Font", b"sh": "/Shading"}
_MAX_SAMPLES = 3
_MAX_DEPTH = 12


@dataclass
class Hits:
    count: int = 0
    pages: set[int] = field(default_factory=set)
    samples: list[str] = field(default_factory=list)

    def add(self, page: int, sample: str | None) -> None:
        self.count += 1
        self.pages.add(page)
        if sample and sample not in self.samples and len(self.samples) < _MAX_SAMPLES:
            self.samples.append(sample)


@dataclass
class Result:
    pages: int = 0
    kinds: dict[str, Hits] = field(default_factory=lambda: {kind: Hits() for kind in KINDS})
    layers: list[str] = field(default_factory=list)  # names of watermark layers seen
    dropped_layers: list[str] = field(default_factory=list)  # layers removed from /OCProperties

    @property
    def total(self) -> int:
        return sum(hits.count for hits in self.kinds.values())

    def as_dict(self) -> dict:
        found = {
            kind: {"count": hits.count, "pages": sorted(hits.pages), "samples": hits.samples}
            for kind, hits in self.kinds.items()
        }
        found["layers"]["names"] = self.layers
        return {"pages": self.pages, "total": self.total, **found}

    def details(self) -> str:
        """'6 tagged blocks on pages 1-6; 1 watermark annotation on page 2'."""
        parts = []
        for kind, hits in self.kinds.items():
            if hits.count:
                one, many = KINDS[kind]
                where = f"page {ranges(hits.pages)}" if len(hits.pages) == 1 else f"pages {ranges(hits.pages)}"
                parts.append(f"{hits.count} {one if hits.count == 1 else many} on {where}")
        return "; ".join(parts)


def ranges(numbers: Iterable[int]) -> str:
    """[1, 2, 3, 5] -> '1-3, 5'."""
    parts: list[str] = []
    for n in sorted(set(numbers)):
        if parts and parts[-1][1] == n - 1:
            parts[-1][1] = n
        else:
            parts.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in parts)


def normalize(text: str) -> str:
    return "".join(text.split()).casefold()


# ---------- Text decoding (for samples and the --text match) ----------

def _utf16(hex_text: str) -> str:
    if len(hex_text) % 2:
        hex_text += "0"
    return bytes.fromhex(hex_text).decode("utf-16-be", errors="replace")


def _parse_cmap(data: bytes) -> tuple[int, dict[int, str]]:
    """(code length in bytes, code -> text) from a /ToUnicode CMap (bfchar and bfrange only)."""
    text = data.decode("latin-1")
    space = re.search(r"begincodespacerange\s*<([0-9a-fA-F]+)>", text)
    code_len = max(1, len(space[1]) // 2) if space else 1
    mapping: dict[int, str] = {}
    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for src, dst in re.findall(r"<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]*)>", block):
            mapping[int(src, 16)] = _utf16(dst)
    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        for lo, hi, dst in re.findall(r"<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>\s*(<[0-9a-fA-F]*>|\[[^\]]*\])", block):
            lo_n, hi_n = int(lo, 16), int(hi, 16)
            if not 0 <= hi_n - lo_n <= 0xFFFF:
                continue
            if dst.startswith("["):
                for k, item in enumerate(re.findall(r"<([0-9a-fA-F]*)>", dst)):
                    mapping[lo_n + k] = _utf16(item)
            else:
                base, width = int(dst[1:-1] or "0", 16), max(4, len(dst) - 2)
                for k in range(hi_n - lo_n + 1):
                    mapping[lo_n + k] = _utf16(f"{base + k:0{width}x}")
    return code_len, mapping


class _Decoder:
    """Bytes shown with a font -> text, good enough to compare a watermark's words."""

    def __init__(self, font) -> None:
        self.cmap: tuple[int, dict[int, str]] | None = None
        self.codec = "cp1252"
        font = font.get_object() if font is not None else None
        if not isinstance(font, DictionaryObject):
            return
        to_unicode = font.get("/ToUnicode")
        if to_unicode is not None:
            try:
                self.cmap = _parse_cmap(to_unicode.get_object().get_data())
            except Exception:  # a broken CMap only costs the match
                self.cmap = None
        encoding = font.get("/Encoding")
        encoding = encoding.get_object() if encoding is not None else None
        if isinstance(encoding, DictionaryObject):
            encoding = encoding.get("/BaseEncoding")
        if encoding == "/MacRomanEncoding":
            self.codec = "mac_roman"

    def decode(self, data: bytes) -> str:
        if self.cmap is not None:
            code_len, mapping = self.cmap
            return "".join(
                mapping.get(int.from_bytes(data[i:i + code_len], "big"), "")
                for i in range(0, len(data) - code_len + 1, code_len)
            )
        return data.decode(self.codec, errors="replace")


def _raw(value) -> bytes:
    original = getattr(value, "original_bytes", None)
    if original is not None:
        return bytes(original)
    if isinstance(value, bytes):
        return value
    return str(value).encode("latin-1", errors="replace")


# ---------- Content stream editing ----------

@dataclass
class _Edit:
    operations: list
    changed: bool = False
    replacements: dict[str, IndirectObject] = field(default_factory=dict)  # XObject name -> edited copy
    unused: dict[str, set[str]] = field(default_factory=dict)  # category -> names no longer used


def _resolve(obj):
    return obj.get_object() if obj is not None else None


def _sub(resources, category: str):
    if not isinstance(resources, DictionaryObject):
        return None
    value = _resolve(resources.get(category))
    return value if isinstance(value, DictionaryObject) else None


def _lookup(resources, category: str, name):
    sub = _sub(resources, category)
    if sub is None or not isinstance(name, NameObject) or name not in sub:
        return None
    return sub.raw_get(name)


def _matching(operations: list, start: int, opens: set[bytes], close: bytes) -> int | None:
    """Index of the operator closing the block opened at `start` (nesting respected), or None."""
    depth = 0
    for index in range(start, len(operations)):
        op = operations[index][1]
        if op in opens:
            depth += 1
        elif op == close:
            depth -= 1
            if depth == 0:
                return index
    return None


def _names_used(operations: Iterable) -> dict[str, set[str]]:
    used: dict[str, set[str]] = {}
    for operands, op in operations:
        category = _NAME_OPS.get(op)
        if category and operands and isinstance(operands[0], NameObject):
            used.setdefault(category, set()).add(str(operands[0]))
        elif op in (b"BDC", b"DP") and len(operands) > 1 and isinstance(operands[1], NameObject):
            used.setdefault("/Properties", set()).add(str(operands[1]))
    return used


class _Remover:
    def __init__(self, writer: PdfWriter, text: str | None) -> None:
        self.writer = writer
        self.target = normalize(text) if text else None
        self.result = Result()
        self.page = 0
        self.forms: dict[int, IndirectObject | None] = {}
        self.decoders: dict[int, _Decoder] = {}

    # --- what counts as a watermark ---

    def _layer(self, obj) -> bool:
        """True for an OCG named like a watermark, or a membership dict made only of such OCGs."""
        obj = _resolve(obj)
        if not isinstance(obj, DictionaryObject):
            return False
        if obj.get("/Type") == "/OCMD":
            groups = _resolve(obj.get("/OCGs"))
            groups = list(groups) if isinstance(groups, ArrayObject) else [groups] if groups is not None else []
            return bool(groups) and all(self._layer(group) for group in groups)
        name = str(obj.get("/Name", ""))
        if obj.get("/Type") == "/OCG" and "watermark" in name.casefold():
            if name not in self.result.layers:
                self.result.layers.append(name)
            return True
        return False

    def _classify(self, operands: list, resources) -> str | None:
        if len(operands) < 2:
            return None
        tag, props = operands[0], operands[1]
        if isinstance(props, NameObject):
            props = _lookup(resources, "/Properties", props)
        props = _resolve(props)
        if not isinstance(props, DictionaryObject):
            return None
        if tag == "/Artifact" and props.get("/Subtype") == "/Watermark":
            return "tagged"
        if tag == "/OC" and self._layer(props):
            return "layers"
        return None

    def _decoder(self, resources, font_name) -> _Decoder:
        ref = _lookup(resources, "/Font", font_name)
        key = ref.idnum if isinstance(ref, IndirectObject) else id(ref)
        if key not in self.decoders:
            self.decoders[key] = _Decoder(ref)
        return self.decoders[key]

    def _shown(self, operations: Iterable, resources, font=None) -> list[str]:
        """Each piece of text the operations show, decoded with the current font."""
        pieces = []
        for operands, op in operations:
            if op == b"Tf" and operands:
                font = operands[0]
            elif op in _SHOW_OPS and operands:
                decoder = self._decoder(resources, font)
                value = operands[-1]
                items = value if op == b"TJ" else [value]
                text = "".join(decoder.decode(_raw(item)) for item in items if not isinstance(item, (int, float)))
                if text.strip():
                    pieces.append(text)
        return pieces

    def _matches(self, pieces: list[str]) -> bool:
        joined = normalize("".join(pieces))
        target = self.target or ""
        return bool(joined and target) and len(joined) % len(target) == 0 and joined == target * (len(joined) // len(target))

    @staticmethod
    def _sample(pieces: list[str]) -> str | None:
        if not pieces:
            return None
        unique = list(dict.fromkeys(" ".join(p.split()) for p in pieces))
        text = unique[0] if len(unique) == 1 else " ".join(unique)
        return text if len(text) <= 60 else text[:57] + "..."

    # --- editing ---

    def _edit(self, operations: list, resources, depth: int) -> _Edit:
        keep = [True] * len(operations)
        removed_any = False
        font = None
        index = 0
        while index < len(operations):
            operands, op = operations[index]
            if op == b"Tf" and operands:
                font = operands[0]
            if op == b"BDC":
                kind = self._classify(operands, resources)
                end = _matching(operations, index, {b"BDC", b"BMC"}, b"EMC") if kind else None
                if kind and end is not None:
                    block = operations[index + 1:end]
                    sample = self._sample(self._shown(block, resources, font))
                    if sample is None and any(o == b"Do" for _, o in block):
                        sample = "image or drawing"
                    self.result.kinds[kind].add(self.page, sample)
                    keep[index:end + 1] = [False] * (end + 1 - index)
                    removed_any = True
                    index = end + 1
                    continue
            elif op == b"Do" and operands:
                target = _resolve(_lookup(resources, "/XObject", operands[0]))
                if isinstance(target, DictionaryObject) and target.get("/OC") is not None and self._layer(target["/OC"]):
                    self.result.kinds["layers"].add(self.page, None)
                    keep[index] = False
                    removed_any = True
            elif op == b"BT" and self.target:
                end = _matching(operations, index, {b"BT"}, b"ET")
                if end is not None:
                    pieces = self._shown(operations[index:end + 1], resources, font)
                    if self._matches(pieces):
                        self.result.kinds["text"].add(self.page, self._sample(pieces))
                        start, stop = self._wrapper(operations, keep, index, end)
                        keep[start:stop + 1] = [False] * (stop + 1 - start)
                        removed_any = True
                    index = end + 1
                    continue
            index += 1

        edit = _Edit([item for item, kept in zip(operations, keep) if kept], changed=removed_any)
        inherits = False
        for operands, op in edit.operations:
            if op != b"Do" or not operands or str(operands[0]) in edit.replacements:
                continue
            ref = _lookup(resources, "/XObject", operands[0])
            form = _resolve(ref)
            if not isinstance(form, DictionaryObject) or form.get("/Subtype") != "/Form":
                continue
            if form.get("/Resources") is None:
                inherits = True
            copy = self._form(ref, resources, depth + 1)
            if copy is not None:
                edit.replacements[str(operands[0])] = copy
                edit.changed = True
        if removed_any and not inherits:
            gone = _names_used(op for op, kept in zip(operations, keep) if not kept)
            still = _names_used(edit.operations)
            edit.unused = {cat: names - still.get(cat, set()) for cat, names in gone.items() if names - still.get(cat, set())}
        return edit

    @staticmethod
    def _wrapper(operations: list, keep: list[bool], start: int, end: int) -> tuple[int, int]:
        """Widen BT..ET to a directly surrounding q..Q that only sets graphics state."""
        before = start - 1
        while before >= 0 and keep[before] and operations[before][1] in _STATE_OPS:
            before -= 1
        if before < 0 or not keep[before] or operations[before][1] != b"q":
            return start, end
        after = end + 1
        while after < len(operations) and keep[after] and operations[after][1] in _STATE_OPS:
            after += 1
        if after < len(operations) and keep[after] and operations[after][1] == b"Q":
            return before, after
        return start, end

    def _form(self, ref, inherited, depth: int) -> IndirectObject | None:
        """An edited copy of a Form XObject (shared by every processed page), or None if unchanged."""
        key = ref.idnum if isinstance(ref, IndirectObject) else id(ref)
        if key in self.forms:
            return self.forms[key]
        self.forms[key] = None  # also stops cycles
        if depth > _MAX_DEPTH:
            return None
        form = _resolve(ref)
        resources = _resolve(form.get("/Resources")) or inherited
        try:
            stream = ContentStream(form, self.writer)
        except Exception:
            return None
        edit = self._edit(stream.operations, resources, depth)
        if not edit.changed:
            return None
        stream.operations = edit.operations
        copy = DecodedStreamObject()
        for name, value in form.items():
            if name not in ("/Length", "/Filter", "/DecodeParms"):
                copy[NameObject(name)] = value
        if form.get("/Resources") is not None:
            copy[NameObject("/Resources")] = _updated_resources(resources, edit)
        copy.set_data(stream.get_data())
        new = self.writer._add_object(copy.flate_encode())
        self.forms[key] = new
        return new

    def process_page(self, page, number: int) -> None:
        self.page = number
        self._annotations(page)
        resources = _inherited(page, "/Resources")
        contents = page.get_contents()
        if contents is None:
            return
        edit = self._edit(contents.operations, resources, 0)
        if not edit.changed:
            return
        contents.operations = edit.operations
        stream = DecodedStreamObject()
        stream.set_data(contents.get_data())
        page[NameObject("/Contents")] = self.writer._add_object(stream.flate_encode())
        if resources is not None and (edit.replacements or edit.unused):
            page[NameObject("/Resources")] = _updated_resources(resources, edit)

    def _annotations(self, page) -> None:
        annots = _resolve(page.get("/Annots"))
        if not isinstance(annots, ArrayObject):
            return
        kept = ArrayObject()
        for ref in annots:
            annot = _resolve(ref)
            if isinstance(annot, DictionaryObject) and annot.get("/Subtype") == "/Watermark":
                contents = annot.get("/Contents")
                self.result.kinds["annotations"].add(self.page, str(contents)[:60] if contents else None)
            elif isinstance(annot, DictionaryObject) and annot.get("/OC") is not None and self._layer(annot["/OC"]):
                self.result.kinds["layers"].add(self.page, None)
            else:
                kept.append(ref)
        if len(kept) == len(annots):
            return
        if kept:
            page[NameObject("/Annots")] = kept
        else:
            del page["/Annots"]


def _inherited(page, key: str):
    node, hops = page, 0
    while node is not None and hops < 64:
        if key in node:
            return _resolve(node[key])
        node = _resolve(node.get("/Parent"))
        hops += 1
    return None


def _updated_resources(resources, edit: _Edit) -> DictionaryObject:
    """A copy of `resources` with edited XObjects swapped in and unused names dropped; the original
    (possibly shared with other pages) is left alone."""
    own = DictionaryObject(dict(resources.items()))
    categories = set(edit.unused) | ({"/XObject"} if edit.replacements else set())
    for category in categories:
        sub = _sub(resources, category)
        if sub is None:
            continue
        copy = DictionaryObject(dict(sub.items()))
        for name in edit.unused.get(category, ()):
            if name in copy and name not in edit.replacements:
                del copy[name]
        if category == "/XObject":
            for name, ref in edit.replacements.items():
                copy[NameObject(name)] = ref
        if copy:
            own[NameObject(category)] = copy
        else:
            del own[category]
    return own


def _strip_refs(obj, ids: set[int], depth: int = 0) -> None:
    """Remove references to the objects `ids` from arrays inside `obj` (an /OCProperties tree)."""
    if depth > 8:
        return
    obj = _resolve(obj)
    if isinstance(obj, ArrayObject):
        for i in range(len(obj) - 1, -1, -1):
            item = obj[i]
            if isinstance(item, IndirectObject) and item.idnum in ids:
                del obj[i]
            else:
                _strip_refs(item, ids, depth + 1)
    elif isinstance(obj, DictionaryObject) and obj.get("/Type") != "/OCG":
        for key in list(obj.keys()):
            value = obj.raw_get(key)
            if isinstance(value, IndirectObject) and value.idnum in ids:
                del obj[key]
            else:
                _strip_refs(value, ids, depth + 1)


def _drop_layers(writer: PdfWriter, remover: _Remover) -> None:
    root = writer._root_object
    props = _resolve(root.get("/OCProperties"))
    if not isinstance(props, DictionaryObject):
        return
    groups = _resolve(props.get("/OCGs"))
    if not isinstance(groups, ArrayObject):
        return
    ids, names = set(), []
    for ref in groups:
        group = _resolve(ref)
        if isinstance(ref, IndirectObject) and isinstance(group, DictionaryObject) and group.get("/Type") == "/OCG" \
                and "watermark" in str(group.get("/Name", "")).casefold():
            ids.add(ref.idnum)
            names.append(str(group.get("/Name")))
    if not ids:
        return
    for key in ("/OCGs", "/D", "/Configs"):
        if key in props:
            _strip_refs(props.raw_get(key), ids)
    remover.result.dropped_layers = names
    if not len(_resolve(props.get("/OCGs")) or []):
        del root["/OCProperties"]


def unwatermark(
    reader: PdfReader,
    output: Path | None,
    *,
    pages: Iterable[int] | None = None,
    text: str | None = None,
) -> Result:
    """Remove the watermarks found on the selected pages and write `output`. With output=None only
    report what would be removed (nothing is written). Raises DocToolsError when writing and nothing
    removable was found."""
    if text is not None and not normalize(text):
        raise DocToolsError("Watermark text is empty")
    writer = PdfWriter(clone_from=reader)
    remover = _Remover(writer, text)
    selected = set(pages) if pages is not None else set(range(1, len(writer.pages) + 1))
    remover.result.pages = len(writer.pages)
    for number, page in enumerate(writer.pages, start=1):
        if number in selected:
            remover.process_page(page, number)
    result = remover.result
    if output is None:
        return result
    if not result.total:
        hint = (
            f"Nothing on the page{'s' if len(selected) != 1 else ''} shows exactly '{text}' as separate text."
            if text else "If the watermark is text, try again with its exact words, e.g. --text \"DRAFT\"."
        )
        raise DocToolsError(
            "No removable watermark found. It may be part of the page itself, for example drawn into a "
            f"scanned image, and can't be taken out without changing the page. {hint}"
        )
    # A layer still used on pages that weren't processed has to stay defined.
    if pages is None or selected >= set(range(1, len(writer.pages) + 1)):
        _drop_layers(writer, remover)
    writer.compress_identical_objects(remove_duplicates=False, remove_unreferenced=True)
    with output.open("wb") as handle:
        writer.write(handle)
    return result
