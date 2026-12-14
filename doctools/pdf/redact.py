"""Find sensitive text in a PDF and redact areas for real.

Redaction here means the content under a box is *deleted from the file*, not hidden behind a
rectangle:

- text: every glyph whose box overlaps a redaction box is cut out of the content stream (Tj/TJ
  strings are split and the gap is kept with a TJ offset, so the rest of the line doesn't move).
  Glyph positions come from the text and graphics state and the font widths. This includes text in
  Form XObjects (an edited copy is made for each placement) and invisible text (render mode 3, OCR
  layers);
- images: the pixels under a box are painted with the fill colour in a copy of the image (image
  XObjects, inline images, their soft masks);
- vector drawings that lie entirely under a box are dropped; partly covered ones stay (the box
  covers that part) and are counted in the report;
- annotations overlapping a box are removed, and form fields whose widgets overlap lose their values;
- the redacted words are also replaced in every other string of the document (bookmarks,
  metadata, tags) and, by default, metadata, XMP, attachments and scripts are stripped;
- the file is written from scratch (no earlier revisions) and then *verified*: the output's text is
  extracted again, its decompressed streams and raw bytes are searched for the redacted words, the
  pixels under every box are checked. If any check fails the output is deleted and an error raised.

Boxes are fractions of the visible page (crop box after /Rotate) with the origin at the top left,
the same frame `find_sensitive` reports matches in.
"""

from __future__ import annotations

import io
import json
import math
import re
import sys
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    ByteStringObject,
    ContentStream,
    DecodedStreamObject,
    DictionaryObject,
    EncodedStreamObject,
    FloatObject,
    IndirectObject,
    NameObject,
    NumberObject,
    StreamObject,
    TextStringObject,
)

from doctools.errors import DocToolsError
from doctools.pdf import draw

Rect = tuple[float, float, float, float]  # x0, y0, x1, y1 in default user space
Matrix = draw.Matrix

PLUMBER_HINT = "This needs pdfplumber: pip install -e .[convert]"
MAX_BOXES = 5000
LABEL_FONT = "Helvetica-Bold"
LABEL_PREFIX = "RdLabel"
_MAX_DEPTH = 12

# ====================================================================== finding

KINDS: dict[str, str] = {
    "email": "email address",
    "phone": "phone number",
    "card": "payment card number",
    "iban": "IBAN",
    "ssn": "US social security number",
    "date": "date",
    "url": "web address",
    "term": "search term",
    "regex": "pattern match",
}
PATTERN_KINDS = ("email", "phone", "card", "iban", "ssn", "date", "url")
DEFAULT_KINDS = ("email", "phone", "card", "iban", "ssn")
# When matches overlap, the earlier kind wins.
_PRIORITY = ("term", "regex", "card", "iban", "ssn", "email", "url", "date", "phone")

_MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
          r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?")
_PATTERNS: dict[str, re.Pattern] = {
    "email": re.compile(r"(?<![\w.%+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])"),
    "url": re.compile(r"(?<![\w@/])(?:https?://|www\.)[^\s<>\"']+", re.I),
    "card": re.compile(r"(?<![\d-])\d(?:[ \n-]?\d){12,18}(?![\d-])"),
    "iban": re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}(?![A-Za-z0-9])"),
    "ssn": re.compile(r"(?<![\d-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\d-])"),
    "date": re.compile(
        r"(?<![\w/.-])(?:\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d{2})|\d{4}-\d{1,2}-\d{1,2})(?![\w/-]|\.\d)"
        rf"|(?<!\w)(?:\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH},?\s+\d{{4}}|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})(?!\w)",
        re.I,
    ),
    "phone": re.compile(
        r"(?<![\w+@/.-])(?:\+\d{1,3}[ \t.-]?)?(?:\(\d{1,5}\)[ \t.-]?)?\d{1,5}(?:[ \t.-]\d{1,5}){1,5}(?![\w@/-]|\.\d)"
        r"|(?<![\w+])\+\d{7,15}(?!\w)"
    ),
}


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def iban_ok(text: str) -> bool:
    compact = text.replace(" ", "").upper()
    if not 15 <= len(compact) <= 34 or not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]+", compact):
        return False
    moved = compact[4:] + compact[:4]
    number = "".join(str(int(ch, 36)) for ch in moved)
    return int(number) % 97 == 1


def _date_ok(text: str) -> bool:
    numbers = [int(n) for n in re.findall(r"\d+", text)]
    if re.search(r"[A-Za-z]", text):
        return any(1 <= n <= 31 for n in numbers[:-1] or numbers)
    if len(numbers) != 3:
        return False
    if numbers[0] > 999:  # yyyy-mm-dd
        return 1 <= numbers[1] <= 12 and 1 <= numbers[2] <= 31
    a, b = numbers[0], numbers[1]
    return (1 <= a <= 31 and 1 <= b <= 12) or (1 <= a <= 12 and 1 <= b <= 31)


def _phone_ok(text: str) -> bool:
    digits = re.sub(r"\D", "", text)
    if not 7 <= len(digits) <= 15:
        return False
    groups = [g for g in re.split(r"[ \t.()+-]+", text) if g]
    if text.startswith("+") or "(" in text:
        return True
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", text):  # 1.234.567: an amount
        return False
    if all(len(g) == 4 and g[:2] in ("19", "20") for g in groups):  # a list of years
        return False
    if _PATTERNS["date"].fullmatch(text) and _date_ok(text):
        return False
    return len(groups) >= 3 or groups[0].startswith("0")


def _card_ok(text: str) -> bool:
    digits = re.sub(r"\D", "", text)
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    seps = set(re.sub(r"\d", "", text.replace("\n", " ")))
    return len(seps) <= 1 and luhn_ok(digits)


def _candidates(text: str, kinds: Iterable[str], regexes: list[re.Pattern], terms: list[str]):
    """(start, end, kind) for every validated match in `text`."""
    found: list[tuple[int, int, str]] = []
    for kind in kinds:
        pattern = _PATTERNS[kind]
        for m in pattern.finditer(text):
            start, end, value = m.start(), m.end(), m.group()
            if kind == "url":
                stripped = value.rstrip(".,;:!?)]}'\"")
                end -= len(value) - len(stripped)
                value = stripped
                if len(value) < 8:
                    continue
            elif kind == "card" and not _card_ok(value):
                continue
            elif kind == "iban":
                # The pattern may run on into the next word: shorten until the checksum holds.
                parts = value.split(" ")
                while parts and not iban_ok(" ".join(parts)):
                    parts.pop()
                if not parts:
                    continue
                value = " ".join(parts)
                end = start + len(value)
            elif kind == "date" and not _date_ok(value):
                continue
            elif kind == "phone" and not _phone_ok(value):
                continue
            found.append((start, end, kind))
    for term in terms:
        words = term.split()
        if not words:
            continue
        pattern = re.compile(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in words) + r"(?!\w)", re.I)
        found.extend((m.start(), m.end(), "term") for m in pattern.finditer(text))
    for pattern in regexes:
        found.extend((m.start(), m.end(), "regex") for m in pattern.finditer(text) if m.end() > m.start())
    # Resolve overlaps: higher priority first, then earlier and longer.
    found.sort(key=lambda f: (_PRIORITY.index(f[2]), f[0], -(f[1] - f[0])))
    taken: list[tuple[int, int, str]] = []
    for item in found:
        if all(item[1] <= t[0] or item[0] >= t[1] for t in taken):
            taken.append(item)
    taken.sort()
    return taken


def compile_regexes(regexes: Iterable[str] | None) -> list[re.Pattern]:
    compiled = []
    for text in regexes or []:
        if not text:
            continue
        if len(text) > 500:
            raise DocToolsError("A search pattern is too long (500 characters at most)")
        try:
            compiled.append(re.compile(text))
        except re.error as error:
            raise DocToolsError(f"Invalid pattern '{text}': {error}") from None
    return compiled


def parse_kinds(spec: str | None) -> list[str]:
    """'email,phone' -> ['email', 'phone']; 'custom' means only --terms / --regex."""
    if spec is None:
        return list(DEFAULT_KINDS)
    kinds = []
    for part in spec.replace(" ", "").lower().split(","):
        if not part or part == "custom":
            continue
        if part == "all":
            kinds.extend(PATTERN_KINDS)
        elif part in PATTERN_KINDS:
            kinds.append(part)
        else:
            raise DocToolsError(f"Unknown pattern '{part}'; use {', '.join(PATTERN_KINDS)} or custom")
    return list(dict.fromkeys(kinds))


# ---------------------------------------------------------------- page frames

def _visual(box, rotation: int) -> tuple[float, float, Matrix]:
    x0, y0, x1, y1 = (float(v) for v in (box.left, box.bottom, box.right, box.top))
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    if rotation == 90:
        return y1 - y0, x1 - x0, (0.0, 1.0, -1.0, 0.0, x1, y0)
    if rotation == 180:
        return x1 - x0, y1 - y0, (-1.0, 0.0, 0.0, -1.0, x1, y1)
    if rotation == 270:
        return y1 - y0, x1 - x0, (0.0, -1.0, 1.0, 0.0, x0, y1)
    return x1 - x0, y1 - y0, (1.0, 0.0, 0.0, 1.0, x0, y0)


