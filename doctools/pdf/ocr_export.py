"""Turn scanned PDFs and images of pages into Word, Markdown, plain text or JSON.

Tesseract's TSV output gives every word with its box and confidence. From that the page structure is
rebuilt: reading order (columns), paragraphs, de-hyphenated line ends, headings (from text size
relative to the page's body text), bullet and numbered lists, pictures, and running headers and page
numbers are removed. PDF pages that already have a real text layer are read directly, without OCR.
"""

import io
import json
import os
import re
import statistics
import tempfile
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

from doctools.common import parse_ranges
from doctools.errors import DocToolsError
from doctools.pdf import ocr as _ocr

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
FORMATS = ("docx", "md", "txt", "json")
IMAGE_MODES = ("none", "figures", "pages")
SUFFIX_FORMATS = {".docx": "docx", ".md": "md", ".markdown": "md", ".txt": "txt", ".json": "json", ".zip": "md"}

# Words Tesseract is less sure of than this are flagged in the JSON preview.
LOW_CONFIDENCE = 60

Box = tuple[float, float, float, float]  # x0, y0, x1, y1 in page-image pixels, origin top left
Progress = Callable[[int, int], None] | None


@dataclass
class Word:
    text: str
    conf: float | None  # None for words from a PDF text layer
    box: Box


@dataclass
class Line:
    words: list[Word]
    box: Box
    size: float  # estimated font size (em) in pixels
    key: tuple[int, int] | None = None  # Tesseract (block, paragraph); None for text layers

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


@dataclass
class Block:
    type: str  # heading | paragraph | list | figure
    words: list[tuple[str, float | None]] = field(default_factory=list)
    box: Box = (0, 0, 0, 0)
    level: int | None = None  # headings: 0 = title, 1, 2
    ordered: bool = False  # list items
    number: int | None = None  # numbered list items
    image: bytes | None = None  # figures: PNG bytes
    file: str | None = None  # figures: file name when saved next to Markdown

    @property
    def text(self) -> str:
        return " ".join(text for text, _ in self.words)


@dataclass
class Page:
    number: int
    ocr: bool
    width: int
    height: int
    dpi: float
    lines: list[Line] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    image: bytes | None = None  # JPEG of the whole page (images="pages")
    figure_boxes: list[Box] = field(default_factory=list)

    @property
    def word_count(self) -> int:
        return sum(len(b.words) for b in self.blocks)

    @property
    def confidence(self) -> float | None:
        confs = [c for b in self.blocks for _, c in b.words if c is not None]
        return statistics.fmean(confs) if confs else None


@dataclass
class Document:
    name: str
    pages: list[Page]

    @property
    def title(self) -> str:
        for page in self.pages:
            for block in page.blocks:
                if block.type == "heading" and block.text:
                    return block.text
        return self.name

    @property
    def words(self) -> int:
        return sum(p.word_count for p in self.pages)

    @property
    def ocr_pages(self) -> list[int]:
        return [p.number for p in self.pages if p.ocr]

    @property
    def confidence(self) -> float | None:
        confs = [c for p in self.pages for b in p.blocks for _, c in b.words if c is not None]
        return statistics.fmean(confs) if confs else None

    def summary(self) -> str:
        count = len(self.pages)
        parts = [f"{count} page{'' if count == 1 else 's'}", f"OCR on {len(self.ocr_pages)}", f"{self.words:,} words"]
        if self.confidence is not None:
            parts.append(f"mean confidence {round(self.confidence)}%")
        return "; ".join(parts)


# ---------------------------------------------------------------------------------------------
# Reading pages
# ---------------------------------------------------------------------------------------------

_DESCENDERS = set("gjpqy,;")
_X_HEIGHT_ONLY = set("acemnorsuvwxz.:-~=+*·")


def _em(word: Word) -> float:
    """Font size implied by a word's box height, allowing for ascenders and descenders."""
    height = word.box[3] - word.box[1]
    if word.conf is None:
        return height  # text layers give font-sized boxes already
    chars = set(word.text)
    descends = bool(chars & _DESCENDERS)
    ascends = any(c not in _X_HEIGHT_ONLY and c not in _DESCENDERS for c in chars)
    factor = 0.93 if ascends and descends else 0.73 if ascends or descends else 0.53
    return height / factor


def _union(boxes: Iterable[Box]) -> Box:
    boxes = list(boxes)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _make_line(words: list[Word], key=None, box: Box | None = None) -> Line:
    sizes = [_em(w) for w in words if sum(ch.isalnum() for ch in w.text) >= 2] or [_em(w) for w in words]
    return Line(words, box or _union(w.box for w in words), statistics.median(sizes), key)


def parse_tsv(tsv: str) -> tuple[list[Line], list[Box]]:
    """Lines (in Tesseract's order) and the boxes of blocks Tesseract saw as pictures."""
    line_boxes: dict[tuple, Box] = {}
    block_boxes: dict[int, Box] = {}
    words: dict[tuple, list[Word]] = {}
    blank_blocks: dict[int, bool] = {}
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12:
            continue
        try:
            level, block, par, line = int(cols[0]), int(cols[2]), int(cols[3]), int(cols[4])
            left, top, width, height, conf = int(cols[6]), int(cols[7]), int(cols[8]), int(cols[9]), float(cols[10])
        except ValueError:
            continue
        box = (left, top, left + width, top + height)
        if level == 2:
            block_boxes[block] = box
        elif level == 4:
            line_boxes[(block, par, line)] = box
        elif level == 5:
            text = cols[11].strip()
            blank_blocks.setdefault(block, True)
            if not text or conf < 0:
                continue
            blank_blocks[block] = False
            words.setdefault((block, par, line), []).append(Word(text, conf, box))
    lines = [_make_line(ws, key[:2], line_boxes.get(key)) for key, ws in words.items()]
    pictures = [block_boxes[b] for b, blank in blank_blocks.items() if blank and b in block_boxes]
    return lines, pictures


