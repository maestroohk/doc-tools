"""Turn a digital PDF into an editable Word document (or Markdown), keeping its formatting.

Every character comes from pdfplumber with its font, size, colour and position. From those the page is
rebuilt: lines and paragraphs (by spacing and indentation), headings (size relative to the body text,
or a short bold line), bullet and numbered lists (nested by indent), centred and right-aligned
paragraphs, and runs of bold, italic, underlined, coloured and superscript text. Ruled tables come from
pdfplumber's line detection, borderless ones from columns of text lined up with clear gutters; both
become real Word tables. Embedded pictures are placed where they are drawn, at their size, and URI
links become hyperlinks. Columns are read one after the other, running headers, footers and page
numbers are dropped, and scanned pages (no text layer) go through the OCR export pipeline.
"""

import io
import re
import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from doctools.common import parse_ranges, require_file
from doctools.errors import DocToolsError
from doctools.pdf import docx_writer as dx
from doctools.pdf import ocr as _ocr
from doctools.pdf import ocr_export as ox

FORMATS = ("docx", "md")
OCR_MODES = ("auto", "always", "never")
SUFFIX_FORMATS = {".docx": "docx", ".md": "md", ".markdown": "md", ".zip": "md"}

Box = tuple[float, float, float, float]  # x0, top, x1, bottom in points, origin top left
Progress = Callable[[int, int], None] | None

# Pictures smaller than this (pixels in the file) are icons, bullets or rules: left out.
MIN_IMAGE_PX = 24


# ---------------------------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Style:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    color: str | None = None  # RRGGBB; None = automatic (black)
    size: float | None = None  # points, mapped to a usual size
    font: str | None = None  # a Word font family
    vert: str | None = None  # superscript | subscript
    link: str | None = None


@dataclass
class Run:
    text: str
    style: Style = Style()


@dataclass
class Cell:
    runs: list[Run] = field(default_factory=list)
    colspan: int = 1
    rowspan: int = 1  # rows this cell covers (first cell of a vertical merge)
    merged: bool = False  # covered by the cell above
    align: str | None = None

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs).strip()


@dataclass
class Item:
    """One block of the output: heading, paragraph, list item, table, figure or note."""

    type: str
    runs: list[Run] = field(default_factory=list)
    level: int | None = None  # headings: 0 = title, 1-3
    ordered: bool = False
    number: int | None = None
    depth: int = 0  # list nesting
    align: str | None = None  # center | right
    rows: list[list[Cell]] | None = None
    widths: list[float] | None = None  # table columns, points
    ruled: bool = False
    image: bytes | None = None
    extension: str = "png"
    size: tuple[float, float] = (0.0, 0.0)  # figures: drawn width and height, points
    file: str | None = None  # figures: file name next to Markdown

    @property
    def text(self) -> str:
        if self.rows is not None:
            return "\n".join("\t".join(c.text for c in row if not c.merged) for row in self.rows)
        return "".join(r.text for r in self.runs).strip()


@dataclass
class PageResult:
    number: int
    items: list[Item] = field(default_factory=list)
    ocr: bool = False
    skipped: bool = False


@dataclass
class Conversion:
    name: str
    pages: list[PageResult]
    page_size: tuple[float, float] = (612.0, 792.0)
    margins: tuple[float, float, float, float] = (72.0, 72.0, 72.0, 72.0)  # top, right, bottom, left
    body_font: str = "Calibri"
    body_size: float = 11.0
    notes: list[str] = field(default_factory=list)

    def _items(self):
        for page in self.pages:
            yield from page.items

    @property
    def title(self) -> str:
        for item in self._items():
            if item.type == "heading" and item.text:
                return item.text
        return self.name

    @property
    def tables(self) -> int:
        return sum(1 for i in self._items() if i.type == "table")

    @property
    def images(self) -> int:
        return sum(1 for i in self._items() if i.type == "figure")

    @property
    def links(self) -> int:
        count = 0
        for item in self._items():
            groups = [c.runs for row in item.rows for c in row] if item.rows else [item.runs]
            for runs in groups:
                for index, run in enumerate(runs):
                    if run.style.link and (index == 0 or runs[index - 1].style.link != run.style.link):
                        count += 1
        return count

    def summary(self) -> str:
        def plural(n: int, word: str) -> str:
            return f"{n} {word}{'' if n == 1 else 's'}"

        done = [p for p in self.pages if not p.skipped]
        parts = [plural(len(self.pages), "page"),
                 f"{plural(self.tables, 'table')}, {plural(self.images, 'image')}, {plural(self.links, 'link')}"]
        ocr_pages = sum(p.ocr for p in done)
        if ocr_pages:
            parts.append(f"OCR on {plural(ocr_pages, 'page')}")
        skipped = sum(p.skipped for p in self.pages)
        if skipped:
            parts.append(f"{plural(skipped, 'scanned page')} left out")
        return "; ".join(parts)


# ---------------------------------------------------------------------------------------------
# Fonts and styles
# ---------------------------------------------------------------------------------------------

_SUBSET = re.compile(r"^[A-Z]{6}\+")
_BOLD = re.compile(r"bold|black|heavy|semibold|demi|ultra|extrab|[-,]bd$|[-,]bdit", re.I)
_ITALIC = re.compile(r"italic|oblique|slanted|[-,]it$|[-,]bdit|kursiv", re.I)
_KNOWN_FAMILIES = [
    ("timesnewroman", "Times New Roman"), ("times", "Times New Roman"), ("courier", "Courier New"),
    ("arial", "Arial"), ("helvetica", "Arial"), ("calibri", "Calibri"), ("cambria", "Cambria"),
    ("georgia", "Georgia"), ("verdana", "Verdana"), ("tahoma", "Tahoma"), ("garamond", "Garamond"),
    ("trebuchet", "Trebuchet MS"), ("segoe", "Segoe UI"), ("centurygothic", "Century Gothic"),
    ("bookantiqua", "Book Antiqua"), ("palatino", "Palatino Linotype"), ("consolas", "Consolas"),
    ("liberationserif", "Times New Roman"), ("tinos", "Times New Roman"), ("liberationsans", "Arial"),
    ("arimo", "Arial"), ("liberationmono", "Courier New"), ("cousine", "Courier New"), ("symbol", "Symbol"),
]
_MONO = re.compile(r"mono|code|consol|menlo|typewriter|fixed", re.I)
_SERIF = re.compile(r"serif|roman|minion|caslon|baskerville|charter|merriweather|lora|bodoni|didot|"
                    r"garamond|century|book|plantin|sabon|utopia|cmr|nimbusrom|dejavuserif", re.I)
_SIZES = [6, 7, 8, 9, 10, 10.5, 11, 12, 13, 14, 15, 16, 18, 20, 22, 24, 26, 28, 32, 36, 40, 44, 48, 54, 60, 66, 72]


def font_family(name: str, serif: bool = False, fixed: bool = False) -> str:
    """A similar font Word has for a PDF font name."""
    key = re.sub(r"[\s_-]", "", _SUBSET.sub("", name)).lower()
    for prefix, family in _KNOWN_FAMILIES:
        if key.startswith(prefix):
            return family
    if fixed or _MONO.search(key):
        return "Courier New"
    if (serif or _SERIF.search(key)) and "sans" not in key:
        return "Cambria"
    return "Calibri"


def usual_size(size: float) -> float:
    """The nearest usual font size, e.g. 10.97 -> 11, 15.6 -> 16."""
    if size > 72:
        return float(round(size))
    return float(min(_SIZES, key=lambda s: abs(s - size)))


def _hex_color(value) -> str | None:
    """RRGGBB for a fill colour (gray, RGB or CMYK); None for black, near black or unknown."""
    if not isinstance(value, (tuple, list)) or not value or not all(isinstance(v, (int, float)) for v in value):
        return None
    values = [min(1.0, max(0.0, float(v))) for v in value]
    if len(values) == 1:
        r = g = b = values[0]
    elif len(values) == 3:
        r, g, b = values
    elif len(values) == 4:
        c, m, y, k = values
        r, g, b = (1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)
    else:
        return None
    rgb = [round(v * 255) for v in (r, g, b)]
    if max(rgb) < 64 and max(rgb) - min(rgb) < 24:
        return None
    return "".join(f"{v:02X}" for v in rgb)