class Frame:
    """Conversions between user space, the visible page (fractions, top-left origin) and
    pdfplumber's coordinates (the rotated media box, top-left origin, offset by its bbox)."""

    def __init__(self, page, plumber_bbox=None) -> None:
        rotation = draw.rotation_of(page)
        self.width, self.height, self.matrix = _visual(page.cropbox, rotation)
        self.inverse = draw.invert(self.matrix)
        self.media_h, self.media = _visual(page.mediabox, rotation)[1:]
        self.pbox = tuple(float(v) for v in plumber_bbox) if plumber_bbox is not None else None

    def plumber_to_user(self, x0: float, top: float, x1: float, bottom: float) -> Rect:
        px, ptop = self.pbox[0], self.pbox[1]
        h = self.pbox[3] - self.pbox[1]
        return draw.map_rect(self.media, x0 - px, h - (bottom - ptop), x1 - px, h - (top - ptop))

    def user_to_fraction(self, rect: Rect) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = draw.map_rect(self.inverse, *rect)
        return x0 / self.width, (self.height - y1) / self.height, (x1 - x0) / self.width, (y1 - y0) / self.height

    def fraction_to_user(self, x: float, y: float, w: float, h: float) -> Rect:
        return draw.map_rect(self.matrix, x * self.width, self.height - (y + h) * self.height,
                             (x + w) * self.width, self.height - y * self.height)

    def fraction_to_visual(self, x: float, y: float, w: float, h: float) -> tuple[float, float, float, float]:
        """(left, bottom, width, height) in visual points."""
        return x * self.width, self.height - (y + h) * self.height, w * self.width, h * self.height


def open_plumber(path: Path, password: str | None):
    try:
        import pdfplumber
    except ImportError:
        raise DocToolsError(PLUMBER_HINT) from None
    try:
        return pdfplumber.open(str(path), password=password or "")
    except Exception as error:  # noqa: BLE001 - pdfminer raises many types
        raise DocToolsError(f"{path.name} could not be read for text: {error}") from None


def _textmap(ppage):
    from pdfplumber.utils.text import TextMap, chars_to_textmap

    chars = ppage.chars
    return chars_to_textmap(chars) if chars else TextMap([], "ttb", "ltr")


def _char_rect(frame: Frame, char) -> Rect:
    return frame.plumber_to_user(float(char["x0"]), float(char["top"]), float(char["x1"]), float(char["bottom"]))


def _line_groups(chars: list) -> list[list]:
    """Split a match's chars into runs on the same line (a match spanning lines gives several boxes)."""
    groups: list[list] = []
    for char in chars:
        if groups:
            last = groups[-1][-1]
            if char.get("upright", True):
                overlap = min(last["bottom"], char["bottom"]) - max(last["top"], char["top"])
                size = min(last["bottom"] - last["top"], char["bottom"] - char["top"])
            else:
                overlap = min(last["x1"], char["x1"]) - max(last["x0"], char["x0"])
                size = min(last["x1"] - last["x0"], char["x1"] - char["x0"])
            if size <= 0 or overlap >= 0.5 * size:
                groups[-1].append(char)
                continue
        groups.append([char])
    return groups


def _boxes_for(frame: Frame, chars: list) -> list[dict]:
    boxes = []
    for group in _line_groups([c for c in chars if str(c.get("text", "")).strip()]):
        x0 = min(float(c["x0"]) for c in group)
        x1 = max(float(c["x1"]) for c in group)
        top = min(float(c["top"]) for c in group)
        bottom = max(float(c["bottom"]) for c in group)
        # A little room across the line (anti-aliasing), almost none along it (the neighbours).
        if group[0].get("upright", True):
            pad_x, pad_y = 0.2, 0.08 * (bottom - top)
        else:
            pad_x, pad_y = 0.08 * (x1 - x0), 0.2
        rect = frame.plumber_to_user(x0 - pad_x, top - pad_y, x1 + pad_x, bottom + pad_y)
        x, y, w, h = frame.user_to_fraction(rect)
        x0f, y0f = max(0.0, x), max(0.0, y)
        x1f, y1f = min(1.0, x + w), min(1.0, y + h)
        if x1f > x0f and y1f > y0f:
            boxes.append({"x": round(x0f, 6), "y": round(y0f, 6), "w": round(x1f - x0f, 6), "h": round(y1f - y0f, 6)})
    return boxes


@dataclass
class Match:
    page: int
    kind: str
    text: str
    boxes: list[dict]

    def as_dict(self) -> dict:
        return {"page": self.page, "kind": self.kind, "text": self.text, "boxes": self.boxes}


@dataclass
class FindResult:
    pages: int
    searched: list[int]
    matches: list[Match] = field(default_factory=list)
    no_text_pages: list[int] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for m in self.matches:
            counts[m.kind] = counts.get(m.kind, 0) + 1
        return counts

    def as_dict(self) -> dict:
        return {
            "pages": self.pages,
            "searched": self.searched,
            "matches": [m.as_dict() for m in self.matches],
            "counts": self.counts(),
            "no_text_pages": self.no_text_pages,
        }

    def all_boxes(self) -> list[dict]:
        return [{"page": m.page, **box} for m in self.matches for box in m.boxes]


def find_sensitive(
    reader: PdfReader,
    path: Path,
    password: str | None = None,
    *,
    kinds: Iterable[str] = DEFAULT_KINDS,
    regexes: Iterable[str] | None = None,
    terms: Iterable[str] | None = None,
    pages: Iterable[int] | None = None,
) -> FindResult:
    """Search the text layer for sensitive data. Boxes are fractions of the visible page."""
    kinds = list(kinds)
    compiled = compile_regexes(regexes)
    terms = [t.strip() for t in terms or [] if t and t.strip()]
    if any(len(t) > 200 for t in terms):
        raise DocToolsError("A search term is too long (200 characters at most)")
    if not kinds and not compiled and not terms:
        raise DocToolsError("Nothing to look for: choose patterns, --terms or --regex")
    total = len(reader.pages)
    selected = sorted(set(pages)) if pages is not None else list(range(1, total + 1))
    result = FindResult(pages=total, searched=selected)
    with open_plumber(path, password) as pdf:
        for number in selected:
            ppage = pdf.pages[number - 1]
            chars = ppage.chars
            if not any(str(c.get("text", "")).strip() for c in chars):
                result.no_text_pages.append(number)
                continue
            frame = Frame(reader.pages[number - 1], ppage.bbox)
            textmap = _textmap(ppage)
            text = textmap.as_string
            for start, end, kind in _candidates(text, kinds, compiled, terms):
                matched = [c for _, c in textmap.tuples[start:end] if c is not None]
                boxes = _boxes_for(frame, matched)
                if boxes:
                    value = " ".join(text[start:end].split())
                    result.matches.append(Match(number, kind, value, boxes))
    return result


# ====================================================================== redaction: geometry


def _area(r: Rect) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _overlap(a: Rect, b: Rect) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _touches(a: Rect, b: Rect) -> bool:
    """Closed-interval intersection (works for zero-width lines too)."""
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _contains(outer: Rect, inner: Rect, tol: float = 0.5) -> bool:
    return (inner[0] >= outer[0] - tol and inner[1] >= outer[1] - tol
            and inner[2] <= outer[2] + tol and inner[3] <= outer[3] + tol)


def _inside(r: Rect, x: float, y: float) -> bool:
    return r[0] <= x <= r[2] and r[1] <= y <= r[3]


def _resolve(obj):
    return obj.get_object() if hasattr(obj, "get_object") else obj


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


def _inherited(page, key: str):
    node, hops = page, 0
    while node is not None and hops < 64:
        if key in node:
            return _resolve(node[key])
        node = _resolve(node.get("/Parent"))
        hops += 1
    return None


def _raw(value) -> bytes:
    original = getattr(value, "original_bytes", None)
    if original is not None:
        return bytes(original)
    if isinstance(value, bytes):
        return bytes(value)
    return str(value).encode("latin-1", errors="replace")


def _matrix(value) -> Matrix:
    try:
        items = [float(v) for v in _resolve(value)]
        if len(items) == 6:
            return tuple(items)  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        pass
    return draw.IDENTITY


# ---------------------------------------------------------------- fonts

class _FontInfo:
    """Code length, glyph widths (text space units per 1 pt of font size) and text of a font."""

    def __init__(self, font) -> None:
        self.code_len = 1
        self.widths: dict[str, float] = {}
        self.default = 500.0
        self.cmap: dict = {}
        self.encoding: dict | None = None
        self.descent = -0.2
        self.height = 1.0
        self.type0 = False
        self.label = False
        font = _resolve(font)
        if not isinstance(font, DictionaryObject):
            return
        self.type0 = font.get("/Subtype") == "/Type0"
        if self.type0:
            self.code_len = 2
        try:
            from pypdf.generic._font import Font

            info = Font.from_font_resource(font)
        except Exception:  # noqa: BLE001 - broken fonts only cost precision
            return
        self.widths = dict(info.character_widths)
        self.default = float(self.widths.get("default", 500) or 500)
        self.cmap = info.character_map or {}
        self.encoding = info.encoding if isinstance(info.encoding, dict) else None
        descent = float(info.font_descriptor.descent or 0)
        ascent = float(info.font_descriptor.ascent or 0)
        if -1000 < descent < 0:
            self.descent = descent / 1000
        if ascent / 1000 > self.descent + 1:
            self.height = ascent / 1000 - self.descent

    def width(self, code: int) -> float:
        value = self.widths.get(chr(code))
        try:
            return float(value if value is not None else self.default) / 1000
        except (TypeError, ValueError):
            return self.default / 1000

    def text(self, code: int) -> str:
        key = chr(code)
        if key in self.cmap:
            return str(self.cmap[key])
        if self.encoding is not None and code in self.encoding:
            value = self.encoding[code]
            return value if isinstance(value, str) and len(value) <= 2 else ""
        if not self.type0:
            return bytes([code & 0xFF]).decode("cp1252", errors="replace")
        return ""


