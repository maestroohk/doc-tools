"""Compare two versions of a PDF: align pages, diff the words on each pair and the rendered pixels.

Positions are fractions of the visible page (the crop box, as displayed after rotation) with a
top-left origin: (x0, top, x1, bottom).
"""

from __future__ import annotations

import io
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from doctools.errors import DocToolsError

NUMPY_HINT = "Comparing PDFs needs numpy: pip install numpy"

MODES = ("text", "visual", "both")

# Two pages are the same page in two versions when their words overlap at least this much
# (bag-of-words ratio, 0-1), or, for pages without text, when their small renders agree this much.
TEXT_MATCH = 0.5
VISUAL_MATCH = 0.6
# Grey levels (0-255) two renders must differ by before a pixel counts as changed.
PIXEL_THRESHOLD = 64
# Width in pixels of the small renders used to align pages without text.
THUMB_WIDTH = 96
# Equal stretches longer than this many words are shortened in the inline diff.
CONTEXT_WORDS = 6
# Largest gap (old pages x new pages) aligned by similarity; bigger gaps pair pages in order.
MAX_GAP_CELLS = 250_000

Box = tuple[float, float, float, float]
Progress = Callable[[int, int], None]


def _numpy():
    try:
        import numpy as np
    except ImportError:
        raise DocToolsError(NUMPY_HINT) from None
    return np


# --------------------------------------------------------------------------------------------
# Opening documents
# --------------------------------------------------------------------------------------------

def _plain_bytes(path: Path, password: str | None, flag: str) -> bytes:
    """The PDF's bytes, decrypted when it has a password."""
    from pypdf import PdfReader, PdfWriter

    if not path.is_file():
        raise DocToolsError(f"File not found: {path}")
    if path.suffix.lower() != ".pdf":
        raise DocToolsError(f"{path.name} is not a .pdf file")
    data = path.read_bytes()
    try:
        reader = PdfReader(io.BytesIO(data))
        encrypted = reader.is_encrypted
    except Exception as error:  # pypdf raises several types for broken files
        raise DocToolsError(f"{path.name} is not a readable PDF: {error}") from None
    if not encrypted:
        return data
    if reader.decrypt(password or "") == 0:
        if password:
            raise DocToolsError(f"Wrong password for {path.name}")
        raise DocToolsError(f"{path.name} is password protected; pass {flag}")
    buffer = io.BytesIO()
    PdfWriter(clone_from=reader).write(buffer)
    return buffer.getvalue()


@dataclass
class Word:
    text: str
    box: Box


@dataclass
class Page:
    number: int  # 1-based
    words: list[Word]
    tokens: list[str] = field(init=False)
    bag: Counter = field(init=False)

    def __post_init__(self):
        self.tokens = [w.text for w in self.words]
        self.bag = Counter(self.tokens)

    @property
    def has_text(self) -> bool:
        return bool(self.tokens)


def _clamp(value: float) -> float:
    return round(min(1.0, max(0.0, value)), 4)


def _display_transform(page):
    """Function mapping PDF user-space points to fractions of the displayed page (crop box, rotation)."""
    import ctypes

    import pypdfium2.raw as raw

    width, height = page.get_size()
    size = 10000  # device units for the full page width; precise enough for fractions
    device_h = max(1, int(round(size * height / width)))

    def device(x: float, y: float) -> tuple[float, float]:
        dx, dy = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page.raw, 0, 0, size, device_h, 0, x, y, ctypes.byref(dx), ctypes.byref(dy))
        return dx.value / size, dy.value / device_h

    # The mapping is affine: work it out from three points once.
    ox, oy = device(0, 0)
    ax, ay = device(1000, 0)
    bx, by = device(0, 1000)
    m = ((ax - ox) / 1000, (ay - oy) / 1000, (bx - ox) / 1000, (by - oy) / 1000)
    return lambda x, y: (ox + m[0] * x + m[2] * y, oy + m[1] * x + m[3] * y)