def _ocr_page(tesseract: str, image: Path, lang: str, dpi: float) -> tuple[list[Line], list[Box]]:
    result = _ocr._run(
        [tesseract, str(image), "stdout", "-l", lang, "--dpi", str(round(dpi)), "--psm", "3", "tsv"], threads=1
    )
    if result.returncode:
        detail = result.stderr.strip().splitlines()[-1:] or ["no output"]
        raise DocToolsError(f"Tesseract failed on page {image.stem}: {detail[0]}")
    return parse_tsv(result.stdout)


def _layer_lines(page, scale: float) -> list[Line]:
    """Words and lines from a PDF page's own text layer, in rendered-pixel coordinates."""
    left, bottom, right, top = page.get_cropbox()
    width, height = right - left, top - bottom
    rotation = page.get_rotation() % 360

    def to_pixels(x: float, y: float) -> tuple[float, float]:
        x, y = x - left, y - bottom
        if rotation == 90:
            u, v = y, x
        elif rotation == 180:
            u, v = width - x, y
        elif rotation == 270:
            u, v = height - y, width - x
        else:
            u, v = x, height - y
        return u * scale, v * scale

    textpage = page.get_textpage()
    try:
        count = textpage.count_chars()
        text = textpage.get_text_range(0, count)
        if len(text) != count:
            text = "".join(textpage.get_text_range(i, 1) or " " for i in range(count))
        lines: list[list[Word]] = [[]]
        chars: list[tuple[str, Box]] = []

        def end_word() -> None:
            if chars:
                lines[-1].append(Word("".join(c for c, _ in chars), None, _union(b for _, b in chars)))
                chars.clear()

        for index, char in enumerate(text):
            if char in "\r\n":
                end_word()
                if lines[-1]:
                    lines.append([])
                continue
            if char.isspace() or char == "\x00":
                end_word()
                continue
            x0, y0, x1, y1 = textpage.get_charbox(index, loose=True)
            (u0, v0), (u1, v1) = to_pixels(x0, y0), to_pixels(x1, y1)
            box = (min(u0, u1), min(v0, v1), max(u0, u1), max(v0, v1))
            if chars:
                size = max(box[3] - box[1], 1)
                last = chars[-1][1]
                if abs((box[1] + box[3]) / 2 - (last[1] + last[3]) / 2) > size * 0.6 or box[0] - last[2] > size * 0.25:
                    end_word()
            chars.append((char, box))
        end_word()
    finally:
        textpage.close()

    result: list[Line] = []
    for words in lines:
        # pdfium sometimes runs side-by-side columns together, or several baselines into one line.
        current: list[Word] = []
        for word in words:
            if current:
                last = current[-1]
                size = max(statistics.median(w.box[3] - w.box[1] for w in current), 1)
                if (abs((word.box[1] + word.box[3]) / 2 - (last.box[1] + last.box[3]) / 2) > size * 0.6
                        or word.box[0] - last.box[2] > size * 2.5 or word.box[2] < last.box[0]):
                    result.append(_make_line(current))
                    current = []
            current.append(word)
        if current:
            result.append(_make_line(current))
    return result


# ---------------------------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------------------------


def _order_lines(lines: list[Line], width: float) -> list[Line]:
    """Reading order by recursive cuts: columns side by side are read one after the other."""
    if len(lines) <= 1:
        return list(lines)
    body = statistics.median(line.size for line in lines)
    min_gap = max(body * 1.2, width * 0.015)
    min_side = body * 3

    def order(group: list[Line]) -> list[Line]:
        if len(group) <= 1:
            return group
        # Vertical cut: a band of x that no line crosses, with enough on both sides.
        spans = sorted((line.box[0], line.box[2]) for line in group)
        merged: list[list[float]] = []
        for x0, x1 in spans:
            if merged and x0 <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], x1)
            else:
                merged.append([x0, x1])
        best = None
        for (a0, a1), (b0, b1) in zip(merged, merged[1:]):
            gap = b0 - a1
            if gap >= min_gap and (best is None or gap > best[0]):
                left_width, right_width = a1 - merged[0][0], merged[-1][1] - b0
                if left_width >= min_side and right_width >= min_side:
                    best = (gap, (a1 + b0) / 2)
        if best:
            cut = best[1]
            return order([l for l in group if l.box[2] <= cut]) + order([l for l in group if l.box[2] > cut])
        # Horizontal cut at the topmost gap between lines.
        ordered = sorted(group, key=lambda l: (l.box[1], l.box[0]))
        bottom = ordered[0].box[3]
        for index in range(1, len(ordered)):
            line = ordered[index]
            overlap = bottom - line.box[1]
            if overlap <= 0.25 * min(line.box[3] - line.box[1], ordered[index - 1].box[3] - ordered[index - 1].box[1]):
                return order(ordered[:index]) + order(ordered[index:])
            bottom = max(bottom, line.box[3])
        return ordered

    return order(list(lines))


_BULLET_CHARS = set("•·●▪■◦○□‣⁃∙➢–—-*+»>→")
# What Tesseract often reads a small round bullet as.
_BULLET_LOOKALIKES = set("eo0O°©®¢«»*·.,:;'`‘’“”§#@&€")
_NUMBERED = re.compile(r"^\(?(\d{1,3})[.)](\S*)$")
_PAGE_NUMBER = re.compile(r"^(page\s*)?[-–—]?\s*\d{1,4}\s*[-–—]?(\s*(of|/)\s*\d{1,4})?$", re.I)