# ---------------------------------------------------------------- images

_LOSSY = {"/DCTDecode", "/DCT", "/JPXDecode", "/JBIG2Decode", "/CCITTFaxDecode", "/CCF"}
_INLINE_KEYS = {
    "/BPC": "/BitsPerComponent", "/CS": "/ColorSpace", "/D": "/Decode", "/DP": "/DecodeParms",
    "/F": "/Filter", "/H": "/Height", "/W": "/Width", "/IM": "/ImageMask", "/I": "/Interpolate",
    "/L": "/Length",
}
_INLINE_VALUES = {
    "/G": "/DeviceGray", "/RGB": "/DeviceRGB", "/CMYK": "/DeviceCMYK", "/I": "/Indexed",
    "/AHx": "/ASCIIHexDecode", "/A85": "/ASCII85Decode", "/LZW": "/LZWDecode", "/Fl": "/FlateDecode",
    "/RL": "/RunLengthDecode", "/CCF": "/CCITTFaxDecode", "/DCT": "/DCTDecode",
}


def _filters(stream) -> list[str]:
    value = _resolve(stream.get("/Filter"))
    if value is None:
        return []
    if isinstance(value, ArrayObject):
        return [str(_resolve(v)) for v in value]
    return [str(value)]


def _colorspace(cs, resources, depth: int = 0):
    """(components, kind, extra) for a colour space; kind in gray/rgb/cmyk/lab/indexed/separation."""
    cs = _resolve(cs)
    if depth > 4 or cs is None:
        return None
    if isinstance(cs, NameObject):
        name = str(cs)
        if name in ("/DeviceGray", "/CalGray", "/G"):
            return 1, "gray", None
        if name in ("/DeviceRGB", "/CalRGB", "/RGB"):
            return 3, "rgb", None
        if name in ("/DeviceCMYK", "/CMYK"):
            return 4, "cmyk", None
        named = _lookup(resources, "/ColorSpace", cs)
        return _colorspace(named, resources, depth + 1) if named is not None else None
    if isinstance(cs, ArrayObject) and cs:
        family = str(_resolve(cs[0]))
        if family == "/CalGray":
            return 1, "gray", None
        if family == "/CalRGB":
            return 3, "rgb", None
        if family == "/ICCBased" and len(cs) > 1:
            n = int(_resolve(cs[1]).get("/N", 3))
            return {1: (1, "gray", None), 3: (3, "rgb", None), 4: (4, "cmyk", None)}.get(n)
        if family == "/Lab":
            params = _resolve(cs[1]) if len(cs) > 1 else DictionaryObject()
            rng = [float(v) for v in (params.get("/Range") or [-100, 100, -100, 100])]
            return 3, "lab", rng
        if family in ("/Indexed", "/I") and len(cs) >= 4:
            base = _colorspace(cs[1], resources, depth + 1)
            lookup = _resolve(cs[3])
            data = lookup.get_data() if isinstance(lookup, StreamObject) else _raw(lookup)
            return 1, "indexed", (base, int(_resolve(cs[2])), data)
        if family == "/Separation":
            return 1, "separation", None
        if family == "/DeviceN" and len(cs) > 1:
            return len(_resolve(cs[1])), "separation", None
        if len(cs) == 1:
            return _colorspace(cs[0], resources, depth + 1)
    return None


def _fill_samples(image, resources, black: bool, purpose: str = "image") -> list[int] | None:
    """Raw sample values (one per component) that show the fill colour in this image.

    purpose 'smask' -> fully opaque; 'mask' -> a stencil mask's 'paint' value."""
    imagemask = bool(_resolve(image.get("/ImageMask", False)))
    bpc = 1 if imagemask else int(_resolve(image.get("/BitsPerComponent", 8)) or 8)
    maxv = (1 << bpc) - 1
    if imagemask:
        values, defaults = [1.0 if purpose == "image" else 0.0], [0.0, 1.0]
    elif purpose == "smask":
        values, defaults = [1.0], [0.0, 1.0]
    else:
        info = _colorspace(image.get("/ColorSpace"), resources)
        if info is None:
            return None
        n, kind, extra = info
        if kind == "gray":
            values = [0.0 if black else 1.0]
        elif kind == "rgb":
            values = [0.0 if black else 1.0] * 3
        elif kind == "cmyk":
            values = [0.0, 0.0, 0.0, 1.0 if black else 0.0]
        elif kind == "lab":
            values = [0.0 if black else 100.0, 0.0, 0.0]
        elif kind == "separation":
            values = [1.0 if black else 0.0] * n
        elif kind == "indexed":
            base, hival, data = extra
            if base is None:
                return None
            bn, bkind, _ = base
            best, best_score = 0, None
            for index in range(min(hival, 255) + 1):
                entry = data[index * bn:(index + 1) * bn]
                if len(entry) < bn:
                    break
                comps = [v / 255 for v in entry]
                if bkind == "gray":
                    light = comps[0]
                elif bkind == "cmyk":
                    light = (1 - comps[3]) * (1 - sum(comps[:3]) / 3)
                else:
                    light = sum(comps) / len(comps)
                score = light if black else -light
                if best_score is None or score < best_score:
                    best, best_score = index, score
            values = [float(best)]
            defaults = [0.0, float(maxv)]
        else:
            return None
        if kind != "indexed":
            defaults = []
            for i in range(n):
                if kind == "lab":
                    defaults += [0.0, 100.0] if i == 0 else extra[(i - 1) * 2:(i - 1) * 2 + 2]
                else:
                    defaults += [0.0, 1.0]
    decode = image.get("/Decode")
    try:
        decode = [float(v) for v in _resolve(decode)] if decode is not None else defaults
    except Exception:  # noqa: BLE001
        decode = defaults
    if len(decode) < 2 * len(values):
        decode = defaults
    samples = []
    for i, value in enumerate(values):
        dmin, dmax = decode[2 * i], decode[2 * i + 1]
        if dmax == dmin:
            samples.append(0)
            continue
        s = round((value - dmin) / (dmax - dmin) * maxv)
        samples.append(max(0, min(maxv, int(s))))
    return samples


class _Samples:
    """An image's decoded samples as an (H, W, n) array, and how to pack them back."""

    def __init__(self, image, ncomp: int) -> None:
        import numpy as np

        self.w = int(_resolve(image["/Width"]))
        self.h = int(_resolve(image["/Height"]))
        imagemask = bool(_resolve(image.get("/ImageMask", False)))
        self.bpc = 1 if imagemask else int(_resolve(image.get("/BitsPerComponent", 8)) or 8)
        if self.bpc not in (1, 2, 4, 8, 16) or self.w <= 0 or self.h <= 0:
            raise ValueError("unsupported image")
        self.n = ncomp
        self.row = (self.w * self.n * self.bpc + 7) // 8
        data = image.get_data()
        if len(data) < self.row * self.h:
            raise ValueError("short image data")
        rows = np.frombuffer(data[:self.row * self.h], dtype=np.uint8).reshape(self.h, self.row)
        count = self.w * self.n
        if self.bpc == 8:
            values = rows[:, :count].astype(np.uint16)
        elif self.bpc == 16:
            values = rows[:, :count * 2].copy().view(">u2").astype(np.uint16)
        else:
            bits = np.unpackbits(rows, axis=1)[:, :count * self.bpc].reshape(self.h, count, self.bpc)
            weights = (1 << np.arange(self.bpc - 1, -1, -1)).astype(np.uint16)
            values = (bits.astype(np.uint16) * weights).sum(axis=2).astype(np.uint16)
        self.values = values.reshape(self.h, self.w, self.n)

    def pack(self) -> bytes:
        import numpy as np

        flat = self.values.reshape(self.h, self.w * self.n)
        if self.bpc == 8:
            return flat.astype(np.uint8).tobytes()
        if self.bpc == 16:
            return flat.astype(">u2").tobytes()
        shifts = np.arange(self.bpc - 1, -1, -1, dtype=np.uint16)
        bits = ((flat[:, :, None] >> shifts) & 1).astype(np.uint8).reshape(self.h, -1)
        pad = self.row * 8 - bits.shape[1]
        if pad:
            bits = np.concatenate([bits, np.zeros((self.h, pad), dtype=np.uint8)], axis=1)
        return np.packbits(bits, axis=1).tobytes()


def _cells(ctm: Matrix, w: int, h: int, rects: list[Rect], inner: bool = False) -> list[tuple[int, int, int, int]]:
    """Pixel rectangles (c0, r0, c1, r1) of a w x h image drawn with `ctm` under the boxes. `inner`
    keeps only pixels lying entirely inside a box (for checking); otherwise every touched pixel."""
    try:
        inverse = draw.invert(ctm)
    except DocToolsError:
        return []
    axis_aligned = abs(ctm[1]) < 1e-9 and abs(ctm[2]) < 1e-9 or abs(ctm[0]) < 1e-9 and abs(ctm[3]) < 1e-9
    cells = []
    for rect in rects:
        u0, v0, u1, v1 = draw.map_rect(inverse, *rect)
        u0, v0, u1, v1 = max(0.0, u0), max(0.0, v0), min(1.0, u1), min(1.0, v1)
        if u1 <= u0 or v1 <= v0:
            continue
        if inner:
            if not axis_aligned:
                continue
            c0, c1 = math.ceil(u0 * w - 1e-6), math.floor(u1 * w + 1e-6)
            r0, r1 = math.ceil((1 - v1) * h - 1e-6), math.floor((1 - v0) * h + 1e-6)
        else:
            c0, c1 = math.floor(u0 * w), math.ceil(u1 * w)
            r0, r1 = math.floor((1 - v1) * h), math.ceil((1 - v0) * h)
        c0, r0, c1, r1 = max(0, c0), max(0, r0), min(w, c1), min(h, r1)
        if c1 > c0 and r1 > r0:
            cells.append((c0, r0, c1, r1))
    return cells