def _page_words(page) -> list[Word]:
    """Words with their boxes, from pdfium's text layer."""
    import pypdfium2.raw as raw

    to_display = _display_transform(page)
    textpage = page.get_textpage()
    try:
        count = textpage.count_chars()
        words: list[Word] = []
        chars: list[str] = []
        boxes: list[Box] = []

        def flush():
            if chars:
                text = unicodedata.normalize("NFKC", "".join(chars)).strip()
                box = _union(boxes)
                if text and box[2] > box[0] and box[3] > box[1]:  # inside the visible page
                    words.extend(Word(part, box) for part in text.split())
                chars.clear()
                boxes.clear()

        index = 0
        while index < count:
            code = raw.FPDFText_GetUnicode(textpage.raw, index)
            step = 1
            if 0xD800 <= code < 0xDC00 and index + 1 < count:  # surrogate pair
                low = raw.FPDFText_GetUnicode(textpage.raw, index + 1)
                code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00) if 0xDC00 <= low < 0xE000 else 0xFFFD
                step = 2
            elif 0xD800 <= code < 0xE000 or code == 0:
                code = 0xFFFD
            char = chr(code)
            if char.isspace() or code in (0xFFFE, 0xFFFF) or raw.FPDFText_IsGenerated(textpage.raw, index) == 1:
                flush()
            else:
                left, bottom, right, top = textpage.get_charbox(index, loose=True)
                (x0, y0), (x1, y1) = to_display(left, top), to_display(right, bottom)
                if right > left or top > bottom:
                    boxes.append((_clamp(min(x0, x1)), _clamp(min(y0, y1)), _clamp(max(x0, x1)), _clamp(max(y0, y1))))
                    chars.append(char)
            index += step
        flush()
        return words
    finally:
        textpage.close()


class Document:
    """One side of the comparison: words and renders of each page (pdfium)."""

    def __init__(self, path: Path, password: str | None, flag: str):
        import pypdfium2 as pdfium

        self.path = path
        self.data = _plain_bytes(path, password, flag)
        try:
            self.pdfium = pdfium.PdfDocument(self.data)
        except Exception as error:
            raise DocToolsError(f"Could not open {path.name}: {error}") from None
        self.count = len(self.pdfium)
        self._thumbs: dict[int, object] = {}

    def page(self, number: int) -> Page:
        page = self.pdfium[number - 1]
        try:
            words = _page_words(page)
        except Exception:  # unusual fonts or broken content: treat as a page without text
            words = []
        finally:
            page.close()
        return Page(number, words)

    def render(self, number: int, dpi: float, grayscale: bool = True):
        """Page as a PIL image at dpi."""
        page = self.pdfium[number - 1]
        try:
            bitmap = page.render(scale=dpi / 72, grayscale=grayscale, may_draw_forms=True)
            image = bitmap.to_pil()
        finally:
            page.close()
        return image.convert("L" if grayscale else "RGB")

    def thumb(self, number: int):
        """Small greyscale render (numpy array) used to align pages without text."""
        if number not in self._thumbs:
            np = _numpy()
            page = self.pdfium[number - 1]
            width = page.get_width() or 1
            page.close()
            image = self.render(number, 72 * THUMB_WIDTH / width)
            self._thumbs[number] = np.asarray(image.resize((THUMB_WIDTH, int(THUMB_WIDTH * 4 / 3))), dtype=np.int16)
        return self._thumbs[number]

    def close(self) -> None:
        self.pdfium.close()


# --------------------------------------------------------------------------------------------
# Page alignment
# --------------------------------------------------------------------------------------------

def bag_ratio(a: Counter, b: Counter) -> float:
    """2 x shared words / all words, ignoring order (cheap; used to align pages)."""
    total = sum(a.values()) + sum(b.values())
    if not total:
        return 1.0
    return 2 * sum((a & b).values()) / total


def visual_similarity(a, b) -> float:
    """1 - (pixels that differ) / (pixels with ink in either), on small renders."""
    np = _numpy()
    ink = (a < 200) | (b < 200)
    ink_count = int(ink.sum())
    if not ink_count:
        return 1.0
    differ = int((np.abs(a - b) > 48).sum())
    return max(0.0, 1 - differ / ink_count)


def _similarity(old: Document, new: Document, a: Page, b: Page) -> tuple[float, float]:
    """(similarity, threshold) used for alignment."""
    if a.has_text and b.has_text:
        return bag_ratio(a.bag, b.bag), TEXT_MATCH
    # Either side has no text (a scan, a drawing, or a scan replacing a text page): compare pixels.
    return visual_similarity(old.thumb(a.number), new.thumb(b.number)), VISUAL_MATCH