def _font_flags(reader_page) -> dict[str, tuple[bool, bool, bool, bool]]:
    """Font name -> (bold, italic, serif, fixed pitch) from each font's descriptor."""
    out: dict[str, tuple[bool, bool, bool, bool]] = {}

    def walk(resources, depth: int) -> None:
        resources = resources.get_object() if resources is not None else None
        if not resources or depth > 4:
            return
        fonts = resources.get("/Font")
        for _, ref in (fonts.get_object() if fonts is not None else {}).items():
            font = ref.get_object()
            base = str(font.get("/BaseFont", ""))[1:]
            descriptor = font.get("/FontDescriptor")
            if descriptor is None and "/DescendantFonts" in font:
                descendants = font["/DescendantFonts"].get_object()
                if descendants:
                    descriptor = descendants[0].get_object().get("/FontDescriptor")
            if descriptor is None:
                continue
            descriptor = descriptor.get_object()
            flags = int(descriptor.get("/Flags", 0) or 0)
            weight = float(descriptor.get("/FontWeight", 0) or 0)
            angle = float(descriptor.get("/ItalicAngle", 0) or 0)
            out[_SUBSET.sub("", base)] = (
                bool(flags & 0x40000) or weight >= 600, bool(flags & 0x40) or abs(angle) > 3,
                bool(flags & 0x2), bool(flags & 0x1),
            )
        xobjects = resources.get("/XObject")
        for _, ref in (xobjects.get_object() if xobjects is not None else {}).items():
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Form":
                walk(obj.get("/Resources"), depth + 1)

    try:
        walk(reader_page.get("/Resources"), 0)
    except Exception:  # a broken font dictionary only costs us the descriptor hints
        pass
    return out


# ---------------------------------------------------------------------------------------------
# Characters, lines and runs
# ---------------------------------------------------------------------------------------------


@dataclass
class Char:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    style: Style

    @property
    def blank(self) -> bool:
        return self.text.isspace()


@dataclass
class TLine(ox.Line):
    """A line of text (or a table or picture standing in for one while ordering the page)."""

    chars: list[list[Char]] = field(default_factory=list)  # per word
    kind: str = "text"  # text | table | figure
    payload: Item | None = None
    row: int = -1  # lines from the same baseline share a row number

    @property
    def all_bold(self) -> bool:
        letters = [c for w in self.chars for c in w if c.text.isalnum()]
        return bool(letters) and all(c.style.bold for c in letters)


_MARKER = re.compile(r"^(\(?(\d{1,3}|[a-zA-Z]|[ivxIVX]{1,5})[.)]|[•·●▪■◦○‣⁃∙➢–—*+-])$")


def _char_style(ch: dict, fonts: dict, links: list[tuple[Box, str]]) -> Style:
    name = _SUBSET.sub("", str(ch.get("fontname") or ""))
    bold, italic, serif, fixed = fonts.get(name, (False, False, False, False))
    bold = bold or bool(_BOLD.search(name))
    italic = italic or bool(_ITALIC.search(name))
    matrix = ch.get("matrix") or (1, 0, 0, 1, 0, 0)
    if not italic and matrix[1] == 0 and matrix[3] and abs(matrix[2] / matrix[3]) > 0.12:
        italic = True  # slanted with the text matrix
    cx, cy = (ch["x0"] + ch["x1"]) / 2, (ch["top"] + ch["bottom"]) / 2
    link = next((uri for (x0, top, x1, bottom), uri in links if x0 <= cx <= x1 and top <= cy <= bottom), None)
    return Style(bold=bold, italic=italic, color=_hex_color(ch.get("non_stroking_color")),
                 size=usual_size(float(ch.get("size") or 0) or 10), font=font_family(name, serif, fixed), link=link)


def rotate_box(box: Box, turns: int, width: float, height: float) -> Box:
    """A box on a width x height page, after turning the page `turns` quarter turns clockwise."""
    x0, top, x1, bottom = box
    turns %= 4
    if turns == 1:
        return height - bottom, x0, height - top, x1
    if turns == 2:
        return width - x1, height - bottom, width - x0, height - top
    if turns == 3:
        return top, width - x1, bottom, width - x0
    return box


def _direction(ch: dict) -> int:
    """Quarter turns (clockwise) that make this character upright: 0, 1 (reads upwards), 2, 3 (downwards)."""
    if ch.get("upright", True):
        return 0
    a, b = (ch.get("matrix") or (1, 0))[:2]
    if abs(b) > abs(a):
        return 3 if b < 0 else 1
    return 2 if a < 0 else 0


def page_turns(page) -> int:
    """Quarter turns that make most of the page's text upright (text set sideways or upside down)."""
    counts = Counter(_direction(ch) for ch in page.chars if (ch.get("text") or "").strip())
    if not counts:
        return 0
    turns, count = counts.most_common(1)[0]
    return turns if count > 0.6 * sum(counts.values()) else 0


def _chars(page, fonts: dict, links: list[tuple[Box, str]], turns: int = 0) -> list[Char]:
    out = []
    width, height = float(page.width), float(page.height)
    for ch in page.chars:
        text = ch.get("text") or ""
        if not text or _direction(ch) != turns:
            continue
        x0, top, x1, bottom = rotate_box((ch["x0"], ch["top"], ch["x1"], ch["bottom"]), turns, width, height)
        # pdfminer gives sideways characters their advance as the size; the turned box height is the size.
        size = (bottom - top if turns else float(ch.get("size") or 0)) or 10
        out.append(Char(text, x0, x1, top, bottom, size,
                        _char_style({**ch, "x0": x0, "x1": x1, "top": top, "bottom": bottom, "size": size}, fonts, links)))
    return out


def _rows(chars: list[Char]) -> list[list[Char]]:
    """Characters grouped by baseline."""
    rows: list[list[Char]] = []
    first = size = 0.0
    for char in sorted(chars, key=lambda c: c.bottom):
        if rows and char.bottom - first <= 0.5 * max(size, char.size):
            rows[-1].append(char)
            size = max(size, char.size)
        else:
            rows.append([char])
            first, size = char.bottom, char.size
    return rows


def _segments(row: list[Char]) -> list[list[list[Char]]]:
    """A row's characters as segments (split at wide gaps: columns, table cells) of words."""
    segments: list[list[list[Char]]] = [[]]
    word: list[Char] = []
    last: Char | None = None
    space = False

    def close_word() -> None:
        nonlocal word
        if word:
            segments[-1].append(word)
            word = []

    for char in sorted(row, key=lambda c: c.x0):
        if char.blank:
            space = True
            continue
        if last is not None:
            size = max(char.size, last.size)
            gap = char.x0 - last.x1
            if char.text == last.text and abs(char.x0 - last.x0) < 0.2 * size and abs(char.top - last.top) < 0.2 * size:
                if not last.style.bold:  # printed twice, slightly offset: fake bold
                    last.style = replace(last.style, bold=True)
                continue
            if gap > 1.6 * size:
                pending = segments[-1] + ([word] if word else [])
                marker = len(pending) == 1 and _MARKER.match("".join(c.text for c in pending[0]))
                close_word()
                if not (marker and gap < 4 * size):
                    segments.append([])
            elif space or gap > 0.17 * size:
                close_word()
        word.append(char)
        last = char
        space = False
    close_word()
    return [s for s in segments if s]


def _make_line(words: list[list[Char]], row: int = -1) -> TLine:
    sizes = [c.size for w in words for c in w if c.text.isalnum()] or [c.size for w in words for c in w]
    main = statistics.median(sizes)
    full = [c.bottom for w in words for c in w if c.size >= 0.9 * main]
    baseline = statistics.median(full) if full else max(c.bottom for w in words for c in w)
    for w in words:
        for c in w:
            if c.size < 0.85 * main:
                vert = ("superscript" if c.bottom < baseline - 0.15 * main
                        else "subscript" if c.bottom > baseline + 0.1 * main else None)
                if vert:
                    c.style = replace(c.style, vert=vert, size=usual_size(main))
    boxes = [(min(c.x0 for c in w), min(c.top for c in w), max(c.x1 for c in w), max(c.bottom for c in w)) for w in words]
    ox_words = [ox.Word("".join(c.text for c in w), None, b) for w, b in zip(words, boxes)]
    return TLine(ox_words, ox._union(boxes), main, chars=words, row=row)