def _copy_dict(source, skip: Iterable[str]) -> dict:
    skip = set(skip)
    return {NameObject(k): v for k, v in source.items() if k not in skip}


def _flate_image(entries: dict, data: bytes) -> EncodedStreamObject:
    stream = EncodedStreamObject()
    stream._data = zlib.compress(data)
    for key, value in entries.items():
        stream[NameObject(key)] = value
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    stream.pop("/DecodeParms", None)
    return stream


def _decode_pil(image):
    """The image's pixels via pypdf (masks left out), for filters we can't read sample by sample."""
    from pypdf.generic._image_xobject import _xobj_to_image

    copy = _raw_stream(image._data, {k: v for k, v in image.items() if k not in ("/SMask", "/Mask")})
    return _xobj_to_image(copy)[2]


def _raw_stream(data: bytes, entries: dict) -> StreamObject:
    """A stream holding `data` as stored (encoded with its /Filter, if any)."""
    stream = EncodedStreamObject() if entries.get("/Filter") is not None else DecodedStreamObject()
    stream._data = data
    for key, value in entries.items():
        stream[NameObject(key)] = value
    return stream


_SKIP_IMAGE_KEYS = ("/Length", "/Filter", "/DecodeParms", "/SMask", "/Mask", "/Alternates", "/OPI", "/Metadata")


# ====================================================================== the content walker

@dataclass
class _State:
    ctm: Matrix = draw.IDENTITY
    tc: float = 0.0
    tw: float = 0.0
    th: float = 1.0
    tl: float = 0.0
    font: object = None
    font_name: str = ""
    size: float = 0.0
    rise: float = 0.0


@dataclass
class _Stats:
    glyphs: int = 0
    chars: int = 0
    image_regions: int = 0
    images_blanked: int = 0
    paths_removed: int = 0
    paths_partial: int = 0
    annotations: int = 0
    fields: int = 0
    box_text: dict[tuple[int, int], list[str]] = field(default_factory=dict)


_PATH_OPS = {b"m", b"l", b"c", b"v", b"y", b"h", b"re"}
_PAINT_OPS = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"}
_SHOW_OPS = {b"Tj", b"TJ", b"'", b'"'}
_MC_DROP = ("/ActualText", "/Alt", "/E")