def _align_gap(old: Document, new: Document, a: list[Page], b: list[Page]) -> list[tuple[Page | None, Page | None]]:
    """Best monotone pairing of two runs of pages that are not identical (dynamic programming)."""
    n, m = len(a), len(b)
    if not n or not m:
        return [(p, None) for p in a] + [(None, p) for p in b]
    if n * m > MAX_GAP_CELLS:
        k = min(n, m)
        return list(zip(a[:k], b[:k])) + [(p, None) for p in a[k:]] + [(None, p) for p in b[k:]]
    gain = [[0.0] * m for _ in range(n)]
    for i, page_a in enumerate(a):
        for j, page_b in enumerate(b):
            sim, threshold = _similarity(old, new, page_a, page_b)
            gain[i][j] = sim - threshold + 1e-6 if sim >= threshold else -1.0
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best = max(score[i - 1][j], score[i][j - 1])
            if gain[i - 1][j - 1] > 0:
                best = max(best, score[i - 1][j - 1] + gain[i - 1][j - 1])
            score[i][j] = best
    pairs: list[tuple[Page | None, Page | None]] = []
    i, j = n, m
    while i > 0 and j > 0:
        g = gain[i - 1][j - 1]
        if g > 0 and abs(score[i][j] - (score[i - 1][j - 1] + g)) < 1e-9:
            pairs.append((a[i - 1], b[j - 1]))
            i, j = i - 1, j - 1
        elif score[i][j] == score[i - 1][j]:
            pairs.append((a[i - 1], None))
            i -= 1
        else:
            pairs.append((None, b[j - 1]))
            j -= 1
    pairs += [(a[k], None) for k in range(i - 1, -1, -1)]
    pairs += [(None, b[k]) for k in range(j - 1, -1, -1)]
    pairs.reverse()
    return pairs