def _mark_underlines(lines: list[TLine], rules: list[Box]) -> None:
    """Thin horizontal rules just under a line's text (and no wider than it) underline those letters."""
    for line in lines:
        width = line.box[2] - line.box[0]
        for x0, top, x1, bottom in rules:
            y = (top + bottom) / 2
            if x1 - x0 > width + 2 * line.size or x1 < line.box[0] or x0 > line.box[2]:
                continue
            for word in line.chars:
                for c in word:
                    if x0 - 1 <= (c.x0 + c.x1) / 2 <= x1 + 1 and c.bottom - 0.32 * c.size <= y <= c.bottom + 0.15 * c.size:
                        c.style = replace(c.style, underline=True)


def text_lines(chars: list[Char], rules: list[Box] | None = None, start_row: int = 0) -> list[TLine]:
    lines = []
    for index, row in enumerate(_rows(chars)):
        for segment in _segments(row):
            lines.append(_make_line(segment, start_row + index))
    if rules:
        _mark_underlines(lines, rules)
    return lines


def _append_words(tokens: list[list[Char]], words: list[list[Char]]) -> None:
    """Add a line's words to a block, joining a word hyphenated across the line break."""
    if not words:
        return
    if tokens:
        last = tokens[-1]
        text = "".join(c.text for c in last)
        nxt = words[0][0].text
        if len(text) > 2 and text[-1] in "-­¬" and text[-2].isalpha() and nxt.islower():
            tokens[-1] = last[:-1] + words[0]
            words = words[1:]
    tokens.extend(list(w) for w in words)


def _plain(style: Style) -> Style:
    return Style(size=style.size, font=style.font)


def runs_of(tokens: list[list[Char]]) -> list[Run]:
    """Merge words into runs of equal style; a space between two differently styled words is plain."""
    pieces: list[tuple[str, Style]] = []
    for index, word in enumerate(tokens):
        if index:
            before, after = tokens[index - 1][-1].style, word[0].style
            if before == after:
                space = before
            elif before.link and before.link == after.link:
                space = replace(_plain(before), link=before.link)
            else:
                space = _plain(before)
            pieces.append((" ", space))
        pieces.extend((c.text, c.style) for c in word)
    runs: list[Run] = []
    for text, style in pieces:
        if runs and runs[-1].style == style:
            runs[-1].text += text
        else:
            runs.append(Run(text, style))
    return runs


# ---------------------------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------------------------


def _snap(values: list[float], tolerance: float = 2.0) -> list[float]:
    out: list[float] = []
    for value in sorted(values):
        if not out or value - out[-1] > tolerance:
            out.append(value)
    return out


def _index(edges: list[float], value: float) -> int:
    return min(range(len(edges)), key=lambda i: abs(edges[i] - value))


def _cell_runs(chars: list[Char], box: Box) -> tuple[list[Run], str | None]:
    inside = [c for c in chars if box[0] <= (c.x0 + c.x1) / 2 <= box[2] and box[1] <= (c.top + c.bottom) / 2 <= box[3]]
    lines = sorted(text_lines(inside), key=lambda l: (l.box[1], l.box[0]))
    tokens: list[list[Char]] = []
    for line in lines:
        _append_words(tokens, line.chars)
    align = None
    if lines:
        left = min(l.box[0] for l in lines) - box[0]
        right = box[2] - max(l.box[2] for l in lines)
        if right < 6 and left > right + 8:
            align = "right"
        elif left > 6 and right > 6 and abs(left - right) < 3:
            align = "center"
    return runs_of(tokens), align


def ruled_tables(page, chars: list[Char]) -> list[tuple[Box, Item]]:
    """Tables drawn with ruling lines (pdfplumber's line strategy), with merged cells."""
    found = []
    try:
        tables = page.find_tables({"vertical_strategy": "lines", "horizontal_strategy": "lines"})
    except Exception:  # odd geometry in a page should not stop the conversion
        return []
    for table in tables:
        cells = [c for c in table.cells if c[2] - c[0] > 1 and c[3] - c[1] > 1]
        if not cells:
            continue
        xs = _snap([v for c in cells for v in (c[0], c[2])])
        ys = _snap([v for c in cells for v in (c[1], c[3])])
        ncols, nrows = len(xs) - 1, len(ys) - 1
        if ncols < 2 or nrows < 2:
            continue  # a box around some text, not a table
        grid: list[list[Cell | str | None]] = [[None] * ncols for _ in range(nrows)]
        for box in sorted(cells, key=lambda c: (c[1], c[0])):
            c0, c1 = _index(xs, box[0]), _index(xs, box[2])
            r0, r1 = _index(ys, box[1]), _index(ys, box[3])
            if c1 <= c0 or r1 <= r0 or grid[r0][c0] is not None:
                continue
            runs, align = _cell_runs(chars, box)
            grid[r0][c0] = Cell(runs, colspan=c1 - c0, rowspan=r1 - r0, align=align)
            for r in range(r0, r1):
                for c in range(c0, c1):
                    if (r, c) != (r0, c0) and grid[r][c] is None:
                        grid[r][c] = Cell(colspan=c1 - c0, merged=True) if c == c0 else "covered"
        rows: list[list[Cell]] = []
        for r in range(nrows):
            row = []
            c = 0
            while c < ncols:
                cell = grid[r][c]
                if cell == "covered":
                    c += 1
                    continue
                if cell is None:
                    cell = Cell()
                row.append(cell)
                c += cell.colspan
            rows.append(row)
        if not any(cell.text for row in rows for cell in row):
            continue
        widths = [xs[i + 1] - xs[i] for i in range(ncols)]
        found.append((tuple(table.bbox), Item("table", rows=rows, widths=widths, ruled=True)))
    return found


def _wrapped_prose(rows: list[list[TLine]], columns: list[list[float]]) -> bool:
    """A column whose pieces read as one sentence wrapped over lines (a narrow text column, not cells)."""
    for column in columns:
        pieces = [next((l for l in group if l.box[0] < column[1] + 2 and column[0] - 2 < l.box[2]), None) for group in rows]
        wraps = sum(
            1 for a, b in zip(pieces, pieces[1:])
            if a is not None and b is not None and len(a.words) >= 2
            and not a.text.endswith((".", "!", "?", ":", ";")) and b.text[:1].islower()
        )
        if wraps >= 2 and wraps >= 0.4 * sum(p is not None for p in pieces):
            return True
    return False