class _Walker:
    """Walks content streams with the graphics and text state; in redact mode it rewrites them, in
    verify mode it only collects problems."""

    def __init__(self, writer: PdfWriter | None, black: bool, verify: bool = False) -> None:
        self.writer = writer
        self.black = black
        self.verify = verify
        self.stats = _Stats()
        self.problems: list[str] = []
        self.fonts: dict[int, _FontInfo] = {}
        self.counter = 0
        self.page_no = 0
        self.boxes: list[tuple[int, Rect]] = []

    # --- helpers ---

    def _font(self, font) -> _FontInfo:
        resolved = _resolve(font)
        key = font.idnum if isinstance(font, IndirectObject) else id(resolved)
        if key not in self.fonts:
            self.fonts[key] = _FontInfo(font)
        return self.fonts[key]

    def _name(self, resources, adds: dict) -> str:
        existing = _sub(resources, "/XObject") or {}
        while True:
            self.counter += 1
            name = f"/RdX{self.counter}"
            if name not in existing and name not in adds:
                return name

    def _problem(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    def _hit(self, rect: Rect) -> int | None:
        area = _area(rect)
        cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        for index, box in self.boxes:
            if self.verify or area <= 1e-9:
                if _inside(box, cx, cy):
                    return index
            elif _overlap(rect, box) > 0.1 * area:
                return index
        return None

    # --- pages ---

    def page(self, page, number: int, boxes: list[tuple[int, Rect]]) -> None:
        self.page_no = number
        self.boxes = boxes
        resources = _inherited(page, "/Resources")
        resources = resources if isinstance(resources, DictionaryObject) else DictionaryObject()
        try:
            contents = page.get_contents()
        except Exception as error:  # noqa: BLE001
            raise DocToolsError(f"Page {number} has content that can't be read: {error}") from None
        if contents is None:
            return
        ops, adds, drop = self._run(contents.operations, resources, draw.IDENTITY, 0, set())
        if self.verify or ops is None:
            return
        contents.operations = ops
        stream = DecodedStreamObject()
        stream.set_data(contents.get_data())
        page[NameObject("/Contents")] = self.writer._add_object(stream.flate_encode())
        if adds or drop:
            page[NameObject("/Resources")] = _with_xobjects(resources, adds, drop)

    # --- the interpreter ---

    def _run(self, operations: list, resources, ctm: Matrix, depth: int, visiting: set):
        out: list = []
        changed = False
        adds: dict[str, IndirectObject] = {}
        stack: list[_State] = []
        st = _State(ctm=ctm)
        tm = tlm = draw.IDENTITY
        path_start: int | None = None
        points: list[tuple[float, float]] = []
        clip = False
        marked: list[int | None] = []
        touched: set[int] = set()
        replaced: set[str] = set()

        for operands, op in operations:
            if op == b"q":
                stack.append(replace(st))
            elif op == b"Q":
                if stack:
                    st = stack.pop()
            elif op == b"cm" and len(operands) == 6:
                st.ctm = draw.multiply(tuple(float(v) for v in operands), st.ctm)
            elif op == b"gs" and operands:
                gs = _resolve(_lookup(resources, "/ExtGState", operands[0]))
                if isinstance(gs, DictionaryObject) and isinstance(_resolve(gs.get("/Font")), ArrayObject):
                    font = _resolve(gs["/Font"])
                    if len(font) == 2:
                        st.font, st.font_name, st.size = font[0], "", float(_resolve(font[1]))
            elif op == b"BT":
                tm = tlm = draw.IDENTITY
            elif op == b"Tc" and operands:
                st.tc = float(operands[0])
            elif op == b"Tw" and operands:
                st.tw = float(operands[0])
            elif op == b"Tz" and operands:
                st.th = float(operands[0]) / 100
            elif op == b"TL" and operands:
                st.tl = float(operands[0])
            elif op == b"Ts" and operands:
                st.rise = float(operands[0])
            elif op == b"Tf" and len(operands) >= 2:
                st.font = _lookup(resources, "/Font", operands[0])
                st.font_name = str(operands[0])
                st.size = float(operands[1])
            elif op in (b"Td", b"TD") and len(operands) == 2:
                tx, ty = float(operands[0]), float(operands[1])
                if op == b"TD":
                    st.tl = -ty
                tlm = draw.multiply(draw.translate(tx, ty), tlm)
                tm = tlm
            elif op == b"Tm" and len(operands) == 6:
                tlm = tm = tuple(float(v) for v in operands)
            elif op == b"T*":
                tlm = draw.multiply(draw.translate(0, -st.tl), tlm)
                tm = tlm
            elif op in _SHOW_OPS and operands:
                prefix: list = []
                if op in (b"'", b'"'):
                    if op == b'"' and len(operands) >= 3:
                        st.tw, st.tc = float(operands[0]), float(operands[1])
                        prefix = [([operands[0]], b"Tw"), ([operands[1]], b"Tc")]
                    tlm = draw.multiply(draw.translate(0, -st.tl), tlm)
                    tm = tlm
                    prefix.append(([], b"T*"))
                value = operands[-1]
                items = list(value) if op == b"TJ" and isinstance(value, ArrayObject) else [value]
                new_items, tm, removed = self._show(items, st, tm)
                if removed:
                    changed = True
                    touched.update(i for i in marked if i is not None)
                    out.extend(prefix)
                    out.append(([ArrayObject(new_items)], b"TJ"))
                    continue
            elif op == b"BDC":
                marked.append(len(out))
            elif op == b"BMC":
                marked.append(None)
            elif op == b"EMC":
                if marked:
                    marked.pop()
            elif op == b"Do" and operands:
                result = self._do(operands[0], resources, st.ctm, depth, visiting, adds)
                if result is not None:
                    replaced.add(str(operands[0]))
                    if result:
                        out.append(([NameObject(result)], b"Do"))
                    changed = True
                    continue
            elif op == b"INLINE IMAGE":
                result = self._inline(operands, resources, st.ctm, adds)
                if result is not None:
                    out.append(([NameObject(result)], b"Do"))
                    changed = True
                    continue
            elif op in _PATH_OPS:
                if path_start is None:
                    path_start, points, clip = len(out), [], False
                nums = [float(v) for v in operands if isinstance(v, (int, float))]
                if op == b"re" and len(nums) == 4:
                    x, y, w, h = nums
                    corners = [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]
                else:
                    corners = list(zip(nums[0::2], nums[1::2]))
                points.extend(draw.apply(st.ctm, px, py) for px, py in corners)
            elif op in (b"W", b"W*"):
                clip = True
            elif op in _PAINT_OPS:
                if path_start is not None and op != b"n" and not clip and points and not self.verify:
                    xs, ys = [p[0] for p in points], [p[1] for p in points]
                    bbox = (min(xs), min(ys), max(xs), max(ys))
                    if any(_contains(box, bbox) for _, box in self.boxes):
                        out[path_start:] = [item for item in out[path_start:] if item[1] not in _PATH_OPS]
                        self.stats.paths_removed += 1
                        changed = True
                        path_start, points, clip = None, [], False
                        continue
                    if any(_touches(box, bbox) for _, box in self.boxes):
                        self.stats.paths_partial += 1
                path_start, points, clip = None, [], False
            out.append((operands, op))

        if touched and not self.verify:
            for index in touched:
                operands, op = out[index]
                props = operands[1] if len(operands) > 1 else None
                if isinstance(props, DictionaryObject) and any(k in props for k in _MC_DROP):
                    clean = DictionaryObject({k: v for k, v in props.items() if k not in _MC_DROP})
                    out[index] = ([operands[0], clean], op)
        if not changed and not adds:
            return None, {}, set()
        # Names whose XObject was replaced and that nothing here draws any more are dropped, so the
        # unredacted original isn't kept in the file through the resources (unless a form drawn
        # here inherits these resources and may use the name).
        drop: set[str] = set()
        if replaced:
            used = {str(o[0]) for o, op in out if op == b"Do" and o}
            inherits = False
            for name in used:
                target = _resolve(_lookup(resources, "/XObject", NameObject(name)))
                if isinstance(target, StreamObject) and target.get("/Subtype") == "/Form" and target.get("/Resources") is None:
                    inherits = True
            if not inherits:
                drop = replaced - used
        return out, adds, drop

    def _show(self, items: list, st: _State, tm: Matrix):
        """Glyph by glyph: (new TJ items, text matrix after, whether anything was removed)."""
        font = self._font(st.font)
        size, th = st.size, st.th
        scale = size * th
        cl = font.code_len
        new: list = []
        removed = False
        label = self.verify and st.font_name.startswith("/" + LABEL_PREFIX) and _is_label_font(st.font)

        def push_number(n: float) -> None:
            if new and isinstance(new[-1], FloatObject):
                new[-1] = FloatObject(round(float(new[-1]) + n, 4))
            else:
                new.append(FloatObject(round(n, 4)))

        for item in items:
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                n = float(item)
                tm = draw.multiply(draw.translate(-n / 1000 * scale, 0), tm)
                push_number(n)
                continue
            data = _raw(item)
            buffer = bytearray()
            for i in range(0, len(data), cl):
                chunk = data[i:i + cl]
                if len(chunk) < cl:
                    buffer += chunk
                    continue
                code = int.from_bytes(chunk, "big")
                w0 = font.width(code)
                trm = draw.multiply((scale, 0.0, 0.0, size, 0.0, st.rise), draw.multiply(tm, st.ctm))
                rect = draw.map_rect(trm, 0.0, font.descent, w0, font.descent + font.height)
                tx = (w0 * size + st.tc + (st.tw if cl == 1 and code == 32 else 0.0)) * th
                hit = self._hit(rect) if not label else None
                if hit is not None:
                    text = font.text(code)
                    if self.verify:
                        if text.strip():
                            self._problem(f"text is still under a box on page {self.page_no}")
                        buffer += chunk
                    else:
                        removed = True
                        if buffer:
                            new.append(ByteStringObject(bytes(buffer)))
                            buffer = bytearray()
                        if abs(scale) > 1e-9:
                            push_number(-tx * 1000 / scale)
                        self.stats.glyphs += 1
                        if text.strip():
                            self.stats.chars += 1
                        self.stats.box_text.setdefault((self.page_no, hit), []).append(text)
                else:
                    buffer += chunk
                tm = draw.multiply(draw.translate(tx, 0), tm)
            if buffer:
                new.append(ByteStringObject(bytes(buffer)))
        return new, tm, removed

    def _hits(self, ctm: Matrix) -> list[Rect]:
        placed = draw.map_rect(ctm, 0, 0, 1, 1)
        return [box for _, box in self.boxes if _overlap(placed, box) > 0]

    def _do(self, name, resources, ctm: Matrix, depth: int, visiting: set, adds: dict) -> str | None:
        ref = _lookup(resources, "/XObject", name)
        xobj = _resolve(ref)
        if not isinstance(xobj, StreamObject):
            return None
        subtype = xobj.get("/Subtype")
        if subtype == "/Form":
            key = ref.idnum if isinstance(ref, IndirectObject) else id(xobj)
            if key in visiting or depth >= _MAX_DEPTH:
                return None
            fctm = draw.multiply(_matrix(xobj.get("/Matrix")), ctm)
            own = _resolve(xobj.get("/Resources"))
            fres = own if isinstance(own, DictionaryObject) else resources
            try:
                stream = ContentStream(xobj, self.writer)
            except Exception:  # noqa: BLE001
                # Unreadable: in redact mode drop the whole drawing rather than keep what's in it.
                self._problem(f"a drawing on page {self.page_no} could not be read")
                return None if self.verify else ""

            ops, fadds, fdrop = self._run(stream.operations, fres, fctm, depth + 1, visiting | {key})
            if self.verify or ops is None:
                return None
            stream.operations = ops
            copy = DecodedStreamObject()
            for k, v in xobj.items():
                if k not in ("/Length", "/Filter", "/DecodeParms"):
                    copy[NameObject(k)] = v
            if own is not None or fadds or fdrop:
                copy[NameObject("/Resources")] = _with_xobjects(fres, fadds, fdrop) if (fadds or fdrop) else fres
            copy.set_data(stream.get_data())
            new_name = self._name(resources, adds)
            adds[new_name] = self.writer._add_object(copy.flate_encode())
            return new_name
        if subtype == "/Image":
            rects = self._hits(ctm)
            if not rects:
                return None
            if self.verify:
                self._check_image(xobj, resources, ctm, rects)
                return None
            new_name = self._name(resources, adds)
            adds[new_name] = self.writer._add_object(self._redacted_image(xobj, resources, ctm, rects))
            return new_name
        return None

    def _inline(self, operands, resources, ctm: Matrix, adds: dict) -> str | None:
        rects = self._hits(ctm)
        if not rects:
            return None
        settings = operands["settings"]
        entries: dict = {"/Type": NameObject("/XObject"), "/Subtype": NameObject("/Image")}
        for key, value in settings.items():
            full = _INLINE_KEYS.get(str(key), str(key))
            if full == "/Length":
                continue
            value = _resolve(value)
            if isinstance(value, ArrayObject):
                value = ArrayObject(NameObject(_INLINE_VALUES.get(str(v), str(v))) if isinstance(v, NameObject) else v for v in value)
            elif isinstance(value, NameObject):
                value = NameObject(_INLINE_VALUES.get(str(value), str(value)))
            entries[full] = value
        image = _raw_stream(operands["data"], entries)
        cs = image.get("/ColorSpace")
        if isinstance(cs, NameObject) and cs not in ("/DeviceGray", "/DeviceRGB", "/DeviceCMYK", "/Indexed"):
            named = _lookup(resources, "/ColorSpace", cs)
            if named is not None:
                image[NameObject("/ColorSpace")] = named
        if self.verify:
            self._check_image(image, resources, ctm, rects)
            return None
        new_name = self._name(resources, adds)
        adds[new_name] = self.writer._add_object(self._redacted_image(image, resources, ctm, rects))
        return new_name

    def _paint_raw(self, image, resources, ctm: Matrix, rects: list[Rect], purpose: str):
        """A Flate copy of `image` with the covered samples set to the fill; None if it can't be
        done sample by sample (lossy or unusual encodings)."""
        if any(f in _LOSSY for f in _filters(image)):
            return None
        samples = _fill_samples(image, resources, self.black, purpose)
        if samples is None:
            return None
        try:
            data = _Samples(image, len(samples))
        except Exception:  # noqa: BLE001
            return None
        cells = _cells(ctm, data.w, data.h, rects)
        for c0, r0, c1, r1 in cells:
            data.values[r0:r1, c0:c1, :] = samples
        return _flate_image(_copy_dict(image, _SKIP_IMAGE_KEYS), data.pack()), len(cells), True

    def _paint_pixels(self, image, ctm: Matrix, rects: list[Rect], purpose: str):
        try:
            pil = _decode_pil(image)
        except Exception:  # noqa: BLE001
            return None
        from PIL import ImageDraw

        if purpose != "image" or pil.mode in ("1", "I", "I;16", "F"):
            pil = pil.convert("L")
        elif pil.mode not in ("L", "RGB", "CMYK"):
            pil = pil.convert("RGB")
        if purpose == "smask":
            fill = 255
        else:
            fill = {"L": 0 if self.black else 255, "RGB": (0, 0, 0) if self.black else (255, 255, 255),
                    "CMYK": (0, 0, 0, 255) if self.black else (0, 0, 0, 0)}[pil.mode]
        painter = ImageDraw.Draw(pil)
        cells = _cells(ctm, pil.width, pil.height, rects)
        for c0, r0, c1, r1 in cells:
            painter.rectangle((c0, r0, c1 - 1, r1 - 1), fill=fill)
        entries = _copy_dict(image, (*_SKIP_IMAGE_KEYS, "/Decode", "/ColorSpace", "/BitsPerComponent",
                                     "/ImageMask", "/Width", "/Height"))
        entries.update({
            "/Width": NumberObject(pil.width), "/Height": NumberObject(pil.height),
            "/BitsPerComponent": NumberObject(8),
            "/ColorSpace": NameObject({"L": "/DeviceGray", "RGB": "/DeviceRGB", "CMYK": "/DeviceCMYK"}[pil.mode]),
        })
        return _flate_image(entries, pil.tobytes()), len(cells), False

    def _redacted_image(self, image, resources, ctm: Matrix, rects: list[Rect], purpose: str = "image") -> StreamObject:
        result = self._paint_raw(image, resources, ctm, rects, purpose) or self._paint_pixels(image, ctm, rects, purpose)
        if result is None:
            # Unreadable image: blank the whole of it rather than leave it.
            self.stats.images_blanked += 1
            gray = 0 if self.black and purpose == "image" else 255
            return _flate_image({
                "/Type": NameObject("/XObject"), "/Subtype": NameObject("/Image"),
                "/Width": NumberObject(1), "/Height": NumberObject(1), "/BitsPerComponent": NumberObject(8),
                "/ColorSpace": NameObject("/DeviceGray"),
            }, bytes([gray]))
        stream, cells, raw_samples = result
        if purpose == "image":
            self.stats.image_regions += cells
        for key, kind in (("/SMask", "smask"), ("/Mask", "mask")):
            mask = _resolve(image.get(key))
            if isinstance(mask, StreamObject):
                stream[NameObject(key)] = self.writer._add_object(self._redacted_image(mask, resources, ctm, rects, kind))
            elif mask is not None and key == "/Mask" and raw_samples:
                stream[NameObject(key)] = mask  # colour-key masking still applies to raw samples
        return stream

    def _check_image(self, image, resources, ctm: Matrix, rects: list[Rect], purpose: str = "image") -> None:
        samples = _fill_samples(image, resources, self.black, purpose)
        try:
            w, h = int(_resolve(image["/Width"])), int(_resolve(image["/Height"]))
        except Exception:  # noqa: BLE001
            return
        cells = _cells(ctm, w, h, rects, inner=True)
        if not cells:
            return
        if samples is None or any(f in _LOSSY for f in _filters(image)):
            self._problem(f"an image under a box on page {self.page_no} was not redacted")
            return
        try:
            data = _Samples(image, len(samples))
        except Exception:  # noqa: BLE001
            self._problem(f"an image under a box on page {self.page_no} could not be checked")
            return
        for c0, r0, c1, r1 in cells:
            region = data.values[r0:r1, c0:c1, :]
            if region.size and not (region == samples).all():
                self._problem(f"image pixels under a box on page {self.page_no} are not the fill colour")
                return
        smask = _resolve(image.get("/SMask"))
        if isinstance(smask, StreamObject):
            self._check_image(smask, resources, ctm, rects, "smask")


def _is_label_font(font) -> bool:
    font = _resolve(font)
    return (isinstance(font, DictionaryObject) and font.get("/BaseFont") == f"/{LABEL_FONT}"
            and "/Widths" not in font and "/FontDescriptor" not in font)


def _with_xobjects(resources, adds: dict, drop: Iterable[str] = ()) -> DictionaryObject:
    own = DictionaryObject(dict(resources.items())) if isinstance(resources, DictionaryObject) else DictionaryObject()
    sub = _sub(resources, "/XObject")
    copy = DictionaryObject(dict(sub.items())) if sub is not None else DictionaryObject()
    for name in drop:
        copy.pop(name, None)
    for name, ref in adds.items():
        copy[NameObject(name)] = ref
    own[NameObject("/XObject")] = copy
    return own


# ====================================================================== annotations and fields

def _annot_rect(annot) -> Rect | None:
    try:
        x0, y0, x1, y1 = (float(v) for v in _resolve(annot["/Rect"]))
    except Exception:  # noqa: BLE001
        return None
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _annotations(page, boxes: list[Rect], stats: _Stats, writer_root, verify: bool, problems: list[str], number: int) -> None:
    annots = _resolve(page.get("/Annots"))
    if not isinstance(annots, ArrayObject):
        return
    hit = []
    for ref in annots:
        annot = _resolve(ref)
        rect = _annot_rect(annot) if isinstance(annot, DictionaryObject) else None
        if rect is not None and any((_overlap(rect, box) > 0 or (_area(rect) == 0 and _touches(rect, box))) for box in boxes):
            hit.append(annot)
    if not hit:
        return
    if verify:
        problems.append(f"an annotation still overlaps a box on page {number}")
        return
    gone = {id(a) for a in hit}
    for annot in hit:
        popup = _resolve(annot.get("/Popup"))
        if popup is not None:
            gone.add(id(popup))
        if annot.get("/Subtype") == "/Popup" and annot.get("/Parent") is not None:
            gone.add(id(_resolve(annot["/Parent"])))
    kept = ArrayObject()
    for ref in annots:
        annot = _resolve(ref)
        parent = _resolve(annot.get("/Parent")) if isinstance(annot, DictionaryObject) else None
        if id(annot) in gone or (annot.get("/Subtype") == "/Popup" and id(parent) in gone):
            if annot.get("/Subtype") == "/Widget":
                if _clear_field(annot, writer_root):
                    stats.fields += 1
            elif annot.get("/Subtype") != "/Popup":
                stats.annotations += 1
            continue
        kept.append(ref)
    if kept:
        page[NameObject("/Annots")] = kept
    else:
        del page["/Annots"]


def _clear_field(widget, root) -> bool:
    """Drop the value of the field a removed widget belongs to, and the widget itself."""
    cleared = False
    node, hops, field_node = widget, 0, None
    while isinstance(node, DictionaryObject) and hops < 32:
        for key in ("/V", "/DV", "/RV"):
            if key in node:
                del node[key]
                cleared = True
        if field_node is None and ("/T" in node or "/FT" in node):
            field_node = node
        node = _resolve(node.get("/Parent"))
        hops += 1
    field_node = field_node or widget
    # Other widgets of the field would still show the old value in their appearance.
    kids = _resolve(field_node.get("/Kids"))
    if isinstance(kids, ArrayObject):
        for i in range(len(kids) - 1, -1, -1):
            kid = _resolve(kids[i])
            if kid is widget:
                del kids[i]
            elif isinstance(kid, DictionaryObject) and "/AP" in kid and _field_type(kid) in ("/Tx", "/Ch"):
                del kid["/AP"]
    acro = _resolve(root.get("/AcroForm"))
    fields = _resolve(acro.get("/Fields")) if isinstance(acro, DictionaryObject) else None
    if isinstance(fields, ArrayObject):
        for i in range(len(fields) - 1, -1, -1):
            item = _resolve(fields[i])
            if item is widget or (item is field_node and not _resolve(field_node.get("/Kids"))):
                del fields[i]
    return cleared


def _field_type(node):
    hops = 0
    while isinstance(node, DictionaryObject) and hops < 32:
        if "/FT" in node:
            return node["/FT"]
        node = _resolve(node.get("/Parent"))
        hops += 1
    return None


# ====================================================================== text checks

def _norm(text: str) -> str:
    return "".join(text.split()).casefold()


def _phrase_regex(phrase: str) -> str:
    return r"\s*".join(re.escape(ch) for ch in _norm(phrase))


@dataclass
class _TextModel:
    """The document's text (pdfplumber), with and without what lies under the boxes."""
    remaining: str = ""  # normalized text of chars outside every box
    under: dict[tuple[int, int], list[str]] = field(default_factory=dict)  # (page, box) -> chars


def _text_model(path: Path, password: str | None, reader: PdfReader, boxes: dict[int, list[tuple[int, Rect]]]) -> _TextModel:
    model = _TextModel()
    parts: list[str] = []
    with open_plumber(path, password) as pdf:
        for number, ppage in enumerate(pdf.pages, start=1):
            page_boxes = boxes.get(number, [])
            frame = Frame(reader.pages[number - 1], ppage.bbox) if page_boxes else None
            last = None
            for text, char in _textmap(ppage).tuples:
                if char is None:
                    if last is not None:  # a space between words under the same box
                        model.under[(number, last)].append(" ")
                elif frame is not None:
                    r = _char_rect(frame, char)
                    cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
                    last = next((i for i, box in page_boxes if _inside(box, cx, cy)), None)
                    if last is not None:
                        model.under.setdefault((number, last), []).append(text)
                        parts.append(" ")
                        continue
                parts.append(text)
            parts.append("\n")
    model.remaining = _norm("".join(parts))
    return model


def _phrases(texts: Iterable[list[str]]) -> tuple[list[str], list[str]]:
    """The redacted strings worth searching for: each box's text and its longer words. Returns
    (all of them, the whole-box texts)."""
    found: list[str] = []
    wholes: list[str] = []
    for pieces in texts:
        text = " ".join("".join(pieces).split()).strip(".,;:!?()[]{}\"'")
        if len(_norm(text)) >= 4 and _norm(text) not in {_norm(w) for w in wholes}:
            wholes.append(text)
        for item in [text, *text.split(" ")]:
            item = item.strip(".,;:!?()[]{}\"'")
            if len(_norm(item)) >= 4 and _norm(item) not in {_norm(f) for f in found}:
                found.append(item)
    return found, wholes


def _searchable_raw(phrase: str) -> bool:
    """Long and distinctive enough to look for in raw bytes (content streams are full of numbers)."""
    norm = _norm(phrase)
    if re.search(r"[^\W\d_]", norm):
        return len(norm) >= 4
    return len(re.sub(r"\D", "", norm)) >= 10


def _scrub_strings(writer: PdfWriter, phrases: list[str]) -> int:
    """Replace the fully redacted phrases in every string of the document (bookmarks, metadata,
    tags, annotation text...) and in XMP metadata. Content streams are left to the walker."""
    if not phrases:
        return 0
    patterns = [re.compile(_phrase_regex(p), re.I) for p in phrases]
    count = 0

    def clean(text: str) -> str:
        nonlocal count
        for pattern in patterns:
            text, n = pattern.subn("[redacted]", text)
            count += n
        return text

    def visit(obj, depth: int = 0) -> None:
        if depth > 40:
            return
        if isinstance(obj, DictionaryObject):
            for key in list(obj.keys()):
                value = obj.raw_get(key)
                if isinstance(value, (TextStringObject, ByteStringObject)):
                    text = str(value) if isinstance(value, TextStringObject) else bytes(value).decode("latin-1")
                    new = clean(text)
                    if new != text:
                        obj[NameObject(key)] = TextStringObject(new)
                elif isinstance(value, (DictionaryObject, ArrayObject)):
                    visit(value, depth + 1)
        elif isinstance(obj, ArrayObject):
            for i, value in enumerate(obj):
                if isinstance(value, (TextStringObject, ByteStringObject)):
                    text = str(value) if isinstance(value, TextStringObject) else bytes(value).decode("latin-1")
                    new = clean(text)
                    if new != text:
                        obj[i] = TextStringObject(new)
                elif isinstance(value, (DictionaryObject, ArrayObject)):
                    visit(value, depth + 1)

    for obj in list(writer._objects):
        if obj is None:
            continue
        visit(obj)
        if isinstance(obj, StreamObject) and obj.get("/Type") == "/Metadata":
            try:
                text = obj.get_data().decode("utf-8")
            except Exception:  # noqa: BLE001
                continue
            new = clean(text)
            if new != text:
                obj.set_data(new.encode("utf-8")) if isinstance(obj, DecodedStreamObject) else _replace_data(obj, new.encode("utf-8"))
    return count


def _replace_data(stream, data: bytes) -> None:
    stream._data = zlib.compress(data)
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    stream.pop("/DecodeParms", None)


# ====================================================================== the redact command


@dataclass
class RedactResult:
    areas: int = 0
    pages: list[int] = field(default_factory=list)
    chars: int = 0
    image_regions: int = 0
    images_blanked: int = 0
    paths_removed: int = 0
    paths_partial: int = 0
    annotations: int = 0
    fields: int = 0
    rasterized: list[int] = field(default_factory=list)
    scrubbed: list[str] = field(default_factory=list)
    strings_replaced: int = 0
    left_elsewhere: int = 0
    verified: bool = False

    def summary(self) -> str:
        """'redacted 5 areas on 3 pages; removed 214 characters and 1 image region; verified'."""
        p = len(self.pages)
        parts = [f"redacted {_plural(self.areas, 'area')} on {_plural(p, 'page')}"]
        removed = [_plural(self.chars, "character")]
        if self.image_regions:
            removed.append(_plural(self.image_regions, "image region"))
        if self.paths_removed:
            removed.append(_plural(self.paths_removed, "drawing"))
        if self.annotations:
            removed.append(_plural(self.annotations, "annotation"))
        if self.fields:
            removed.append(f"{_plural(self.fields, 'form field')} value{'s' if self.fields != 1 else ''}")
        parts.append("removed " + (" and ".join(removed) if len(removed) <= 2 else ", ".join(removed[:-1]) + " and " + removed[-1]))
        if self.images_blanked:
            parts.append(f"{_plural(self.images_blanked, 'unreadable image')} blanked entirely")
        if self.paths_partial:
            parts.append(f"{_plural(self.paths_partial, 'drawing')} partly under a box covered, not removed")
        if self.rasterized:
            parts.append(f"page{'s' if len(self.rasterized) != 1 else ''} {_ranges(self.rasterized)} turned into images; their text is no longer selectable")
        if self.scrubbed:
            parts.append("removed hidden data (" + ", ".join(self.scrubbed) + ")")
        if self.left_elsewhere:
            parts.append(f"{_plural(self.left_elsewhere, 'redacted phrase')} also appear{'s' if self.left_elsewhere == 1 else ''} outside the boxes")
        parts.append("verified" if self.verified else "not verified")
        return "; ".join(parts)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _ranges(numbers: Iterable[int]) -> str:
    parts: list[list[int]] = []
    for n in sorted(set(numbers)):
        if parts and parts[-1][1] == n - 1:
            parts[-1][1] = n
        else:
            parts.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in parts)