def _page_key(doc: Document, page: Page):
    if page.has_text:
        return ("text", tuple(page.tokens))
    np = _numpy()
    return ("image", (doc.thumb(page.number) // 16).astype(np.uint8).tobytes())


def align(old: Document, new: Document, old_pages: list[Page], new_pages: list[Page]):
    """[(old page or None, new page or None)] in reading order."""
    keys_a = [_page_key(old, p) for p in old_pages]
    keys_b = [_page_key(new, p) for p in new_pages]
    matcher = SequenceMatcher(None, keys_a, keys_b, autojunk=False)
    result: list[tuple[Page | None, Page | None]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            result += list(zip(old_pages[i1:i2], new_pages[j1:j2]))
        else:
            result += _align_gap(old, new, old_pages[i1:i2], new_pages[j1:j2])
    return result


# --------------------------------------------------------------------------------------------
# Text diff
# --------------------------------------------------------------------------------------------

def _union(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _line_boxes(words: list[Word]) -> list[Box]:
    """One box per line of a run of words."""
    lines: list[list[Box]] = []
    for word in words:
        box = word.box
        if lines:
            last = lines[-1][-1]
            height = max(last[3] - last[1], box[3] - box[1])
            same_line = abs((box[1] + box[3]) - (last[1] + last[3])) / 2 < height / 2 and box[0] >= last[0] - 0.005
            if same_line:
                lines[-1].append(box)
                continue
        lines.append([box])
    return [_union(line) for line in lines]


def _run(words: list[Word]) -> dict:
    return {"text": " ".join(w.text for w in words), "box": _union([w.box for w in words]), "boxes": _line_boxes(words)}


def _short(tokens: list[str], keep: int = CONTEXT_WORDS) -> str:
    if len(tokens) <= 2 * keep + 1:
        return " ".join(tokens)
    return " ".join(tokens[:keep]) + " … " + " ".join(tokens[-keep:])


def text_diff(a: Page, b: Page) -> dict:
    """Word-level differences between two aligned pages."""
    result = {"inserted": [], "deleted": [], "changes": [], "segments": [], "words": 0}
    if a.tokens == b.tokens:
        return result
    matcher = SequenceMatcher(None, a.tokens, b.tokens, autojunk=False)
    opcodes = matcher.get_opcodes()
    for index, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        if tag == "equal":
            tokens = a.tokens[i1:i2]
            if index == 0 and len(tokens) > CONTEXT_WORDS:
                text = "… " + " ".join(tokens[-CONTEXT_WORDS:])
            elif index == len(opcodes) - 1 and len(tokens) > CONTEXT_WORDS:
                text = " ".join(tokens[:CONTEXT_WORDS]) + " …"
            else:
                text = _short(tokens)
            result["segments"].append({"op": "equal", "text": text})
            continue
        if i2 > i1:
            result["deleted"].append(_run(a.words[i1:i2]))
            result["segments"].append({"op": "delete", "text": " ".join(a.tokens[i1:i2])})
        if j2 > j1:
            result["inserted"].append(_run(b.words[j1:j2]))
            result["segments"].append({"op": "insert", "text": " ".join(b.tokens[j1:j2])})
        words = max(i2 - i1, j2 - j1)
        result["words"] += words
        result["changes"].append({
            "type": {"replace": "changed", "delete": "removed", "insert": "added"}[tag],
            "old": " ".join(a.tokens[i1:i2]),
            "new": " ".join(b.tokens[j1:j2]),
            "before": a.tokens[i1 - 1] if i1 > 0 else "",
            "after": a.tokens[i2] if i2 < len(a.tokens) else "",
            "words": words,
        })
    return result


# --------------------------------------------------------------------------------------------
# Visual diff
# --------------------------------------------------------------------------------------------

def _components(grid) -> list[list[tuple[int, int]]]:
    """4-connected groups of True cells in a small boolean grid."""
    rows, cols = grid.shape
    seen = set()
    groups = []
    for start in zip(*grid.nonzero()):
        start = (int(start[0]), int(start[1]))
        if start in seen:
            continue
        seen.add(start)
        stack, group = [start], []
        while stack:
            r, c = stack.pop()
            group.append((r, c))
            for nr, nc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                if 0 <= nr < rows and 0 <= nc < cols and grid[nr, nc] and (nr, nc) not in seen:
                    seen.add((nr, nc))
                    stack.append((nr, nc))
        groups.append(group)
    return groups


def visual_diff(old_image, new_image, dpi: float) -> dict:
    """Changed regions between two renders: {percent, boxes} (boxes as fractions of the old page)."""
    np = _numpy()
    from PIL import Image

    if new_image.size != old_image.size:
        new_image = new_image.resize(old_image.size, Image.Resampling.BILINEAR)
    a = np.asarray(old_image, dtype=np.int16)
    b = np.asarray(new_image, dtype=np.int16)
    changed = np.abs(a - b) > PIXEL_THRESHOLD
    height, width = changed.shape
    if not changed.any():
        return {"percent": 0.0, "boxes": []}

    # Cleanup on a grid of small cells: a cell counts when at least 2 of its pixels changed (drops
    # isolated specks from anti-aliasing or scan noise but keeps thin strokes of changed text).
    cell = max(4, int(round(dpi / 16)))
    rows, cols = -(-height // cell), -(-width // cell)
    padded = np.zeros((rows * cell, cols * cell), dtype=bool)
    padded[:height, :width] = changed
    counts = padded.reshape(rows, cell, cols, cell).sum(axis=(1, 3))
    kept = counts >= 2
    if not kept.any():
        return {"percent": 0.0, "boxes": []}
    pixels = int(counts[kept].sum())
    percent = round(100 * pixels / (height * width), 2)

    # Merge nearby cells (dilate by one cell) so a changed word or drawing becomes one region.
    grown = kept.copy()
    grown[1:, :] |= kept[:-1, :]
    grown[:-1, :] |= kept[1:, :]
    grown[:, 1:] |= kept[:, :-1]
    grown[:, :-1] |= kept[:, 1:]
    grown[1:, 1:] |= kept[:-1, :-1]
    grown[:-1, :-1] |= kept[1:, 1:]
    grown[1:, :-1] |= kept[:-1, 1:]
    grown[:-1, 1:] |= kept[1:, :-1]

    boxes = []
    pad = max(1, int(round(dpi / 50)))
    for group in _components(grown):
        cells = [(r, c) for r, c in group if kept[r, c]]
        if not cells:
            continue
        r0, r1 = min(r for r, _ in cells), max(r for r, _ in cells)
        c0, c1 = min(c for _, c in cells), max(c for _, c in cells)
        region = padded[r0 * cell:(r1 + 1) * cell, c0 * cell:(c1 + 1) * cell]
        ys, xs = region.nonzero()
        x0, x1 = c0 * cell + int(xs.min()) - pad, c0 * cell + int(xs.max()) + 1 + pad
        y0, y1 = r0 * cell + int(ys.min()) - pad, r0 * cell + int(ys.max()) + 1 + pad
        boxes.append((_clamp(x0 / width), _clamp(y0 / height), _clamp(x1 / width), _clamp(y1 / height)))
    boxes.sort(key=lambda box: (box[1], box[0]))
    return {"percent": percent, "boxes": boxes}


# --------------------------------------------------------------------------------------------
# The comparison
# --------------------------------------------------------------------------------------------

def _overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class Comparison:
    """Runs the comparison; `result` is the JSON-ready report. Close it when done."""

    def __init__(self, old_path: Path, new_path: Path, old_password: str | None = None,
                 new_password: str | None = None, mode: str = "both", dpi: float = 100,
                 progress: Progress | None = None):
        if mode not in MODES:
            raise DocToolsError(f"--mode must be one of {', '.join(MODES)}")
        if not 30 <= dpi <= 300:
            raise DocToolsError("--dpi must be between 30 and 300")
        self.mode, self.dpi = mode, dpi
        self.old = Document(old_path, old_password, "--password-old")
        try:
            self.new = Document(new_path, new_password, "--password-new")
        except Exception:
            self.old.close()
            raise
        try:
            self.result = self._run(progress or (lambda done, total: None))
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self.old.close()
        self.new.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _run(self, progress: Progress) -> dict:
        old, new = self.old, self.new
        identical = old.data == new.data
        steps = old.count + new.count + (0 if identical else max(old.count, new.count))
        done = 0

        def step():
            nonlocal done
            done += 1
            progress(done, steps)

        old_pages, new_pages = [], []
        for number in range(1, old.count + 1):
            old_pages.append(old.page(number))
            step()
        if identical:
            new_pages = old_pages
            done += new.count
        else:
            for number in range(1, new.count + 1):
                new_pages.append(new.page(number))
                step()

        aligned = list(zip(old_pages, new_pages)) if identical else align(old, new, old_pages, new_pages)
        sequence, pairs, added, removed = [], [], [], []
        for a, b in aligned:
            if a is None:
                added.append(b.number)
                sequence.append({"kind": "added", "new": b.number})
                continue
            if b is None:
                removed.append(a.number)
                sequence.append({"kind": "removed", "old": a.number})
                continue
            pair = {"old": a.number, "new": b.number, "similarity": 1.0, "changed": False, "text": None, "visual": None}
            if not identical:
                pair = self._compare_pair(a, b)
                step()
            pairs.append(pair)
            sequence.append({"kind": "pair", "old": a.number, "new": b.number})

        changed = sum(1 for p in pairs if p["changed"])
        return {
            "old": {"name": old.path.name, "pages": old.count},
            "new": {"name": new.path.name, "pages": new.count},
            "mode": self.mode,
            "identical": identical or (not changed and not added and not removed),
            "summary": {
                "pages_old": old.count,
                "pages_new": new.count,
                "changed": changed,
                "added": len(added),
                "removed": len(removed),
                "unchanged": len(pairs) - changed,
            },
            "pairs": pairs,
            "added": added,
            "removed": removed,
            "sequence": sequence,
        }

    def _compare_pair(self, a: Page, b: Page) -> dict:
        both_text = a.has_text and b.has_text
        if both_text:
            similarity = 1.0 if a.tokens == b.tokens else SequenceMatcher(None, a.tokens, b.tokens, autojunk=False).ratio()
        elif not a.has_text and not b.has_text:
            similarity = visual_similarity(self.old.thumb(a.number), self.new.thumb(b.number))
        else:
            similarity = 0.0
        pair = {"old": a.number, "new": b.number, "similarity": round(similarity, 3), "changed": False,
                "text": None, "visual": None}
        if self.mode in ("text", "both"):
            text = text_diff(a, b)
            pair["text"] = text
            pair["changed"] = bool(text["changes"])
        if self.mode in ("visual", "both"):
            visual = visual_diff(self.old.render(a.number, self.dpi), self.new.render(b.number, self.dpi), self.dpi)
            text = pair["text"]
            text_boxes = [box for run in (text["deleted"] + text["inserted"]) for box in run["boxes"]] if text else []
            # Regions that no text change explains: pictures, drawings, scans, layout.
            visual["other"] = sum(1 for box in visual["boxes"] if not any(_overlaps(box, t) for t in text_boxes))
            pair["visual"] = visual
            pair["changed"] = pair["changed"] or bool(visual["boxes"])
        return pair


# --------------------------------------------------------------------------------------------
# Readable summary
# --------------------------------------------------------------------------------------------

def ranges(numbers) -> str:
    from doctools.pdf.inspect_pdf import ranges as _ranges

    return _ranges(numbers)


def _clip(text: str, limit: int = 60) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def describe_pair(pair: dict, arrow: str = "→") -> str:
    """'4 words changed: 'net 30 days' → 'net 45 days'' etc."""
    parts = []
    text = pair.get("text")
    if text and text["changes"]:
        changes = text["changes"]
        kinds = {c["type"] for c in changes}
        verb = "added" if kinds == {"added"} else "removed" if kinds == {"removed"} else "changed"
        detail: list[str] = []
        for change in changes:
            before = f"{change['before']} " if change["before"] else ""
            after = f" {change['after']}" if change["after"] else ""
            if change["type"] == "changed":
                line = f"'{_clip(before + change['old'] + after)}' {arrow} '{_clip(before + change['new'] + after)}'"
            else:
                words = _clip(change["new"] if change["type"] == "added" else change["old"])
                line = f"'{words}'" if verb != "changed" else f"{change['type']} '{words}'"
            if line not in detail:  # the same edit repeated on the page is listed once
                detail.append(line)
        more = f" and {len(detail) - 2} more" if len(detail) > 2 else ""
        detail = detail[:2]
        parts.append(f"{_plural(text['words'], 'word')} {verb}: " + "; ".join(detail) + more)
    visual = pair.get("visual")
    if visual and visual["boxes"]:
        other = visual.get("other", len(visual["boxes"]))
        if not parts:
            parts.append(f"visual change in {_plural(len(visual['boxes']), 'area')} ({visual['percent']:g}% of the page)")
        elif other:
            parts.append(f"plus {_plural(other, 'other visual change')}")
    return "; ".join(parts) or "changed"


def summary_lines(result: dict, arrow: str = "→", dash: str = "–") -> list[str]:
    if result["identical"]:
        return ["No differences found"]
    lines = []
    pairs = {(p["old"], p["new"]): p for p in result["pairs"]}
    unchanged = []
    for item in result["sequence"]:
        if item["kind"] == "added":
            lines.append(f"Page {item['new']} added")
        elif item["kind"] == "removed":
            lines.append(f"Page {item['old']} removed")
        else:
            pair = pairs[(item["old"], item["new"])]
            if pair["changed"]:
                lines.append(f"Page {pair['old']} {arrow} {pair['new']}: {describe_pair(pair, arrow)}")
            else:
                unchanged.append(pair["old"])
    if unchanged:
        label = "Page" if len(unchanged) == 1 else "Pages"
        lines.append(f"{label} {ranges(unchanged).replace('–', dash)} unchanged")
    return lines


def format_summary(result: dict) -> str:
    s = result["summary"]
    head = (f"{result['old']['name']} ({_plural(s['pages_old'], 'page')}) compared with "
            f"{result['new']['name']} ({_plural(s['pages_new'], 'page')})")
    lines = [head, *summary_lines(result)]
    if not result["identical"]:
        lines.append(f"{s['changed']} changed, {s['added']} added, {s['removed']} removed, {s['unchanged']} unchanged")
    return "\n".join(lines) + "\n"


def counts_text(result: dict) -> str:
    s = result["summary"]
    if result["identical"]:
        return "no differences found"
    return f"{s['changed']} changed, {s['added']} added, {s['removed']} removed, {s['unchanged']} unchanged"


# --------------------------------------------------------------------------------------------
# PDF report
# --------------------------------------------------------------------------------------------

REPORT_SIZE = (792.0, 612.0)  # Letter landscape
_MARGIN = 30.0
_GAP = 20.0
_RED = (0.78, 0.06, 0.18)
_GREEN = (0.04, 0.49, 0.33)
_AMBER = (0.85, 0.45, 0.0)
_INK = (0.1, 0.13, 0.15)
_MUTED = (0.4, 0.45, 0.48)


def _pdf_text(text: str) -> bytes:
    raw = text.replace("→", "->").encode("cp1252", "replace")
    return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def _wrap(text: str, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split(" "):
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    return lines + [line] if line else lines


class _Canvas:
    """Content stream and images for one report page."""

    def __init__(self):
        self.ops: list[bytes] = []
        self.images: list[bytes] = []
        self.sizes: list[tuple[int, int]] = []

    def text(self, x: float, y: float, text: str, size: float = 10, bold: bool = False, color=_INK) -> None:
        font = b"/F2" if bold else b"/F1"
        self.ops.append(b"BT %.3f %.3f %.3f rg %s %.1f Tf %.2f %.2f Td %s Tj ET" % (*color, font, size, x, y, _pdf_text(text)))

    def image(self, image, x: float, y: float, w: float, h: float) -> None:
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, "JPEG", quality=70)
        self.images.append(buffer.getvalue())
        self.sizes.append(image.size)
        self.ops.append(b"q %.2f 0 0 %.2f %.2f %.2f cm /Im%d Do Q" % (w, h, x, y, len(self.images) - 1))

    def rect(self, x, y, w, h, stroke=None, fill=None, width=0.8, dash=False, alpha=False) -> None:
        ops = [b"q"]
        if alpha:
            ops.append(b"/GS1 gs")
        if fill:
            ops.append(b"%.3f %.3f %.3f rg" % fill)
        if stroke:
            ops.append(b"%.3f %.3f %.3f RG %.2f w" % (*stroke, width))
            if dash:
                ops.append(b"[2 2] 0 d")
        paint = b"B" if fill and stroke else b"f" if fill else b"S"
        ops.append(b"%.2f %.2f %.2f %.2f re %s Q" % (x, y, w, h, paint))
        self.ops.append(b" ".join(ops))

    def line(self, x0, y0, x1, y1, color, width=0.9) -> None:
        self.ops.append(b"q %.3f %.3f %.3f RG %.2f w %.2f %.2f m %.2f %.2f l S Q" % (*color, width, x0, y0, x1, y1))


def _add_page(writer, canvas: _Canvas, fonts) -> None:
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject,
                               NumberObject)

    page = writer.add_blank_page(*REPORT_SIZE)
    xobjects = DictionaryObject()
    for index, (data, (width, height)) in enumerate(zip(canvas.images, canvas.sizes)):
        stream = DecodedStreamObject()
        stream.set_data(data)
        stream.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(width),
            NameObject("/Height"): NumberObject(height),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
            NameObject("/BitsPerComponent"): NumberObject(8),
            NameObject("/Filter"): NameObject("/DCTDecode"),
        })
        xobjects[NameObject(f"/Im{index}")] = writer._add_object(stream)
    graphics = DictionaryObject({
        NameObject("/Type"): NameObject("/ExtGState"),
        NameObject("/ca"): FloatObject(0.28),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): fonts[0], NameObject("/F2"): fonts[1]}),
        NameObject("/XObject"): xobjects,
        NameObject("/ExtGState"): DictionaryObject({NameObject("/GS1"): writer._add_object(graphics)}),
        NameObject("/ProcSet"): ArrayObject([NameObject("/PDF"), NameObject("/Text"), NameObject("/ImageC")]),
    })
    content = DecodedStreamObject()
    content.set_data(b"\n".join(canvas.ops))
    page[NameObject("/Contents")] = writer._add_object(content)