def _list_marker(line: Line) -> tuple[bool, int | None, list[Word]] | None:
    """(ordered, number, remaining words) when the line starts a list item."""
    first = line.words[0]
    rest = line.words[1:]
    line_height = line.box[3] - line.box[1]
    if len(first.text) == 1 and rest:
        if first.text in _BULLET_CHARS and first.text not in "-*+>" or first.text in "-*+" and first.conf is None:
            return False, None, rest
        # A small mark sitting in the middle of the line: a bullet whatever Tesseract made of it.
        mark_height = first.box[3] - first.box[1]
        small = mark_height <= 0.5 * line_height and first.box[2] - first.box[0] <= line.size * 0.6
        if small and (first.text in _BULLET_LOOKALIKES or first.text in _BULLET_CHARS):
            centre = (first.box[1] + first.box[3]) / 2
            if line.box[1] + 0.2 * line_height <= centre <= line.box[3] - 0.15 * line_height:
                return False, None, rest
    match = _NUMBERED.match(first.text)
    if match and (rest or match.group(2)):
        if match.group(2):  # "1.Open" read as one word
            rest = [Word(match.group(2), first.conf, first.box), *rest]
        return True, int(match.group(1)), rest
    return None


def _is_garbage(word: Word) -> bool:
    text = word.text
    return word.conf is not None and (
        (len(text) == 1 and not text.isalnum() and word.conf < 50)
        or (len(text) <= 2 and word.conf < 25)
        or (not any(c.isalnum() for c in text) and word.conf < 30)
    )


def _clean(lines: list[Line]) -> list[Line]:
    """Drop isolated low-confidence specks, keeping list markers for later."""
    kept = []
    for line in lines:
        marker = _list_marker(line)
        words = line.words if marker is None else [line.words[0], *[w for w in line.words[1:] if not _is_garbage(w)]]
        if marker is None:
            words = [w for w in words if not _is_garbage(w)]
        if not words or not any(any(c.isalnum() for c in w.text) for w in words):
            continue
        if len(words) != len(line.words):
            line = Line(words, _union(w.box for w in words), line.size, line.key)
        kept.append(line)
    return kept


def _normalise(text: str) -> str:
    return re.sub(r"\d+", "#", text.lower()).strip()