def aligned_tables(lines: list[TLine], page_width: float) -> list[tuple[list[TLine], Item]]:
    """Borderless tables: three or more rows of short pieces of text lined up in columns with clear gutters."""
    by_row: dict[int, list[TLine]] = {}
    for line in lines:
        if line.kind == "text":
            by_row.setdefault(line.row, []).append(line)
    rows = sorted((sorted(group, key=lambda l: l.box[0]) for group in by_row.values()), key=lambda g: g[0].box[1])

    def short(line: TLine) -> bool:
        return len(line.words) <= 6 and len(line.text) <= 40 and line.box[2] - line.box[0] < page_width * 0.4

    def candidate(group: list[TLine]) -> bool:
        return (len(group) >= 2 and all(short(l) for l in group)
                and not list_marker(group[0]) and not _MARKER.match(group[0].words[0].text))

    found = []
    index = 0
    while index < len(rows):
        if not candidate(rows[index]):
            index += 1
            continue
        columns = [[l.box[0], l.box[2]] for l in rows[index]]
        run = [rows[index]]
        nxt = index + 1
        while nxt < len(rows) and candidate(rows[nxt]):
            group = rows[nxt]
            previous = run[-1]
            size = max(l.size for l in group)
            if group[0].box[1] - max(l.box[3] for l in previous) > 1.6 * size:
                break
            trial = [list(c) for c in columns]
            ok = True
            for line in group:
                hits = [c for c in trial if line.box[0] < c[1] + 2 and c[0] - 2 < line.box[2]]
                if len(hits) > 1:
                    ok = False
                    break
                if hits:
                    hits[0][0], hits[0][1] = min(hits[0][0], line.box[0]), max(hits[0][1], line.box[2])
                else:
                    trial.append([line.box[0], line.box[2]])
            if not ok:
                break
            trial.sort()
            if any(b[0] - a[1] < 0.8 * size for a, b in zip(trial, trial[1:])):
                break
            columns = trial
            run.append(group)
            nxt += 1
        cells = [l for group in run for l in group]
        filled = len(cells) / (len(run) * max(1, len(columns)))
        if (len(run) >= 3 and len(columns) >= 2 and filled >= 0.6 and statistics.median(len(l.text) for l in cells) <= 24
                and not _wrapped_prose(run, columns)):
            columns.sort()
            table_rows = []
            for group in run:
                row = [Cell() for _ in columns]
                for line in group:
                    col = next(i for i, c in enumerate(columns) if line.box[0] < c[1] + 2 and c[0] - 2 < line.box[2])
                    tokens: list[list[Char]] = []
                    _append_words(tokens, line.chars)
                    row[col] = Cell(runs_of(tokens))
                table_rows.append(row)
            widths = [(columns[i + 1][0] if i + 1 < len(columns) else columns[i][1] + 12) - columns[i][0]
                      for i in range(len(columns))]
            found.append((cells, Item("table", rows=table_rows, widths=widths, ruled=False)))
            index = nxt
        else:
            index += 1
    return found


# ---------------------------------------------------------------------------------------------
# Reading order and blocks
# ---------------------------------------------------------------------------------------------


def order_lines(lines: list[TLine], width: float, frame: tuple[float, float]) -> list[tuple[TLine, tuple[float, float]]]:
    """Reading order by recursive cuts (columns one after the other), with each line's column frame."""
    if not lines:
        return []
    body = statistics.median(line.size for line in lines)
    min_gap = max(body * 1.2, width * 0.015)
    min_side = body * 3
    min_height = body * 2.5
    out: list[tuple[TLine, tuple[float, float]]] = []

    def extent(group: list[TLine]) -> tuple[float, float]:
        return min(l.box[0] for l in group), max(l.box[2] for l in group)

    def vertical_cut(group: list[TLine]) -> float | None:
        spans = sorted((line.box[0], line.box[2]) for line in group)
        merged: list[list[float]] = []
        for x0, x1 in spans:
            if merged and x0 <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], x1)
            else:
                merged.append([x0, x1])
        candidates = []
        for (a0, a1), (b0, b1) in zip(merged, merged[1:]):
            gap = b0 - a1
            if gap >= min_gap and a1 - merged[0][0] >= min_side and merged[-1][1] - b0 >= min_side:
                candidates.append((gap, (a1 + b0) / 2))
        for _, cut in sorted(candidates, reverse=True):
            # A column runs down several lines; a lone line off to the side (a date, a signature) is not one.
            if (height([l for l in group if l.box[2] <= cut]) >= min_height
                    and height([l for l in group if l.box[2] > cut]) >= min_height):
                return cut
        return None

    def height(group: list[TLine]) -> float:
        total, reach = 0.0, None
        for top, bottom in sorted((l.box[1], l.box[3]) for l in group):
            if reach is None or top > reach:
                total += bottom - top
                reach = bottom
            elif bottom > reach:
                total += bottom - reach
                reach = bottom
        return total

    def order(group: list[TLine], frame: tuple[float, float]) -> None:
        while group:
            if len(group) == 1:
                out.append((group[0], frame))
                return
            cut = vertical_cut(group)
            if cut is not None:
                left = [l for l in group if l.box[2] <= cut]
                right = [l for l in group if l.box[2] > cut]
                order(left, extent(left))
                order(right, extent(right))
                return
            ordered = sorted(group, key=lambda l: (l.box[1], l.box[0]))
            bottom = ordered[0].box[3]
            split = None
            for index in range(1, len(ordered)):
                line = ordered[index]
                overlap = bottom - line.box[1]
                if overlap <= 0.25 * min(line.box[3] - line.box[1], ordered[index - 1].box[3] - ordered[index - 1].box[1]):
                    split = index
                    break
                bottom = max(bottom, line.box[3])
            if split is None:
                out.extend((l, frame) for l in sorted(ordered, key=lambda l: (l.box[1], l.box[0])))
                return
            band = ordered[:split]
            if len(band) == 1:
                out.append((band[0], frame))
            else:
                out.extend((l, frame) for l in sorted(band, key=lambda l: l.box[0]))
            group = ordered[split:]

    order(list(lines), frame)
    return out


_SECTION_NUMBER = re.compile(r"^\(?\d{1,3}[.)]\d")


def list_marker(line: TLine):
    """ocr-export's list marker test, except that "1.4" (a section number) does not start a list."""
    if not line.words or _SECTION_NUMBER.match(line.words[0].text):
        return None
    return ox._list_marker(line)


_LEADERS = re.compile(r"(\.\s?){4,}\s*\d+$|[._\u2026]{3,}\s*[\divxlc]+$", re.I)


def _heading_like(text: str, words: int) -> bool:
    return 0 < words <= 15 and any(c.isalpha() for c in text) and not text.endswith((",", ";"))


def _alignment(lines: list[TLine], frame: tuple[float, float]) -> str | None:
    left_edge, right_edge = frame
    width = right_edge - left_edge
    if width <= 0 or not lines:
        return None
    size = statistics.median(l.size for l in lines)
    lefts = [l.box[0] - left_edge for l in lines]
    rights = [right_edge - l.box[2] for l in lines]
    if min(lefts) > 2 * size and all(abs(a - b) <= max(size, 0.04 * width) for a, b in zip(lefts, rights)):
        return "center"
    if min(lefts) > 3 * size and all(r <= 0.6 * size for r in rights):
        return "right"
    return None


def build_items(ordered: list[tuple[TLine, tuple[float, float]]], body: float) -> list[Item]:
    """Headings, paragraphs, list items, tables and figures from a page's ordered lines."""
    items: list[Item] = []
    tokens: list[list[Char]] = []
    block_lines: list[TLine] = []
    block_frame: tuple[float, float] = (0.0, 0.0)
    current: Item | None = None
    previous: TLine | None = None
    indent = 0.0
    levels: list[float] = []

    def finish() -> None:
        nonlocal current, tokens, block_lines
        if current is not None:
            current.runs = runs_of(tokens)
            if current.type != "list":
                current.align = _alignment(block_lines, block_frame)
            if current.text:
                items.append(current)
        current, tokens, block_lines = None, [], []

    for line, frame in ordered:
        if line.kind != "text":
            finish()
            items.append(line.payload)
            previous = None
            levels = []
            continue
        ratio = line.size / body if body else 1.0
        level = 0 if ratio >= 1.8 else 1 if ratio >= 1.35 else 2 if ratio >= 1.15 else None
        if level is None and line.all_bold and ratio >= 0.95 and len(line.words) <= 10 and not line.text.endswith("."):
            level = 3
        marker = list_marker(line)
        gap = line.box[1] - previous.box[3] if previous else 0.0
        size = max(line.size, previous.size if previous else 0)
        close = previous is not None and -size < gap <= size * 0.9 and abs(line.size - previous.size) <= body * 0.25

        if level is not None and marker is None and _heading_like(line.text, len(line.words)):
            if (current and current.type == "heading" and current.level == level and close
                    and len(block_lines) < 3 and not current.text.endswith(".")):
                _append_words(tokens, line.chars)
                block_lines.append(line)
            else:
                finish()
                current, block_frame = Item("heading", level=level), frame
                _append_words(tokens, line.chars)
                block_lines = [line]
            levels = []
        elif marker is not None:
            ordered_list, number, rest = marker
            finish()
            x = line.box[0]
            tolerance = line.size * 0.5
            while levels and x < levels[-1] - tolerance:
                levels.pop()
            if not levels or x > levels[-1] + tolerance:
                levels.append(x)
            current, block_frame = Item("list", ordered=ordered_list, number=number, depth=len(levels) - 1), frame
            words = line.chars[len(line.words) - len(rest):]
            if len(rest) == len(line.words):  # "1.Open" read as one word
                first = line.chars[0]
                strip = len(line.words[0].text) - len(rest[0].text)
                words = [first[strip:], *line.chars[1:]]
            _append_words(tokens, words)
            block_lines = [line]
            indent = rest[0].box[0] if rest else line.box[0]
        else:
            continues = False
            if current is not None and close and current.type in ("paragraph", "list"):
                if current.type == "list":
                    continues = line.box[0] >= indent - line.size * 0.5
                else:
                    right = max(l.box[2] for l in block_lines)
                    ended = (previous.text.endswith((".", "!", "?", ":"))
                             and previous.box[2] < right - (right - previous.box[0]) * 0.2)
                    if _LEADERS.search(previous.text):
                        ended = True  # a table of contents entry
                    dx0, dx1 = line.box[0] - previous.box[0], line.box[2] - previous.box[2]
                    indented = dx0 > line.size and abs(dx0 + dx1) > line.size * 0.5
                    continues = not ((len(block_lines) > 1 or _LEADERS.search(previous.text)) and ended) and not indented
            if continues:
                _append_words(tokens, line.chars)
                block_lines.append(line)
            else:
                finish()
                current, block_frame = Item("paragraph"), frame
                _append_words(tokens, line.chars)
                block_lines = [line]
                levels = []
        previous = line
    finish()
    return items