def _fit(doc: Document, number: int, max_w: float, max_h: float) -> tuple[float, float, float]:
    page = doc.pdfium[number - 1]
    width, height = page.get_size()
    page.close()
    scale = min(max_w / width, max_h / height)
    return width * scale, height * scale, width


def _draw_page(canvas: _Canvas, doc: Document, number: int, x: float, top: float, max_w: float, max_h: float):
    """Draw a page image with its top-left at (x, top); returns (x, y, w, h) of the image."""
    w, h, page_width = _fit(doc, number, max_w, max_h)
    image = doc.render(number, 72 * 2 * w / page_width, grayscale=False)  # 2 pixels per point
    y = top - h
    canvas.image(image, x, y, w, h)
    canvas.rect(x, y, w, h, stroke=(0.72, 0.8, 0.84), width=0.5)
    return x, y, w, h


def _box_rect(frame, box: Box):
    x, y, w, h = frame
    return x + box[0] * w, y + (1 - box[3]) * h, (box[2] - box[0]) * w, (box[3] - box[1]) * h


def _mark_text(canvas: _Canvas, frame, runs: list[dict], deleted: bool) -> None:
    color = _RED if deleted else _GREEN
    for run in runs:
        for box in run["boxes"]:
            rx, ry, rw, rh = _box_rect(frame, box)
            canvas.rect(rx - 0.5, ry - 0.5, rw + 1, rh + 1, fill=color, alpha=True)
            if deleted:  # struck through, so it is not told apart by colour alone
                canvas.line(rx, ry + rh / 2, rx + rw, ry + rh / 2, color)
            else:  # underlined
                canvas.line(rx, ry - 0.5, rx + rw, ry - 0.5, color)