def remove_running_lines(pages: list[Page]) -> None:
    """Drop page numbers and headers or footers repeated on most pages."""
    def margin_lines(page: Page) -> list[Line]:
        return [l for l in page.lines if l.box[3] <= page.height * 0.1 or l.box[1] >= page.height * 0.9]

    counts: Counter[str] = Counter()
    for page in pages:
        counts.update({_normalise(l.text) for l in margin_lines(page)})
    needed = max(2, (len(pages) * 6 + 9) // 10)  # 60% of pages, at least two
    for page in pages:
        drop = {
            id(l) for l in margin_lines(page)
            if _PAGE_NUMBER.match(l.text.strip()) or (len(pages) >= 2 and counts[_normalise(l.text)] >= needed)
        }
        page.lines = [l for l in page.lines if id(l) not in drop]


def _heading_like(text: str, words: int) -> bool:
    return 0 < words <= 15 and any(c.isalpha() for c in text) and not text.endswith((",", ";"))


def _join(tokens: list[tuple[str, float | None]], words: list[Word]) -> None:
    """Append a line's words, joining a word hyphenated across the line break."""
    if not words:
        return
    if tokens:
        last, conf = tokens[-1]
        first = words[0]
        if (len(last) > 2 and last[-1] in "-­¬" and last[-2].isalpha() and first.text[:1].islower()):
            confs = [c for c in (conf, first.conf) if c is not None]
            tokens[-1] = (last[:-1] + first.text, min(confs) if confs else None)
            words = words[1:]
    tokens.extend((w.text, w.conf) for w in words)


def build_blocks(page: Page, body: float) -> list[Block]:
    """Headings, paragraphs and list items from a page's ordered lines."""
    blocks: list[Block] = []
    previous: Line | None = None
    block_lines: list[Line] = []
    indent = 0.0  # list items: x where the item's text starts

    def finish() -> None:
        if blocks and block_lines:
            blocks[-1].box = _union(l.box for l in block_lines)

    for line in page.lines:
        ratio = line.size / body if body else 1.0
        level = 0 if ratio >= 1.8 else 1 if ratio >= 1.35 else 2 if ratio >= 1.15 else None
        marker = _list_marker(line)
        gap = line.box[1] - previous.box[3] if previous else 0.0
        size = max(line.size, previous.size if previous else 0)
        close = previous is not None and -size < gap <= size * 0.9 and abs(line.size - previous.size) <= body * 0.25
        current = blocks[-1] if blocks and block_lines else None

        if level is not None and marker is None and _heading_like(line.text, len(line.words)):
            if (current and current.type == "heading" and current.level == level and close
                    and len(block_lines) < 3 and not current.text.endswith(".")):
                _join(current.words, line.words)  # a heading wrapped onto the next line
                block_lines.append(line)
            else:
                finish()
                blocks.append(Block("heading", level=level))
                _join(blocks[-1].words, line.words)
                block_lines = [line]
        elif marker is not None:
            ordered, number, rest = marker
            finish()
            blocks.append(Block("list", ordered=ordered, number=number))
            _join(blocks[-1].words, rest)
            block_lines = [line]
            indent = rest[0].box[0] if rest else line.box[0]
        else:
            continues = False
            if current and close and current.type in ("paragraph", "list"):
                same_paragraph = line.key is None or previous is None or previous.key is None or line.key == previous.key
                if current.type == "list":
                    continues = line.box[0] >= indent - line.size * 0.5 and (same_paragraph or line.key is None)
                else:
                    right = max(l.box[2] for l in block_lines)
                    ended = previous.text.endswith((".", "!", "?", ":")) and previous.box[2] < right - (right - previous.box[0]) * 0.2
                    continues = same_paragraph and not (len(block_lines) > 1 and ended)
            if continues:
                _join(current.words, line.words)
                block_lines.append(line)
            else:
                finish()
                blocks.append(Block("paragraph"))
                _join(blocks[-1].words, line.words)
                block_lines = [line]
        previous = line
    finish()
    return [b for b in blocks if b.words]


def _number_titles(pages: list[Page]) -> None:
    """Only the first title-sized heading is the document title; later ones become level 1."""
    seen = False
    for page in pages:
        for block in page.blocks:
            if block.type == "heading" and block.level == 0:
                if seen:
                    block.level = 1
                seen = True


# ---------------------------------------------------------------------------------------------
# Pictures
# ---------------------------------------------------------------------------------------------


def find_figures(image, lines: list[Line], hints: list[Box], dpi: float) -> list[Box]:
    """Regions with ink but no words (photos, drawings), plus picture blocks Tesseract reported."""
    import numpy as np

    width, height = image.size
    cell = max(4, round(dpi / 30))
    cols, rows = max(1, width // cell), max(1, height // cell)
    gray = np.asarray(image.convert("L").resize((cols, rows), resample=3), dtype=np.uint8)  # 3 = BOX
    ink = gray < 230
    for line in lines:
        pad = line.size * 0.3
        x0, y0 = int((line.box[0] - pad) // cell), int((line.box[1] - pad) // cell)
        x1, y1 = int((line.box[2] + pad) // cell) + 1, int((line.box[3] + pad) // cell) + 1
        ink[max(0, y0):y1, max(0, x0):x1] = False
    # Join parts of the same picture that are a little apart.
    grown = ink.copy()
    for dy in (-2, -1, 0, 1, 2):
        for dx in (-2, -1, 0, 1, 2):
            grown |= np.roll(np.roll(ink, dy, axis=0), dx, axis=1)
    seen = np.zeros_like(grown)
    found: list[Box] = []
    for start_y, start_x in zip(*np.nonzero(grown)):
        if seen[start_y, start_x]:
            continue
        stack = [(start_y, start_x)]
        seen[start_y, start_x] = True
        y_min = y_max = start_y
        x_min = x_max = start_x
        while stack:
            y, x = stack.pop()
            y_min, y_max, x_min, x_max = min(y_min, y), max(y_max, y), min(x_min, x), max(x_max, x)
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < rows and 0 <= nx < cols and grown[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    stack.append((ny, nx))
        found.append((x_min * cell, y_min * cell, (x_max + 1) * cell, (y_max + 1) * cell))

    def keep(box: Box) -> bool:
        w, h = box[2] - box[0], box[3] - box[1]
        if w < width * 0.06 or h < height * 0.04 or w * h < width * height * 0.008:
            return False
        if w * h > width * height * 0.85:
            return False  # the background around a photographed page, not a picture on it
        touches = box[0] <= cell or box[1] <= cell or box[2] >= width - cell or box[3] >= height - cell
        return not (touches and min(w / width, h / height) < 0.1)  # scanner edges and shadows

    boxes = [b for b in [*found, *hints] if keep(b)]
    # Merge overlapping regions.
    merged: list[Box] = []
    for box in sorted(boxes, key=lambda b: (b[1], b[0])):
        for index, other in enumerate(merged):
            if box[0] < other[2] and other[0] < box[2] and box[1] < other[3] and other[1] < box[3]:
                merged[index] = _union([box, other])
                break
        else:
            merged.append(box)
    return [(max(0, b[0]), max(0, b[1]), min(width, b[2]), min(height, b[3])) for b in merged]


def _mostly_inside(box: Box, outer: Box, share: float = 0.8) -> bool:
    w = max(0.0, min(box[2], outer[2]) - max(box[0], outer[0]))
    h = max(0.0, min(box[3], outer[3]) - max(box[1], outer[1]))
    area = max(1e-9, (box[2] - box[0]) * (box[3] - box[1]))
    return w * h / area >= share


def _place_figures(blocks: list[Block], figures: list[Block]) -> list[Block]:
    """Put each figure before the first block below it that shares its column."""
    out = list(blocks)
    for figure in sorted(figures, key=lambda f: f.box[1]):
        fx0, fy0, fx1, _ = figure.box
        index = next(
            (i for i, b in enumerate(out) if b.type != "figure" and b.box[1] >= fy0 and b.box[0] < fx1 and fx0 < b.box[2]),
            None,
        )
        if index is None:
            index = next((i for i, b in enumerate(out) if b.box[1] >= fy0), len(out))
        out.insert(index, figure)
    return out


# ---------------------------------------------------------------------------------------------
# Reading the inputs
# ---------------------------------------------------------------------------------------------


@dataclass
class _Source:
    number: int
    image: Path | None = None  # rendered or loaded page image (PNG)
    dpi: float = 300
    width: int = 0
    height: int = 0
    lines: list[Line] | None = None  # text layer, when the page has one


def classify_inputs(paths: list[Path]) -> str:
    """'pdf' or 'images'; raises for anything else."""
    if not paths:
        raise DocToolsError("Give a PDF or one or more images")
    for path in paths:
        if not path.is_file():
            raise DocToolsError(f"File not found: {path}")
    kinds = set()
    for path in paths:
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            kinds.add("pdf")
        elif suffix in IMAGE_SUFFIXES:
            kinds.add("images")
        else:
            raise DocToolsError(f"{path.name} is not a PDF or a supported image (PNG, JPEG, TIFF, BMP, WebP)")
    if "pdf" in kinds and (len(paths) > 1 or "images" in kinds):
        raise DocToolsError("Give one PDF, or one or more images (not both)")
    return kinds.pop()


def _has_layer(page, pdfium) -> bool:
    textpage = page.get_textpage()
    try:
        chars = len(textpage.get_text_range().strip())
    finally:
        textpage.close()
    has_image = next(iter(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])), None)
    return chars >= _ocr._HAS_TEXT or bool(chars and has_image is None)


def _pdf_sources(path: Path, pages: str | None, password: str | None, dpi: int, force_ocr: bool,
                 render_all: bool, color: bool, work: Path) -> list[_Source]:
    import pypdfium2 as pdfium
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and reader.decrypt(password or "") == 0:
            raise DocToolsError(
                f"{path.name} is password protected; pass --password" if not password else f"Wrong password for {path.name}"
            )
    except (PdfReadError, OSError, ValueError) as error:
        raise DocToolsError(f"Could not read {path.name}: {error}") from None
    try:
        document = pdfium.PdfDocument(str(path), password=password or None)
    except pdfium.PdfiumError as error:
        raise DocToolsError(f"Could not open {path.name}: {error}") from None
    sources = []
    try:
        total = len(document)
        wanted = parse_ranges(pages, total) if pages else list(range(1, total + 1))
        for number in wanted:
            page = document[number - 1]
            try:
                source = _Source(number, dpi=dpi)
                scale = dpi / 72
                if not force_ocr and _has_layer(page, pdfium):
                    source.lines = _layer_lines(page, scale)
                if source.lines is None or render_all:
                    bitmap = page.render(scale=scale, grayscale=not color)
                    image = bitmap.to_pil()
                    source.image = work / f"{number:05d}.png"
                    image.save(source.image, "PNG", compress_level=1, dpi=(dpi, dpi))
                    source.width, source.height = image.size
                else:
                    w, h = page.get_size()
                    if page.get_rotation() % 180:
                        w, h = h, w
                    source.width, source.height = round(w * scale), round(h * scale)
            finally:
                page.close()
            sources.append(source)
    finally:
        document.close()
    return sources


def _image_sources(paths: list[Path], pages: str | None, work: Path) -> list[_Source]:
    from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

    frames = []
    for path in paths:
        try:
            image = Image.open(path)
            image.load()
        except (UnidentifiedImageError, OSError) as error:
            raise DocToolsError(f"Could not read {path.name} as an image: {error}") from None
        recorded = image.info.get("dpi")
        dpi = float(recorded[0]) if recorded and recorded[0] else 0.0
        for frame in ImageSequence.Iterator(image) if getattr(image, "n_frames", 1) > 1 else [image]:
            frames.append((ImageOps.exif_transpose(frame.copy()), dpi))
    wanted = parse_ranges(pages, len(frames)) if pages else list(range(1, len(frames) + 1))
    sources = []
    for number in wanted:
        image, dpi = frames[number - 1]
        if image.mode not in ("L", "RGB"):
            background = Image.new("RGB", image.size, "white")
            rgba = image.convert("RGBA")
            background.paste(rgba, mask=rgba.getchannel("A"))
            image = background
        # Phone photos often claim 72 DPI; Tesseract does better assuming a scan-like resolution.
        dpi = dpi if 100 <= dpi <= 1200 else 300
        path = work / f"{number:05d}.png"
        image.save(path, "PNG", compress_level=1, dpi=(dpi, dpi))
        sources.append(_Source(number, path, dpi, image.width, image.height))
    return sources


# ---------------------------------------------------------------------------------------------
# The whole job
# ---------------------------------------------------------------------------------------------


def recognise(
    inputs: list[Path],
    pages: str | None = None,
    lang: str = "eng",
    dpi: int = 300,
    images: str = "none",
    password: str | None = None,
    force_ocr: bool = False,
    progress: Progress = None,
) -> Document:
    """Read every page (text layer or OCR) and rebuild its structure."""
    if not 72 <= dpi <= 600:
        raise DocToolsError("OCR DPI must be between 72 and 600")
    if images not in IMAGE_MODES:
        raise DocToolsError(f"--images must be one of: {', '.join(IMAGE_MODES)}")
    kind = classify_inputs(inputs)
    from PIL import Image

    with tempfile.TemporaryDirectory(prefix="doctools-ocr-export-") as tmp:
        work = Path(tmp)
        if kind == "pdf":
            sources = _pdf_sources(inputs[0], pages, password, dpi, force_ocr, images != "none", images != "none", work)
        else:
            sources = _image_sources(inputs, pages, work)
        if not sources:
            raise DocToolsError("No pages to read")

        to_read = [s for s in sources if s.lines is None]
        steps = len(sources) + 1
        done = 0

        def step() -> None:
            nonlocal done
            done += 1
            if progress:
                progress(done, steps)

        results: dict[int, tuple[list[Line], list[Box]]] = {}
        for source in sources:
            if source.lines is not None:
                results[source.number] = (source.lines, [])
                step()
        if to_read:
            tesseract = _ocr.find_tesseract()
            _ocr._check_languages(lang)
            workers = max(1, min(len(to_read), (os.cpu_count() or 2) - 1, 6))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {s.number: pool.submit(_ocr_page, tesseract, s.image, lang, s.dpi) for s in to_read}
                for number, future in futures.items():
                    results[number] = future.result()
                    step()

        document_pages: list[Page] = []
        for source in sources:
            lines, hints = results[source.number]
            page = Page(source.number, source.lines is None, source.width, source.height, source.dpi)
            page.lines = _order_lines(_clean(lines), source.width or 1)
            page.figure_boxes = hints
            document_pages.append(page)

        remove_running_lines(document_pages)
        all_sizes = [l.size for p in document_pages for l in p.lines for _ in l.words]
        doc_body = statistics.median(all_sizes) if all_sizes else 0
        for page, source in zip(document_pages, sources):
            sizes = [l.size for l in page.lines for _ in l.words]
            body = statistics.median(sizes) if len(sizes) >= 20 else doc_body
            page.blocks = build_blocks(page, body)
            if images == "none" and source.image is not None:
                # Still find pictures, only to drop Tesseract's guesses at text inside them.
                with Image.open(source.image) as picture:
                    boxes = find_figures(picture, page.lines, page.figure_boxes, source.dpi)
                page.blocks = [
                    b for b in page.blocks
                    if not (len(b.text.split()) <= 8 and any(_mostly_inside(b.box, f) for f in boxes))
                ]
            if images != "none" and source.image is not None:
                with Image.open(source.image) as picture:
                    picture.load()
                    if images == "figures":
                        boxes = find_figures(picture, page.lines, page.figure_boxes, source.dpi)
                        figures = []
                        for box in boxes:
                            buffer = io.BytesIO()
                            picture.crop(tuple(round(v) for v in box)).save(buffer, "PNG", optimize=True)
                            figures.append(Block("figure", box=box, image=buffer.getvalue()))
                        # Short "text" inside a picture is Tesseract guessing at the drawing: drop it.
                        page.blocks = [
                            b for b in page.blocks
                            if not (len(b.text.split()) <= 8 and any(_mostly_inside(b.box, f) for f in boxes))
                        ]
                        page.blocks = _place_figures(page.blocks, figures)
                    else:
                        scale = min(1.0, 150 / source.dpi)
                        small = picture.convert("RGB").resize(
                            (max(1, round(picture.width * scale)), max(1, round(picture.height * scale)))
                        )
                        buffer = io.BytesIO()
                        small.save(buffer, "JPEG", quality=80)
                        page.image = buffer.getvalue()
                        page.dpi = source.dpi * scale
            page.lines = []
        _number_titles(document_pages)
        step()
    return Document(inputs[0].stem, document_pages)


# ---------------------------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------------------------

_MD_LEADING = re.compile(r"^(#|>|[-+*]\s|\d+[.)]\s|=+$|-{3,}$)")


def _md_escape(text: str) -> str:
    text = text.replace("\\", "\\\\").replace("`", "\\`").replace("*", "\\*").replace("_", "\\_")
    return "\\" + text if _MD_LEADING.match(text) else text


def _blocks_text(blocks: list[Block], markdown: bool, figure_name: Callable[[Block], str | None]) -> str:
    out = ""
    previous: Block | None = None
    for block in blocks:
        if block.type == "figure":
            name = figure_name(block) if markdown else None
            if not name:
                continue
            piece = f"![Figure]({name})"
        elif block.type == "heading":
            piece = f"{'#' * ((block.level or 0) + 1)} {_md_escape(block.text)}" if markdown else block.text
        elif block.type == "list":
            text = _md_escape(block.text) if markdown else block.text
            piece = f"{block.number}. {text}" if block.ordered else f"- {text}"
        else:
            piece = _md_escape(block.text) if markdown else block.text
        if out:
            same_list = block.type == "list" and previous is not None and previous.type == "list" and previous.ordered == block.ordered
            out += "\n" if same_list else "\n\n"
        out += piece
        previous = block
    return out


def figure_names(document: Document, stem: str) -> dict[int, str]:
    names: dict[int, str] = {}
    count = 0
    for page in document.pages:
        for block in page.blocks:
            if block.type == "figure":
                count += 1
                names[id(block)] = f"{stem}-fig{count}.png"
                block.file = names[id(block)]
    return names


def to_markdown(document: Document, page_breaks: bool = True, stem: str | None = None) -> str:
    names = figure_names(document, stem or document.name)
    parts = []
    for page in document.pages:
        text = _blocks_text(page.blocks, True, lambda b: names.get(id(b)))
        if page.image is not None:
            text = f"{text}\n\n![Page {page.number}]({stem or document.name}-page{page.number}.jpg)".strip()
        parts.append(text)
    separator = "\n\n---\n\n" if page_breaks else "\n\n"
    return separator.join(p for p in parts if p).strip() + "\n"


def to_text(document: Document, page_breaks: bool = True) -> str:
    out = []
    for index, page in enumerate(document.pages):
        text = _blocks_text(page.blocks, False, lambda b: None)
        if page_breaks and index:
            out.append(f"--- page {page.number} ---")
        if text:
            out.append(text)
    return "\n\n".join(out).strip() + "\n"


def to_json(document: Document) -> dict:
    def words(block: Block) -> list:
        return [[t, None if c is None else round(c)] for t, c in block.words]

    pages = []
    for page in document.pages:
        blocks = []
        for block in page.blocks:
            item = {"type": block.type, "level": block.level, "text": block.text, "box": [round(v) for v in block.box]}
            if block.type == "list":
                item.update(ordered=block.ordered, number=block.number)
            if block.type == "figure":
                item["file"] = block.file
            else:
                item["words"] = words(block)
            blocks.append(item)
        confidence = page.confidence
        pages.append({
            "page": page.number, "ocr": page.ocr, "confidence": None if confidence is None else round(confidence, 1),
            "width": page.width, "height": page.height, "words": page.word_count, "blocks": blocks,
        })
    confidence = document.confidence
    return {
        "title": document.title, "pages": pages, "words": document.words, "ocrPages": document.ocr_pages,
        "confidence": None if confidence is None else round(confidence, 1), "summary": document.summary(),
    }


# ---- Word (.docx) ---------------------------------------------------------------------------

_INVALID_XML = re.compile("[^\x09\x0a\x0d\x20-퟿-�\U00010000-\U0010ffff]")


def xml_text(text: str) -> str:
    return _xml_escape(_INVALID_XML.sub("", text), {'"': "&quot;"})


_NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
}
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

_CONTENT_TYPES = _XML_HEAD + (
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Default Extension="png" ContentType="image/png"/>'
    '<Default Extension="jpeg" ContentType="image/jpeg"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '<Override PartName="/word/numbering.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
    '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    '<Override PartName="/docProps/app.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
    "</Types>"
)

_ROOT_RELS = _XML_HEAD + (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="word/document.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
    'Target="docProps/core.xml"/>'
    f'<Relationship Id="rId3" Type="{_REL}/extended-properties" Target="docProps/app.xml"/>'
    "</Relationships>"
)


def _style(style_id: str, name: str, ppr: str = "", rpr: str = "", based: str | None = "Normal",
           next_style: str | None = None, extra: str = "") -> str:
    parts = [f'<w:style w:type="paragraph" w:styleId="{style_id}"><w:name w:val="{name}"/>']
    if based:
        parts.append(f'<w:basedOn w:val="{based}"/>')
    if next_style:
        parts.append(f'<w:next w:val="{next_style}"/>')
    parts.append(extra)
    if ppr:
        parts.append(f"<w:pPr>{ppr}</w:pPr>")
    if rpr:
        parts.append(f"<w:rPr>{rpr}</w:rPr>")
    parts.append("</w:style>")
    return "".join(parts)


_STYLES = _XML_HEAD + (
    f'<w:styles xmlns:w="{_NS["w"]}">'
    "<w:docDefaults><w:rPrDefault><w:rPr>"
    '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/>'
    '<w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="en-GB"/>'
    "</w:rPr></w:rPrDefault>"
    '<w:pPrDefault><w:pPr><w:spacing w:after="160" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault>'
    "</w:docDefaults>"
    + _style("Normal", "Normal", based=None, extra='<w:qFormat/>').replace('w:styleId="Normal"', 'w:default="1" w:styleId="Normal"')
    + _style("Title", "Title", '<w:spacing w:after="240"/><w:contextualSpacing/>',
             '<w:rFonts w:ascii="Calibri Light" w:hAnsi="Calibri Light"/><w:kern w:val="28"/><w:sz w:val="52"/><w:szCs w:val="52"/>',
             next_style="Normal", extra="<w:qFormat/>")
    + _style("Heading1", "heading 1", '<w:keepNext/><w:keepLines/><w:spacing w:before="360" w:after="120"/><w:outlineLvl w:val="0"/>',
             '<w:b/><w:bCs/><w:sz w:val="32"/><w:szCs w:val="32"/>', next_style="Normal", extra="<w:qFormat/>")
    + _style("Heading2", "heading 2", '<w:keepNext/><w:keepLines/><w:spacing w:before="240" w:after="80"/><w:outlineLvl w:val="1"/>',
             '<w:b/><w:bCs/><w:sz w:val="26"/><w:szCs w:val="26"/>', next_style="Normal", extra="<w:qFormat/>")
    + _style("Heading3", "heading 3", '<w:keepNext/><w:keepLines/><w:spacing w:before="200" w:after="60"/><w:outlineLvl w:val="2"/>',
             '<w:b/><w:bCs/><w:sz w:val="24"/><w:szCs w:val="24"/>', next_style="Normal", extra="<w:qFormat/>")
    + _style("ListBullet", "List Bullet", '<w:numPr><w:numId w:val="1"/></w:numPr><w:spacing w:after="60"/><w:ind w:left="720" w:hanging="360"/>')
    + _style("ListNumber", "List Number", '<w:numPr><w:numId w:val="2"/></w:numPr><w:spacing w:after="60"/><w:ind w:left="720" w:hanging="360"/>')
    + _style("Caption", "caption", "", '<w:i/><w:iCs/><w:color w:val="595959"/><w:sz w:val="18"/><w:szCs w:val="18"/>')
    + "</w:styles>"
)


def _numbering(starts: list[int]) -> str:
    def abstract(abstract_id: int, fmt: str, text: str) -> str:
        return (
            f'<w:abstractNum w:abstractNumId="{abstract_id}"><w:multiLevelType w:val="singleLevel"/>'
            f'<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/>'
            '<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>'
        )

    nums = ['<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>', '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>']
    for index, start in enumerate(starts):
        nums.append(
            f'<w:num w:numId="{index + 3}"><w:abstractNumId w:val="1"/>'
            f'<w:lvlOverride w:ilvl="0"><w:startOverride w:val="{start}"/></w:lvlOverride></w:num>'
        )
    return _XML_HEAD + (
        f'<w:numbering xmlns:w="{_NS["w"]}">' + abstract(0, "bullet", "•") + abstract(1, "decimal", "%1.")
        + "".join(nums) + "</w:numbering>"
    )


def _run(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{xml_text(text)}</w:t></w:r>'


def _paragraph(text: str, style: str | None = None, extra_ppr: str = "") -> str:
    ppr = (f'<w:pStyle w:val="{style}"/>' if style else "") + extra_ppr
    return f"<w:p>{f'<w:pPr>{ppr}</w:pPr>' if ppr else ''}{_run(text)}</w:p>"


_EMU_PER_INCH = 914400


def _drawing(rel_id: str, number: int, name: str, width_px: int, height_px: int, dpi: float) -> str:
    width_in, height_in = width_px / dpi, height_px / dpi
    scale = min(1.0, 6.5 / width_in, 9.0 / height_in)
    cx, cy = round(width_in * scale * _EMU_PER_INCH), round(height_in * scale * _EMU_PER_INCH)
    return (
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:drawing>'
        f'<wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
        f'<wp:docPr id="{number}" name="{xml_text(name)}"/>'
        '<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{number}" name="{xml_text(name)}"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rel_id}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"
    )


def to_docx(document: Document, output, page_breaks: bool = True) -> None:
    """Write a .docx package by hand (WordprocessingML); `output` is a path or a binary file."""
    from PIL import Image

    body: list[str] = []
    media: list[tuple[str, bytes]] = []  # (file name in word/media, bytes)
    rels: list[str] = [
        f'<Relationship Id="rId1" Type="{_REL}/styles" Target="styles.xml"/>',
        f'<Relationship Id="rId2" Type="{_REL}/numbering" Target="numbering.xml"/>',
    ]
    starts: list[int] = []

    def add_image(data: bytes, extension: str, label: str, dpi: float) -> None:
        number = len(media) + 1
        name = f"image{number}.{extension}"
        media.append((name, data))
        rel_id = f"rId{len(rels) + 1}"
        rels.append(f'<Relationship Id="{rel_id}" Type="{_REL}/image" Target="media/{name}"/>')
        with Image.open(io.BytesIO(data)) as picture:
            width, height = picture.size
        body.append(_drawing(rel_id, number, label, width, height, dpi))

    for index, page in enumerate(document.pages):
        if index and page_breaks:
            body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        previous: Block | None = None
        for block in page.blocks:
            if block.type == "heading":
                style = "Title" if block.level == 0 else f"Heading{min(3, block.level or 1)}"
                body.append(_paragraph(block.text, style))
            elif block.type == "list" and block.ordered:
                new_list = not (previous is not None and previous.type == "list" and previous.ordered)
                if new_list:
                    starts.append(block.number or 1)
                num_id = len(starts) + 2
                body.append(_paragraph(
                    block.text, "ListNumber", f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{num_id}"/></w:numPr>'
                ))
            elif block.type == "list":
                body.append(_paragraph(block.text, "ListBullet"))
            elif block.type == "figure" and block.image:
                add_image(block.image, "png", f"Figure {len(media) + 1}", page.dpi)
            elif block.text:
                body.append(_paragraph(block.text))
            previous = block
        if page.image is not None:
            add_image(page.image, "jpeg", f"Page {page.number}", page.dpi)
            body.append(_paragraph(f"Page {page.number} as scanned", "Caption", '<w:jc w:val="center"/>'))
    if not body:
        body.append("<w:p/>")

    namespaces = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in _NS.items())
    section = (
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/>'
        "</w:sectPr>"
    )
    document_xml = _XML_HEAD + f"<w:document {namespaces}><w:body>{''.join(body)}{section}</w:body></w:document>"
    document_rels = _XML_HEAD + (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(rels) + "</Relationships>"
    )
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    core = _XML_HEAD + (
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{xml_text(document.title[:255])}</dc:title><dc:creator>doctools</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified>'
        "</cp:coreProperties>"
    )
    app = _XML_HEAD + (
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        "<Application>doctools</Application></Properties>"
    )
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", _CONTENT_TYPES)
        package.writestr("_rels/.rels", _ROOT_RELS)
        package.writestr("word/document.xml", document_xml)
        package.writestr("word/styles.xml", _STYLES)
        package.writestr("word/numbering.xml", _numbering(starts))
        package.writestr("word/_rels/document.xml.rels", document_rels)
        package.writestr("docProps/core.xml", core)
        package.writestr("docProps/app.xml", app)
        for name, data in media:
            package.writestr(f"word/media/{name}", data, compress_type=zipfile.ZIP_STORED)


def write(document: Document, output: Path | None, fmt: str, page_breaks: bool = True) -> list[Path]:
    """Write the document as `fmt` to `output` (None = stdout for text formats). Returns files written."""
    if fmt not in FORMATS:
        raise DocToolsError(f"Unknown format '{fmt}' (choose from {', '.join(FORMATS)})")
    if output is None:
        import sys

        if fmt == "docx":
            raise DocToolsError("Word output needs a file: use -o name.docx")
        if any(b.type == "figure" for p in document.pages for b in p.blocks) or any(p.image for p in document.pages):
            raise DocToolsError("Pictures need a file output: use -o name.md (or --images none)")
        if fmt == "md":
            text = to_markdown(document, page_breaks)
        elif fmt == "txt":
            text = to_text(document, page_breaks)
        else:
            text = json.dumps(to_json(document), ensure_ascii=False, indent=1) + "\n"
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(text)
        sys.stdout.flush()
        return []

    output.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "docx":
        to_docx(document, output, page_breaks)
        return [output]
    if fmt == "txt":
        output.write_text(to_text(document, page_breaks), encoding="utf-8")
        return [output]
    if fmt == "json":
        figure_names(document, output.stem)
        output.write_text(json.dumps(to_json(document), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return [output]

    # Markdown: pictures go next to the .md, or into the .zip with it.
    stem = output.stem
    markdown = to_markdown(document, page_breaks, stem)
    extras: list[tuple[str, bytes]] = []
    for page in document.pages:
        for block in page.blocks:
            if block.type == "figure" and block.image and block.file:
                extras.append((block.file, block.image))
        if page.image is not None:
            extras.append((f"{stem}-page{page.number}.jpg", page.image))
    if output.suffix.lower() == ".zip":
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{stem}.md", markdown)
            for name, data in extras:
                archive.writestr(name, data)
        return [output]
    output.write_text(markdown, encoding="utf-8")
    written = [output]
    for name, data in extras:
        path = output.with_name(name)
        path.write_bytes(data)
        written.append(path)
    return written