def load_boxes(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DocToolsError(f"{path} not found") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DocToolsError(f"{path.name} is not valid JSON: {error}") from None
    if isinstance(data, dict) and isinstance(data.get("boxes"), list):
        data = data["boxes"]
    if not isinstance(data, list):
        raise DocToolsError(f"{path.name} must hold a list of boxes like [{{\"page\": 1, \"x\": 0.1, \"y\": 0.2, \"w\": 0.3, \"h\": 0.05}}]")
    return data


def clean_boxes(raw: list, pages: int) -> dict[int, list[tuple[int, tuple[float, float, float, float]]]]:
    """Validated boxes grouped by page: {page: [(index, (x, y, w, h)), ...]} clamped to the page."""
    if len(raw) > MAX_BOXES:
        raise DocToolsError(f"Too many boxes ({len(raw)}); {MAX_BOXES} at most")
    grouped: dict[int, list] = {}
    for index, box in enumerate(raw):
        if not isinstance(box, dict):
            raise DocToolsError(f"Box {index + 1} must be an object with page, x, y, w and h")
        try:
            page = int(box["page"])
            x, y, w, h = (float(box[k]) for k in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError):
            raise DocToolsError(f"Box {index + 1} needs numbers for page, x, y, w and h") from None
        if not all(math.isfinite(v) for v in (x, y, w, h)):
            raise DocToolsError(f"Box {index + 1} has an invalid number")
        if not 1 <= page <= pages:
            raise DocToolsError(f"Box {index + 1} is on page {page}, but the PDF has {pages} page{'s' if pages != 1 else ''}")
        x0, y0 = max(0.0, min(x, x + w)), max(0.0, min(y, y + h))
        x1, y1 = min(1.0, max(x, x + w)), min(1.0, max(y, y + h))
        if x1 - x0 <= 1e-6 or y1 - y0 <= 1e-6:
            continue
        grouped.setdefault(page, []).append((index, (x0, y0, x1 - x0, y1 - y0)))
    if not grouped:
        raise DocToolsError("No boxes to redact: every box was empty or off the page")
    return dict(sorted(grouped.items()))


def _overlay(writer: PdfWriter, page, frame: Frame, boxes: list[tuple[float, float, float, float]], black: bool, label: str | None) -> None:
    fill = (0.0, 0.0, 0.0) if black else (1.0, 1.0, 1.0)
    ink = (1.0, 1.0, 1.0) if black else (0.0, 0.0, 0.0)
    font_name = None
    parts = [draw.cm(frame.matrix), "/Artifact BMC", draw.fill_color(fill)]
    for box in boxes:
        x, y, w, h = frame.fraction_to_visual(*box)
        parts.append(f"{draw.num(x)} {draw.num(y)} {draw.num(w)} {draw.num(h)} re f")
    if label:
        unit = draw.text_width(label, LABEL_FONT, 1.0)
        for box in boxes:
            x, y, w, h = frame.fraction_to_visual(*box)
            size = min(10.0, h * 0.7, (w - 4) / unit if unit else 0)
            if size < 4:
                continue
            if font_name is None:
                font_name = draw.add_resource(page, "/Font", LABEL_PREFIX, writer._add_object(draw.font_dict(LABEL_FONT)))
            tw = unit * size
            cap = draw.ascent(LABEL_FONT, size)
            tx, ty = x + (w - tw) / 2, y + (h - cap) / 2
            parts.append(f"{draw.fill_color(ink)} BT /{font_name} {draw.num(size)} Tf 1 0 0 1 {draw.num(tx)} {draw.num(ty)} Tm "
                         f"<{draw.encode(label).hex()}> Tj ET {draw.fill_color(fill)}")
    parts.append("EMC")
    draw.add_content(writer, page, "\n".join(parts))


def _rasterize(writer: PdfWriter, numbers: list[int], boxes: dict, frames: dict, black: bool, dpi: int) -> None:
    import pypdfium2 as pdfium
    from PIL import ImageDraw

    buffer = io.BytesIO()
    writer.write(buffer)
    document = pdfium.PdfDocument(buffer.getvalue())
    try:
        for number in numbers:
            ppage = document[number - 1]
            bitmap = ppage.render(scale=dpi / 72, draw_annots=True, may_draw_forms=False)
            image = bitmap.to_pil().convert("RGB")
            ppage.close()
            painter = ImageDraw.Draw(image)
            fill = (0, 0, 0) if black else (255, 255, 255)
            for _, (x, y, w, h) in boxes[number]:
                c0, r0 = math.floor(x * image.width), math.floor(y * image.height)
                c1, r1 = math.ceil((x + w) * image.width), math.ceil((y + h) * image.height)
                painter.rectangle((c0, r0, max(c0, c1 - 1), max(r0, r1 - 1)), fill=fill)
            page = writer.pages[number - 1]
            frame = frames[number]
            stream = _flate_image({
                "/Type": NameObject("/XObject"), "/Subtype": NameObject("/Image"),
                "/Width": NumberObject(image.width), "/Height": NumberObject(image.height),
                "/BitsPerComponent": NumberObject(8), "/ColorSpace": NameObject("/DeviceRGB"),
            }, image.tobytes())
            ref = writer._add_object(stream)
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/XObject"): DictionaryObject({NameObject("/RdPage"): ref}),
            })
            content = DecodedStreamObject()
            content.set_data(f"q {draw.cm(frame.matrix)} {draw.num(frame.width)} 0 0 {draw.num(frame.height)} 0 0 cm /RdPage Do Q".encode("latin-1"))
            page[NameObject("/Contents")] = writer._add_object(content)
            for key in ("/Annots", "/Group", "/Thumb", "/PieceInfo", "/StructParents"):
                page.pop(key, None)
    finally:
        document.close()