def _mark_visual(canvas: _Canvas, frame, boxes: list[Box]) -> None:
    for box in boxes:
        rx, ry, rw, rh = _box_rect(frame, box)
        canvas.rect(rx - 1, ry - 1, rw + 2, rh + 2, stroke=_AMBER, dash=True)


def _summary_page(result: dict) -> _Canvas:
    canvas = _Canvas()
    width, height = REPORT_SIZE
    y = height - _MARGIN - 18
    canvas.text(_MARGIN, y, "Comparison report", 18, bold=True)
    s = result["summary"]
    y -= 26
    canvas.text(_MARGIN, y, f"Original: {result['old']['name']} ({_plural(s['pages_old'], 'page')})", 11)
    y -= 15
    canvas.text(_MARGIN, y, f"Changed: {result['new']['name']} ({_plural(s['pages_new'], 'page')})", 11)
    y -= 15
    canvas.text(_MARGIN, y, counts_text(result).capitalize(), 11, color=_MUTED)
    if not result["identical"]:
        y -= 22
        canvas.rect(_MARGIN, y - 1, 18, 9, fill=_RED, alpha=True)
        canvas.line(_MARGIN, y + 3.5, _MARGIN + 18, y + 3.5, _RED)
        canvas.text(_MARGIN + 24, y, "Removed text (on the original page, struck through)", 9, color=_MUTED)
        canvas.rect(_MARGIN + 270, y - 1, 18, 9, fill=_GREEN, alpha=True)
        canvas.line(_MARGIN + 270, y - 1, _MARGIN + 288, y - 1, _GREEN)
        canvas.text(_MARGIN + 294, y, "Added text (on the changed page, underlined)", 9, color=_MUTED)
        canvas.rect(_MARGIN + 520, y - 1, 18, 9, stroke=_AMBER, dash=True)
        canvas.text(_MARGIN + 544, y, "Other visual changes", 9, color=_MUTED)
    y -= 26
    lines = [wrapped for line in summary_lines(result, arrow="->") for wrapped in _wrap(line, 120)]
    room = int((y - _MARGIN) // 14)
    if len(lines) > room:
        lines = lines[: room - 1] + [f"… and {len(lines) - room + 1} more lines"]
    for line in lines:
        canvas.text(_MARGIN, y, line, 10)
        y -= 14
    return canvas


def report_page_count(result: dict) -> int:
    return 1 + result["summary"]["changed"] + -(-(result["summary"]["added"] + result["summary"]["removed"]) // 2)


def write_report(comparison: Comparison, path: Path, progress: Progress | None = None) -> int:
    """Write the PDF report; returns its page count."""
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject

    result = comparison.result
    writer = PdfWriter()
    fonts = [
        writer._add_object(DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject(name),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        }))
        for name in ("/Helvetica", "/Helvetica-Bold")
    ]
    _add_page(writer, _summary_page(result), fonts)

    width, height = REPORT_SIZE
    slot_w = (width - 2 * _MARGIN - _GAP) / 2
    slots_top = height - _MARGIN - 52
    slot_h = slots_top - 14 - _MARGIN
    changed = [p for p in result["pairs"] if p["changed"]]
    singles = [("removed", n) for n in result["removed"]] + [("added", n) for n in result["added"]]
    total = len(changed) + len(singles)
    done = 0
    for pair in changed:
        canvas = _Canvas()
        canvas.text(_MARGIN, height - _MARGIN - 14, f"Page {pair['old']} -> {pair['new']}", 13, bold=True)
        canvas.text(_MARGIN, height - _MARGIN - 32, _clip(describe_pair(pair, "->"), 150), 9, color=_MUTED)
        left, right = _MARGIN, _MARGIN + slot_w + _GAP
        canvas.text(left, slots_top - 10, f"Original, page {pair['old']}", 9, color=_MUTED)
        canvas.text(right, slots_top - 10, f"Changed, page {pair['new']}", 9, color=_MUTED)
        old_frame = _draw_page(canvas, comparison.old, pair["old"], left, slots_top - 14, slot_w, slot_h)
        new_frame = _draw_page(canvas, comparison.new, pair["new"], right, slots_top - 14, slot_w, slot_h)
        if pair["visual"]:
            _mark_visual(canvas, old_frame, pair["visual"]["boxes"])
            _mark_visual(canvas, new_frame, pair["visual"]["boxes"])
        if pair["text"]:
            _mark_text(canvas, old_frame, pair["text"]["deleted"], deleted=True)
            _mark_text(canvas, new_frame, pair["text"]["inserted"], deleted=False)
        _add_page(writer, canvas, fonts)
        done += 1
        if progress:
            progress(done, total)

    for start in range(0, len(singles), 2):
        canvas = _Canvas()
        canvas.text(_MARGIN, height - _MARGIN - 14, "Added and removed pages", 13, bold=True)
        for slot, (kind, number) in enumerate(singles[start:start + 2]):
            x = _MARGIN + slot * (slot_w + _GAP)
            doc = comparison.new if kind == "added" else comparison.old
            where = "only in the changed file" if kind == "added" else "only in the original file"
            canvas.text(x, slots_top - 6, f"Page {number} {kind} ({where})", 9, bold=True,
                        color=_GREEN if kind == "added" else _RED)
            fx, fy, fw, fh = _draw_page(canvas, doc, number, x, slots_top - 14, slot_w, slot_h)
            canvas.rect(fx - 1.5, fy - 1.5, fw + 3, fh + 3, stroke=_GREEN if kind == "added" else _RED, width=2,
                        dash=kind == "removed")
            done += 1
            if progress:
                progress(done, total)
        _add_page(writer, canvas, fonts)

    writer.add_metadata({"/Title": f"Comparison of {result['old']['name']} and {result['new']['name']}",
                         "/Producer": "doctools"})
    with open(path, "wb") as handle:
        writer.write(handle)
    return len(writer.pages)