def _number_titles(pages: list[PageResult]) -> None:
    """Only the first title-sized heading is the document title; later ones become level 1."""
    seen = False
    for page in pages:
        for item in page.items:
            if item.type == "heading" and item.level == 0:
                if seen:
                    item.level = 1
                seen = True


# ---------------------------------------------------------------------------------------------
# Pictures
# ---------------------------------------------------------------------------------------------


@dataclass
class Picture:
    box: Box
    data: bytes
    extension: str
    pixels: tuple[int, int]


def _encode(image, jpeg: bool) -> bytes:
    buffer = io.BytesIO()
    if image.mode == "RGBA" and image.getchannel("A").getextrema()[0] == 255:
        image = image.convert("RGB")
    if jpeg and image.mode in ("RGB", "L", "RGBX"):
        image.convert("L" if image.mode == "L" else "RGB").save(buffer, "JPEG", quality=90)
    else:
        if image.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            image = image.convert("RGBA" if "A" in image.mode else "RGB")
        image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def page_pictures(pdf_page, pdfium) -> list[Picture]:
    """Embedded raster pictures with their drawn boxes (points, origin top left); tiles are joined."""
    left, bottom, right, top = pdf_page.get_cropbox()
    rotation = pdf_page.get_rotation() // 90  # pdfplumber reports positions on the page as shown
    found = []
    forms: list = []  # matrices of the form XObjects the current object sits in, outermost first
    for obj in pdf_page.get_objects(max_depth=8):
        level = getattr(obj, "level", 0)
        del forms[level:]
        if obj.type == pdfium.raw.FPDF_PAGEOBJ_FORM:
            forms.append(obj.get_matrix())
            continue
        if obj.type != pdfium.raw.FPDF_PAGEOBJ_IMAGE:
            continue
        try:
            px_w, px_h = obj.get_px_size()
            if min(px_w, px_h) < MIN_IMAGE_PX:
                continue
            matrix = obj.get_matrix()
            points = [matrix.on_point(x, y) for x, y in ((0, 0), (1, 0), (0, 1), (1, 1))]
            for form in reversed(forms[:level]):
                points = [form.on_point(x, y) for x, y in points]
            x0, x1 = min(p[0] for p in points), max(p[0] for p in points)
            y0, y1 = min(p[1] for p in points), max(p[1] for p in points)
            box = rotate_box((max(x0, left) - left, top - min(y1, top), min(x1, right) - left, top - max(y0, bottom)),
                             rotation, right - left, top - bottom)
            if box[2] - box[0] < MIN_IMAGE_PX and box[3] - box[1] < MIN_IMAGE_PX:
                continue  # drawn as an icon or a bullet
            try:
                image = obj.get_bitmap(render=True).to_pil()
            except Exception:
                image = obj.get_bitmap(render=False).to_pil()
            jpeg = "DCTDecode" in (obj.get_filters() or [])
            found.append(Picture(box, _encode(image, jpeg), "jpeg" if jpeg and image.mode != "RGBA" else "png",
                                 (px_w, px_h)))
        except Exception:  # an image pdfium can't decode is skipped, not fatal
            continue

    # Pictures cut into touching tiles (strips, a grid) become one picture of that area.
    groups: list[list[Picture]] = []
    for picture in found:
        touching = [g for g in groups if any(_touch(picture.box, other.box) for other in g)]
        merged = [picture]
        for g in touching:
            merged.extend(g)
            groups.remove(g)
        groups.append(merged)
    out = []
    for group in groups:
        if len(group) == 1:
            out.append(group[0])
            continue
        x0, top_, x1, bottom_ = ox._union(p.box for p in group)
        scale = max(p.pixels[0] / max(1.0, p.box[2] - p.box[0]) for p in group)
        scale = min(max(scale, 1.0), 300 / 72)
        width, height = (top - bottom, right - left) if rotation % 2 else (right - left, top - bottom)
        try:
            bitmap = pdf_page.render(scale=scale, crop=(x0, height - bottom_, width - x1, top_))
            image = bitmap.to_pil()
        except Exception:
            out.extend(group)
            continue
        jpeg = all(p.extension == "jpeg" for p in group)
        out.append(Picture((x0, top_, x1, bottom_), _encode(image, jpeg), "jpeg" if jpeg else "png", image.size))
    return out


def _touch(a: Box, b: Box, slack: float = 1.5) -> bool:
    return a[0] <= b[2] + slack and b[0] <= a[2] + slack and a[1] <= b[3] + slack and b[1] <= a[3] + slack


# ---------------------------------------------------------------------------------------------
# The whole job
# ---------------------------------------------------------------------------------------------


@dataclass
class _Digital:
    number: int
    width: float
    height: float
    lines: list[TLine]
    tables: list[tuple[Box, Item]]
    pictures: list[Picture]