def _streams_and_strings(reader: PdfReader):
    """Every searchable piece of the file: decompressed non-image, non-font streams and strings."""
    ids: set[int] = set()
    for entries in reader.xref.values():
        ids.update(entries.keys())
    ids.update(getattr(reader, "xref_objStm", {}).keys())

    def strings(obj, depth=0):
        if depth > 40:
            return
        if isinstance(obj, (TextStringObject, ByteStringObject)):
            yield str(obj) if isinstance(obj, TextStringObject) else bytes(obj).decode("latin-1")
        elif isinstance(obj, DictionaryObject):
            for value in obj.values():
                if not isinstance(value, IndirectObject):
                    yield from strings(value, depth + 1)
        elif isinstance(obj, ArrayObject):
            for value in obj:
                if not isinstance(value, IndirectObject):
                    yield from strings(value, depth + 1)

    for idnum in sorted(ids):
        try:
            obj = reader.get_object(idnum)
        except Exception:  # noqa: BLE001
            continue
        if obj is None:
            continue
        yield from (("string", idnum, s) for s in strings(obj))
        if isinstance(obj, StreamObject):
            if obj.get("/Subtype") in ("/Image", "/Type1C", "/CIDFontType0C", "/OpenType") or "/Length1" in obj or "/Length2" in obj:
                continue
            try:
                yield "stream", idnum, obj.get_data()
            except Exception:  # noqa: BLE001
                continue