def remove_running_lines(pages: list[_Digital]) -> None:
    """Drop page numbers and headers or footers repeated on most pages.

    Like ocr-export, but repeated lines may sit a little further in (15% of the page), as in many
    typeset documents; a lone page number still has to be in the outer 10%.
    """
    def margin(page: _Digital, line: TLine, share: float) -> bool:
        return line.box[3] <= page.height * share or line.box[1] >= page.height * (1 - share)

    counts: Counter[str] = Counter()
    for page in pages:
        counts.update({ox._normalise(l.text) for l in page.lines if margin(page, l, 0.15)})
    needed = max(2, (len(pages) * 6 + 9) // 10)
    for page in pages:
        lines = [l for l in page.lines if not (margin(page, l, 0.1) and ox._PAGE_NUMBER.match(l.text.strip()))]
        kept = [l for l in lines
                if not (len(pages) >= 2 and margin(page, l, 0.15) and counts[ox._normalise(l.text)] >= needed)]
        # A repeated line that is all there is on the page is its content, not a running header.
        page.lines = kept if kept or page.tables or page.pictures else lines


def _open(path: Path, password: str | None):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and reader.decrypt(password or "") == 0:
            raise DocToolsError(
                f"{path.name} is password protected; pass --password" if not password else f"Wrong password for {path.name}"
            )
        len(reader.pages)
    except (PdfReadError, OSError, ValueError, KeyError) as error:
        raise DocToolsError(f"Could not read {path.name}: {error}") from None
    return reader


def _scanned(page) -> bool:
    text = "".join(c.get("text", "") for c in page.chars).strip()
    return len(text) < _ocr._HAS_TEXT and (not text or bool(page.images))


def _ocr_items(path: Path, numbers: list[int], lang: str, password: str | None, images: bool) -> dict[int, list[Item]]:
    document = ox.recognise([path], pages=",".join(map(str, numbers)), lang=lang, images="figures" if images else "none",
                            password=password, force_ocr=True)
    out: dict[int, list[Item]] = {}
    for page in document.pages:
        items = []
        for block in page.blocks:
            if block.type == "figure":
                if block.image:
                    scale = 72 / page.dpi
                    w, h = (block.box[2] - block.box[0]) * scale, (block.box[3] - block.box[1]) * scale
                    items.append(Item("figure", image=block.image, extension="png", size=(w, h)))
                continue
            item = Item(block.type, [Run(block.text)], level=block.level, ordered=block.ordered, number=block.number)
            items.append(item)
        out[page.number] = items
    return out


def convert(
    path: Path,
    pages: str | None = None,
    password: str | None = None,
    images: bool = True,
    ocr: str = "auto",
    lang: str = "eng",
    progress: Progress = None,
) -> Conversion:
    """Read the PDF and rebuild it as blocks of formatted text, tables and pictures."""
    if ocr not in OCR_MODES:
        raise DocToolsError(f"--ocr must be one of: {', '.join(OCR_MODES)}")
    require_file(path, ".pdf")
    try:
        import pdfplumber
    except ImportError:
        raise DocToolsError("pdfplumber is needed for PDF to Word: pip install -e .[scans]") from None
    import pypdfium2 as pdfium

    reader = _open(path, password)
    total = len(reader.pages)
    wanted = parse_ranges(pages, total) if pages else list(range(1, total + 1))
    if not wanted:
        raise DocToolsError("No pages to convert")
    steps = len(wanted) + 1
    done = 0

    def step() -> None:
        nonlocal done
        done += 1
        if progress:
            progress(done, steps)

    try:
        plumber = pdfplumber.open(str(path), password=password or "")
    except Exception as error:
        raise DocToolsError(f"Could not read {path.name}: {error}") from None
    try:
        document = pdfium.PdfDocument(str(path), password=password or None)
    except pdfium.PdfiumError as error:
        plumber.close()
        raise DocToolsError(f"Could not open {path.name}: {error}") from None

    digital: dict[int, _Digital] = {}
    scanned: list[int] = []
    first_size: tuple[float, float] | None = None
    try:
        for number in wanted:
            page = plumber.pages[number - 1]
            if first_size is None:
                first_size = (float(page.width), float(page.height))
            pdf_page = document[number - 1]
            try:
                pictures = page_pictures(pdf_page, pdfium) if images else []
                if ocr == "always" or _scanned(page):
                    if ocr == "always" or page.images:
                        scanned.append(number)
                    step()
                    continue
                fonts = _font_flags(reader.pages[number - 1])
                # Text set sideways (or upside down) is read in its own direction: turn everything with it.
                turns = page_turns(page)
                width, height = float(page.width), float(page.height)

                def turn(box: Box) -> Box:
                    return rotate_box(box, turns, width, height)

                links = [(turn((l["x0"] - 1, l["top"] - 1, l["x1"] + 1, l["bottom"] + 1)), str(l["uri"]))
                         for l in page.hyperlinks if l.get("uri") and not str(l["uri"]).lower().startswith("javascript:")]
                every_char = _chars(page, fonts, links, turns)
                tables = ruled_tables(page, every_char) if not turns else []
                boxes = [box for box, _ in tables]
                chars = [c for c in every_char
                         if not any(b[0] <= (c.x0 + c.x1) / 2 <= b[2] and b[1] <= (c.top + c.bottom) / 2 <= b[3] for b in boxes)]
                rules = [turn((o["x0"], o["top"], o["x1"], o["bottom"])) for o in [*page.lines, *page.rects]]
                rules = [r for r in rules if r[3] - r[1] <= 1.5 and r[2] - r[0] > 2]
                lines = text_lines(chars, rules)
                for picture in pictures:
                    picture.box = turn(picture.box)
                if turns % 2:
                    width, height = height, width
                area = width * height
                kept = []
                for picture in pictures:
                    x0, top, x1, bottom = picture.box
                    covers = (x1 - x0) * (bottom - top) >= 0.6 * area
                    behind = any(x0 <= (c.x0 + c.x1) / 2 <= x1 and top <= c.top <= bottom for c in every_char)
                    if not (covers and behind):
                        kept.append(picture)
                digital[number] = _Digital(number, width, height, lines, tables, kept)
            finally:
                pdf_page.close()
                page.close()
            step()
    finally:
        document.close()
        plumber.close()

    # Running headers, footers, page numbers and repeated logos in the margins.
    remove_running_lines(list(digital.values()))
    if len(digital) >= 2:
        def key(picture: Picture, page: _Digital):
            x0, top, x1, bottom = picture.box
            if bottom > page.height * 0.15 and top < page.height * 0.85:
                return None
            return round(x0 / 4), round(top / 4), round((x1 - x0) / 4), round((bottom - top) / 4)

        counts = Counter(k for p in digital.values() for k in {key(pic, p) for pic in p.pictures} if k)
        needed = max(2, (len(digital) * 6 + 9) // 10)
        for page in digital.values():
            page.pictures = [pic for pic in page.pictures if counts.get(key(pic, page), 0) < needed]

    sized = [(l.size, len(l.text)) for p in digital.values() for l in p.lines]
    weights: Counter[float] = Counter()
    for size, count in sized:
        weights[round(size * 2) / 2] += count
    body = weights.most_common(1)[0][0] if weights else 11.0
    families = Counter(c.style.font for p in digital.values() for l in p.lines for w in l.chars for c in w
                       if c.style.font and abs(c.size - body) < 1)
    body_font = families.most_common(1)[0][0] if families else "Calibri"

    # Page size and margins from the first page.
    page_w, page_h = first_size or (612.0, 792.0)
    margins = (72.0, 72.0, 72.0, 72.0)
    first = digital.get(wanted[0])
    if first is not None:
        page_w, page_h = first.width, first.height  # as read (sideways text turned upright)
        boxes = [l.box for l in first.lines] + [b for b, _ in first.tables] + [p.box for p in first.pictures]
        if boxes:
            x0, top, x1, bottom = ox._union(boxes)
            left = min(max(x0, 18.0), 108.0)
            top_m = min(max(top, 18.0), 108.0)
            right = min(max(min(page_w - x1, left), 18.0), 108.0)
            bottom_m = min(max(min(page_h - bottom, top_m), 18.0), 108.0)
            margins = (top_m, right, bottom_m, left)
    usable_w = page_w - margins[1] - margins[3]
    usable_h = page_h - margins[0] - margins[2]

    all_lines = [l for p in digital.values() for l in p.lines]
    doc_left = min((l.box[0] for l in all_lines), default=72.0)
    # Centred and right-aligned text lines up with the margins, assumed even when the right edge is ragged.
    doc_frame = (doc_left, max(max((l.box[2] for l in all_lines), default=page_w - doc_left), page_w - doc_left))

    results: dict[int, PageResult] = {}
    for number, page in digital.items():
        lines = list(page.lines)
        for used, table in aligned_tables(lines, page.width):
            ids = {id(l) for l in used}
            lines = [l for l in lines if id(l) not in ids]
            box = ox._union(l.box for l in used)
            lines.append(TLine([], box, body, kind="table", payload=table))
        for box, table in page.tables:
            lines.append(TLine([], box, body, kind="table", payload=table))
        for picture in page.pictures:
            w, h = picture.box[2] - picture.box[0], picture.box[3] - picture.box[1]
            scale = min(1.0, usable_w / w, usable_h / h) if w > 0 and h > 0 else 1.0
            item = Item("figure", image=picture.data, extension=picture.extension, size=(w * scale, h * scale))
            lines.append(TLine([], picture.box, body, kind="figure", payload=item))
        frame = (min([doc_frame[0], *(l.box[0] for l in lines)]), max([doc_frame[1], *(l.box[2] for l in lines)]))
        ordered = order_lines(lines, page.width, frame)
        items = build_items(ordered, body)
        for (line, line_frame) in ordered:
            if line.kind == "figure":
                align = _alignment([line], line_frame)
                line.payload.align = align
        results[number] = PageResult(number, items)

    notes: list[str] = []
    if scanned:
        missing = None
        if ocr == "auto":
            try:
                _ocr.find_tesseract()
            except DocToolsError:
                missing = "Tesseract OCR is not installed"
        if ocr == "never" or missing:
            reason = missing or "it was not read with OCR"
            for number in scanned:
                results[number] = PageResult(number, [Item("note", [Run(
                    f"Page {number} is a scanned image and was left out ({reason}).")])], skipped=True)
            plural = "s" if len(scanned) > 1 else ""
            notes.append(f"Scanned page{plural} left out: {', '.join(map(str, scanned))}" + (f" ({missing})" if missing else ""))
        else:
            for number, items in _ocr_items(path, scanned, lang, password, images).items():
                results[number] = PageResult(number, items, ocr=True)
            for number in scanned:
                results.setdefault(number, PageResult(number, ocr=True))
    for number in wanted:
        results.setdefault(number, PageResult(number))
    ordered_pages = [results[n] for n in wanted]
    _number_titles(ordered_pages)
    step()
    return Conversion(path.stem, ordered_pages, (page_w, page_h), margins, body_font, body, notes)


# ---------------------------------------------------------------------------------------------
# Markdown and plain text
# ---------------------------------------------------------------------------------------------


def _md_escape(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<>|])", r"\\\1", text)


def _wrap(text: str, before: str, after: str) -> str:
    """Put markers round the text, keeping its outer spaces outside them."""
    core = text.strip()
    if not core:
        return text
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()):]
    return f"{lead}{before}{core}{after}{trail}"


def md_inline(runs: list[Run], heading: bool = False) -> str:
    out = ""
    index = 0
    while index < len(runs):
        link = runs[index].style.link
        group = []
        while index < len(runs) and runs[index].style.link == link:
            group.append(runs[index])
            index += 1
        inner = ""
        pieces: list[tuple[str, tuple]] = []
        for run in group:
            style = run.style
            key = (style.bold and not heading, style.italic, style.vert)
            if pieces and pieces[-1][1] == key:
                pieces[-1] = (pieces[-1][0] + run.text, key)
            else:
                pieces.append((run.text, key))
        for number, (text, (bold, italic, vert)) in enumerate(pieces):
            piece = _md_escape(text)
            if vert:
                tag = "sup" if vert == "superscript" else "sub"
                piece = _wrap(piece, f"<{tag}>", f"</{tag}>")
            if italic:
                following = pieces[number + 1][0][:1] if number + 1 < len(pieces) else ""
                preceding = (inner or out)[-1:]
                mark = "*" if following.isalnum() or preceding.isalnum() else "_"
                piece = _wrap(piece, mark, mark)
            if bold:
                piece = _wrap(piece, "**", "**")
            inner += piece
        if link:
            inner = _wrap(inner, "[", f"]({link.replace(' ', '%20').replace(')', '%29')})")
        out += inner
    out = " ".join(out.split()) if "\n" not in out else out
    return "\\" + out if ox._MD_LEADING.match(out) else out


def _md_table(item: Item) -> str:
    rows = []
    for row in item.rows or []:
        cells = []
        for cell in row:
            text = "" if cell.merged else md_inline(cell.runs).replace("\n", " ")
            cells.append(text)
            cells.extend([""] * (cell.colspan - 1))
        rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def _items_text(items: list[Item], markdown: bool) -> str:
    out = ""
    previous: Item | None = None
    for item in items:
        if item.type == "figure":
            if not markdown or not item.file:
                continue
            piece = f"![Image]({item.file})"
        elif item.type == "table":
            if markdown:
                piece = _md_table(item)
            else:
                piece = "\n".join("\t".join(c.text for c in row) for row in item.rows or [])
        elif item.type == "heading":
            text = md_inline(item.runs, heading=True) if markdown else item.text
            piece = f"{'#' * min(6, (item.level or 0) + 1)} {text}" if markdown else text
        elif item.type == "list":
            text = md_inline(item.runs) if markdown else item.text
            marker = f"{item.number or 1}." if item.ordered else "-"
            piece = f"{'    ' * item.depth if markdown else '  ' * item.depth}{marker} {text}"
        elif item.type == "note":
            piece = f"_{_md_escape(item.text)}_" if markdown else item.text
        else:
            piece = md_inline(item.runs) if markdown else item.text
        if not piece:
            continue
        if out:
            same_list = (item.type == "list" and previous is not None and previous.type == "list"
                         and (item.ordered == previous.ordered or item.depth > 0 or previous.depth > 0))
            out += "\n" if same_list else "\n\n"
        out += piece
        previous = item
    return out


def name_figures(conversion: Conversion, stem: str) -> list[tuple[str, bytes]]:
    files = []
    for page in conversion.pages:
        for item in page.items:
            if item.type == "figure" and item.image:
                item.file = f"{stem}-img{len(files) + 1}.{'jpg' if item.extension == 'jpeg' else item.extension}"
                files.append((item.file, item.image))
    return files


def to_markdown(conversion: Conversion, page_breaks: bool = True, stem: str | None = None) -> str:
    name_figures(conversion, stem or conversion.name)
    parts = [_items_text(page.items, True) for page in conversion.pages]
    separator = "\n\n---\n\n" if page_breaks else "\n\n"
    return separator.join(p for p in parts if p).strip() + "\n"


def to_text(conversion: Conversion) -> str:
    parts = [_items_text(page.items, False) for page in conversion.pages]
    return "\n\n".join(p for p in parts if p).strip() + "\n"


def _runs_json(runs: list[Run]) -> list[dict]:
    out = []
    for run in runs:
        item: dict = {"text": run.text}
        style = run.style
        for key, on in (("b", style.bold), ("i", style.italic), ("u", style.underline)):
            if on:
                item[key] = True
        if style.link:
            item["link"] = style.link
        if style.vert:
            item["vert"] = "sup" if style.vert == "superscript" else "sub"
        if style.color:
            item["color"] = style.color
        out.append(item)
    return out


def to_json(conversion: Conversion) -> list[dict]:
    """The blocks of every page for the web preview (figures as placeholders, no image data)."""
    pages = []
    for page in conversion.pages:
        blocks = []
        for item in page.items:
            block: dict = {"type": item.type}
            if item.type == "heading":
                block["level"] = item.level
            if item.type == "list":
                block.update(ordered=item.ordered, number=item.number, depth=item.depth)
            if item.align:
                block["align"] = item.align
            if item.type == "table":
                block["rows"] = [[{"runs": _runs_json(c.runs), "colspan": c.colspan, "merged": c.merged} for c in row]
                                 for row in item.rows or []]
                block["ruled"] = item.ruled
            elif item.type == "figure":
                block["file"] = item.file
                block["size"] = [round(v) for v in item.size]
            else:
                block["runs"] = _runs_json(item.runs)
            blocks.append(block)
        pages.append({"page": page.number, "ocr": page.ocr, "skipped": page.skipped, "blocks": blocks})
    return pages


# ---------------------------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------------------------


def _twips(points: float) -> int:
    return round(points * 20)


def _run_xml(run: Run, font: str, size: float, heading: bool) -> str:
    style = run.style
    rpr = []
    if style.link:
        rpr.append('<w:rStyle w:val="Hyperlink"/>')
    if style.font and (heading or style.font != font):
        name = dx.xml_text(style.font)
        rpr.append(f'<w:rFonts w:ascii="{name}" w:hAnsi="{name}" w:cs="{name}"/>')
    if style.bold:
        rpr.append("<w:b/><w:bCs/>")
    elif heading:
        rpr.append('<w:b w:val="0"/><w:bCs w:val="0"/>')
    if style.italic:
        rpr.append("<w:i/><w:iCs/>")
    if style.color:
        rpr.append(f'<w:color w:val="{style.color}"/>')
    if style.size and (heading or abs(style.size - size) >= 0.5):
        half = round(style.size * 2)
        rpr.append(f'<w:sz w:val="{half}"/><w:szCs w:val="{half}"/>')
    if style.underline and not style.link:
        rpr.append('<w:u w:val="single"/>')
    if style.vert:
        rpr.append(f'<w:vertAlign w:val="{style.vert}"/>')
    props = f"<w:rPr>{''.join(rpr)}</w:rPr>" if rpr else ""
    return f'<w:r>{props}<w:t xml:space="preserve">{dx.xml_text(run.text)}</w:t></w:r>'