def _appearance_streams(pages) -> dict[int, int]:
    """Object number -> page number of every annotation appearance stream."""
    found: dict[int, int] = {}
    for number, page in enumerate(pages, start=1):
        annots = _resolve(page.get("/Annots"))
        for ref in annots if isinstance(annots, ArrayObject) else []:
            annot = _resolve(ref)
            ap = _resolve(annot.get("/AP")) if isinstance(annot, DictionaryObject) else None
            if not isinstance(ap, DictionaryObject):
                continue
            for key in ("/N", "/R", "/D"):
                value = ap.raw_get(key) if key in ap else None
                items = [value]
                if isinstance(_resolve(value), DictionaryObject) and not isinstance(_resolve(value), StreamObject):
                    items = [_resolve(value).raw_get(k) for k in _resolve(value)]
                for item in items:
                    if isinstance(item, IndirectObject):
                        found[item.idnum] = number
    return found


def _verify(output: Path, boxes: dict, black: bool, label: str | None,
            phrases: list[str], fully: list[str], model: _TextModel) -> list[str]:
    problems: list[str] = []
    try:
        reader = PdfReader(str(output))
        pages = list(reader.pages)
    except Exception as error:  # noqa: BLE001
        return [f"the output could not be read back ({error})"]
    walker = _Walker(None, black, verify=True)
    user_boxes: dict[int, list[tuple[int, Rect]]] = {}
    for number, items in boxes.items():
        frame = Frame(pages[number - 1])
        user_boxes[number] = [(i, frame.fraction_to_user(*box)) for i, box in items]
        walker.page(pages[number - 1], number, user_boxes[number])
        _annotations(pages[number - 1], [b for _, b in user_boxes[number]], walker.stats, None, True, problems, number)
    problems.extend(walker.problems)

    # pdfplumber's view of the text: nothing but the label may sit under a box.
    label_chars = set(_norm(label or ""))
    with open_plumber(output, None) as pdf:
        parts = []
        for number, ppage in enumerate(pdf.pages, start=1):
            frame = Frame(pages[number - 1], ppage.bbox)
            for text, char in _textmap(ppage).tuples:
                parts.append(text)
                if char is None or number not in user_boxes or not text.strip():
                    continue
                r = _char_rect(frame, char)
                cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
                if any(_inside(box, cx, cy) for _, box in user_boxes[number]):
                    is_label = text.casefold() in label_chars and str(char.get("fontname", "")).endswith(LABEL_FONT)
                    if not is_label:
                        problems.append(f"text is still under a box on page {number}")
            parts.append("\n")
    out_text = _norm("".join(parts))
    label_norm = _norm(label or "")
    for phrase in phrases:
        p = _norm(phrase)
        if label_norm and p in label_norm:
            continue
        if out_text.count(p) > model.remaining.count(p):
            problems.append("a redacted phrase can still be extracted from the text")
            break

    # The raw file and every decompressed stream and string.
    searchable = [p for p in fully if not (label_norm and _norm(p) in label_norm) and _searchable_raw(p)]
    if searchable:
        raw = output.read_bytes()
        byte_patterns = [re.compile(_phrase_regex(p).encode("latin-1", errors="ignore"), re.I) for p in searchable
                         if all(ord(c) < 256 for c in _norm(p))]
        utf16 = [_norm(p).encode("utf-16-be") for p in searchable]
        str_patterns = [re.compile(_phrase_regex(p), re.I) for p in searchable]
        long_patterns = [bp for bp, p in zip(byte_patterns, searchable) if len(_norm(p)) >= 6]
        appearances = _appearance_streams(pages)
        for kind, idnum, value in _streams_and_strings(reader):
            if kind == "string":
                found = any(sp.search(value) for sp in str_patterns)
            else:
                found = any(bp.search(value) for bp in byte_patterns) or any(u in value for u in utf16 if len(u) >= 8)
            if not found:
                continue
            if idnum in appearances:
                problems.append(f"a redacted phrase still shows in a comment or form field on page {appearances[idnum]} "
                                "outside the boxes; cover that too")
            else:
                problems.append("a redacted phrase is still in the file" + (" (in a document string)" if kind == "string" else ""))
            break
        else:
            if any(bp.search(raw) for bp in long_patterns):
                problems.append("a redacted phrase is still in the file's bytes")
    return list(dict.fromkeys(problems))


def redact(
    reader: PdfReader,
    path: Path,
    output: Path,
    boxes: list[dict],
    *,
    password: str | None = None,
    fill: str = "black",
    label: str | None = None,
    scrub: bool = True,
    rasterize: bool = False,
    dpi: int = 200,
    progress: Callable[[int, int], None] | None = None,
) -> RedactResult:
    """Redact `boxes` (fractions of the visible page) and write a verified copy to `output`."""
    if fill not in ("black", "white"):
        raise DocToolsError("Fill must be black or white")
    black = fill == "black"
    label = " ".join(label.split()) if label else None
    if label:
        if len(label) > 40:
            raise DocToolsError("The label is too long (40 characters at most)")
        draw.encode(label)
    if not 50 <= dpi <= 600:
        raise DocToolsError("Resolution must be between 50 and 600 dpi")
    grouped = clean_boxes(boxes, len(reader.pages))

    writer = PdfWriter(clone_from=reader)
    frames = {number: Frame(writer.pages[number - 1]) for number in grouped}
    user_boxes = {number: [(i, frames[number].fraction_to_user(*box)) for i, box in items] for number, items in grouped.items()}
    model = _text_model(path, password, reader, user_boxes)

    result = RedactResult(areas=sum(len(v) for v in grouped.values()), pages=list(grouped))
    walker = _Walker(writer, black)
    steps = len(grouped) + 2
    for step, (number, items) in enumerate(user_boxes.items(), start=1):
        if progress:
            progress(step, steps)
        page = writer.pages[number - 1]
        walker.page(page, number, items)
        _annotations(page, [b for _, b in items], walker.stats, writer._root_object, False, [], number)
        page.pop("/Thumb", None)
    stats = walker.stats
    result.chars, result.image_regions, result.images_blanked = stats.chars, stats.image_regions, stats.images_blanked
    result.paths_removed, result.paths_partial = stats.paths_removed, stats.paths_partial
    result.annotations, result.fields = stats.annotations, stats.fields

    if rasterize:
        if progress:
            progress(steps - 1, steps)
        _rasterize(writer, list(grouped), grouped, frames, black, dpi)
        result.rasterized = list(grouped)

    for number, items in grouped.items():
        _overlay(writer, writer.pages[number - 1], frames[number], [box for _, box in items], black, label)

    # What was under the boxes, from both readings of the text.
    phrases, wholes = _phrases([*model.under.values(), *stats.box_text.values()])
    fully = [p for p in phrases if _norm(p) not in model.remaining]
    result.left_elsewhere = sum(1 for w in wholes if _norm(w) in model.remaining)
    result.strings_replaced = _scrub_strings(writer, fully)

    if progress:
        progress(steps, steps)
    buffer = io.BytesIO()
    writer.write(buffer)
    buffer.seek(0)
    fresh = PdfReader(buffer)
    try:
        if scrub:
            from doctools.pdf import security

            removed = security.strip(fresh, output, {"metadata", "xmp", "attachments", "javascript", "thumbnails"})
            result.scrubbed = [item for item in removed if "earlier saved version" not in item]
        else:
            final = PdfWriter(clone_from=fresh)
            with output.open("wb") as handle:
                final.write(handle)
        problems = _verify(output, grouped, black, label, phrases, fully, model)
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    if problems:
        output.unlink(missing_ok=True)
        raise DocToolsError("Redaction could not be verified, so nothing was saved: " + "; ".join(problems[:4])
                            + ". Try larger boxes, or turn the redacted pages into images (--rasterize).")
    result.verified = True
    return result


def progress_printer(label: str = "Step") -> Callable[[int, int], None]:
    def show(step: int, total: int) -> None:
        print(f"{label} {step} of {total}", file=sys.stderr, flush=True)
    return show