def _runs_xml(package: dx.Package, runs: list[Run], font: str, size: float, heading: bool = False) -> str:
    out = []
    index = 0
    while index < len(runs):
        link = runs[index].style.link
        group = []
        while index < len(runs) and runs[index].style.link == link:
            group.append(runs[index])
            index += 1
        inner = "".join(_run_xml(r, font, size, heading) for r in group if r.text)
        if link and inner:
            out.append(f'<w:hyperlink r:id="{package.hyperlink(link)}" w:history="1">{inner}</w:hyperlink>')
        else:
            out.append(inner)
    return "".join(out)


_JC = {"center": "center", "right": "right"}


def _table_xml(package: dx.Package, item: Item, usable: float, font: str, size: float) -> str:
    widths = item.widths or [usable / max(1, len(item.rows[0]))]
    total = sum(widths)
    scale = min(1.0, usable / total) if total else 1.0
    grid = [max(240, _twips(w * scale)) for w in widths]
    line = '<w:{side} w:val="single" w:sz="4" w:space="0" w:color="auto"/>' if item.ruled else '<w:{side} w:val="nil"/>'
    borders = "".join(line.format(side=s) for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    out = [
        "<w:tbl><w:tblPr>"
        f'<w:tblW w:w="{sum(grid)}" w:type="dxa"/><w:tblBorders>{borders}</w:tblBorders><w:tblLayout w:type="fixed"/>'
        '<w:tblCellMar><w:left w:w="80" w:type="dxa"/><w:right w:w="80" w:type="dxa"/></w:tblCellMar>'
        '<w:tblLook w:val="04A0" w:firstRow="1" w:lastRow="0" w:firstColumn="1" w:lastColumn="0" w:noHBand="0" w:noVBand="1"/>'
        "</w:tblPr><w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in grid) + "</w:tblGrid>"
    ]
    for r, row in enumerate(item.rows or []):
        letters = [run for cell in row for run in cell.runs if run.text.strip()]
        header = r == 0 and len(item.rows) > 1 and letters and all(run.style.bold for run in letters)
        out.append("<w:tr>" + ("<w:trPr><w:tblHeader/></w:trPr>" if header else ""))
        column = 0
        for cell in row:
            span = max(1, min(cell.colspan, len(grid) - column))
            width = sum(grid[column:column + span])
            tcpr = f'<w:tcW w:w="{width}" w:type="dxa"/>'
            if span > 1:
                tcpr += f'<w:gridSpan w:val="{span}"/>'
            if cell.merged:
                tcpr += "<w:vMerge/>"
            elif cell.rowspan > 1:
                tcpr += '<w:vMerge w:val="restart"/>'
            ppr = '<w:pStyle w:val="TableText"/>' + (f'<w:jc w:val="{_JC[cell.align]}"/>' if cell.align in _JC else "")
            runs = "" if cell.merged else _runs_xml(package, cell.runs, font, size)
            out.append(f"<w:tc><w:tcPr>{tcpr}</w:tcPr><w:p><w:pPr>{ppr}</w:pPr>{runs}</w:p></w:tc>")
            column += span
        while column < len(grid):  # rows shorter than the grid
            out.append(f'<w:tc><w:tcPr><w:tcW w:w="{grid[column]}" w:type="dxa"/></w:tcPr><w:p/></w:tc>')
            column += 1
        out.append("</w:tr>")
    out.append("</w:tbl>")
    return "".join(out)


def to_docx(conversion: Conversion, output, page_breaks: bool = True) -> None:
    """Write the conversion as a .docx; `output` is a path or a binary file."""
    package = dx.Package()
    body = package.body
    font, size = conversion.body_font, usual_size(conversion.body_size)
    page_w, page_h = conversion.page_size
    top, right, bottom, left = conversion.margins
    usable = page_w - left - right
    for index, page in enumerate(conversion.pages):
        if index and page_breaks:
            body.append(dx.PAGE_BREAK)
        numbers: dict[int, int] = {}  # list depth -> numId of the numbered list running there
        for item in page.items:
            if item.type != "list":
                numbers = {}
            if item.type == "heading":
                style = "Title" if item.level == 0 else f"Heading{min(3, item.level or 1)}"
                jc = f'<w:jc w:val="{_JC[item.align]}"/>' if item.align in _JC else ""
                body.append(f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{jc}</w:pPr>'
                            f"{_runs_xml(package, item.runs, font, size, heading=True)}</w:p>")
            elif item.type == "list":
                for depth in [d for d in numbers if d > item.depth]:
                    del numbers[depth]
                if item.ordered:
                    if item.depth not in numbers:
                        numbers[item.depth] = package.restart_numbering(item.number or 1, item.depth)
                    num_id, style = numbers[item.depth], "ListNumber"
                else:
                    numbers.pop(item.depth, None)
                    num_id, style = 1, "ListBullet"
                ind = f'<w:ind w:left="{720 * (item.depth + 1)}" w:hanging="360"/>' if item.depth else ""
                body.append(f'<w:p><w:pPr><w:pStyle w:val="{style}"/><w:numPr><w:ilvl w:val="{item.depth}"/>'
                            f'<w:numId w:val="{num_id}"/></w:numPr>{ind}</w:pPr>'
                            f"{_runs_xml(package, item.runs, font, size)}</w:p>")
            elif item.type == "table":
                body.append(_table_xml(package, item, usable, font, size))
                # A small empty paragraph keeps the next block (or table) from touching the table.
                body.append('<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="160" w:lineRule="exact"/></w:pPr></w:p>')
            elif item.type == "figure" and item.image:
                w, h = item.size
                if w <= 0 or h <= 0:
                    px_w, px_h = dx.image_size(item.image)
                    w, h = px_w * 72 / 150, px_h * 72 / 150
                scale = min(1.0, usable / w) if w > 0 else 1.0
                cx, cy = round(w * scale * dx.EMU_PER_POINT), round(h * scale * dx.EMU_PER_POINT)
                jc = f'<w:pPr><w:jc w:val="{_JC[item.align]}"/></w:pPr>' if item.align in _JC else ""
                picture = package.picture(item.image, item.extension, f"Image {package.drawings + 1}", cx, cy)
                body.append(f"<w:p>{jc}{picture}</w:p>")
            elif item.type == "note":
                body.append(f'<w:p><w:pPr><w:pStyle w:val="Caption"/></w:pPr>{_runs_xml(package, item.runs, font, size)}</w:p>')
            elif item.runs:
                jc = f'<w:pPr><w:jc w:val="{_JC[item.align]}"/></w:pPr>' if item.align in _JC else ""
                body.append(f"<w:p>{jc}{_runs_xml(package, item.runs, font, size)}</w:p>")
    margins = tuple(_twips(v) for v in (top, right, bottom, left))
    section = dx.section(_twips(page_w), _twips(page_h), margins)
    package.save(output, conversion.title, dx.styles(font, round(size * 2)), section)


def write(conversion: Conversion, output: Path, fmt: str, page_breaks: bool = True, bundle: bool = False) -> list[Path]:
    """Write the conversion as `fmt` (docx or md) to `output`; returns the files written.

    Markdown pictures go next to the .md, or into the .zip with it (`output` ending in .zip, or
    `bundle` and there are pictures: then the .md name becomes .zip).
    """
    import zipfile

    if fmt not in FORMATS:
        raise DocToolsError(f"Unknown format '{fmt}' (choose from {', '.join(FORMATS)})")
    output.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "docx":
        to_docx(conversion, output, page_breaks)
        return [output]
    stem = output.stem
    markdown = to_markdown(conversion, page_breaks, stem)
    files = name_figures(conversion, stem)
    if bundle and files:
        output = output.with_suffix(".zip")
    if output.suffix.lower() == ".zip":
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{stem}.md", markdown)
            for name, data in files:
                archive.writestr(name, data)
        return [output]
    output.write_text(markdown, encoding="utf-8")
    written = [output]
    for name, data in files:
        target = output.with_name(name)
        target.write_bytes(data)
        written.append(target)
    return written
