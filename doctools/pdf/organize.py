"""Page organisation that the built-in commands don't cover: per-page rotation, splitting at
bookmarks, and inserting or duplicating pages."""

import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.generic import Destination

from doctools.common import parse_sequence
from doctools.errors import DocToolsError
from doctools.pdf import operations as ops

# ---------- Rotate each page by its own angle ----------


def parse_angles(spec: str, total: int) -> dict[int, int]:
    """'1-3:90,5:180' -> {1: 90, 2: 90, 3: 90, 5: 180}. Angles are multiples of 90 (negative allowed)."""
    angles: dict[int, int] = {}
    for item in spec.replace(" ", "").split(","):
        if not item:
            continue
        pages_text, sep, angle_text = item.rpartition(":")
        if not sep or not pages_text:
            raise DocToolsError(f"Invalid rotation '{item}'; use pages:angle, e.g. '1-3:90'")
        try:
            angle = int(angle_text)
        except ValueError:
            raise DocToolsError(f"Invalid angle in '{item}'") from None
        if angle % 90:
            raise DocToolsError(f"Angle in '{item}' must be a multiple of 90 degrees")
        for number in parse_sequence(pages_text, total):
            angles[number] = (angles.get(number, 0) + angle) % 360
    if not angles:
        raise DocToolsError("No rotations specified")
    return angles


def rotate_each(reader: PdfReader, angles: dict[int, int], output: Path) -> Path:
    """Copy every page, turning page n clockwise by angles[n] on top of its current rotation."""
    writer = ops._new_writer(reader)
    for number, page in enumerate(reader.pages, start=1):
        added = writer.add_page(page)
        if angles.get(number, 0) % 360:
            # Store the total as 0/90/180/270 rather than letting /Rotate grow past 360.
            added.rotation = (added.rotation + angles[number]) % 360
    return ops._write(writer, output)


# ---------- Split at bookmarks ----------


@dataclass
class Part:
    title: str
    pages: list[int]
    name: str


_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def safe_name(title: str, fallback: str = "part") -> str:
    """A bookmark title made safe as a file name on every system."""
    name = _UNSAFE.sub("_", title).strip(" ._")
    name = re.sub(r"\s+", " ", name)[:80].rstrip(" ._")
    return name or fallback


def _outline_starts(reader: PdfReader, items, depth: int, level: int, found: list[tuple[int, str]]) -> None:
    for item in items:
        if isinstance(item, list):
            if depth < level:
                _outline_starts(reader, item, depth + 1, level, found)
            continue
        if not isinstance(item, Destination):
            continue
        try:
            index = reader.get_destination_page_number(item)
        except Exception:  # broken destinations are skipped, not fatal
            continue
        if index is not None and 0 <= index < len(reader.pages):
            found.append((index + 1, str(item.title or "").strip()))


def bookmark_parts(reader: PdfReader, level: int = 1) -> list[Part]:
    """Parts that each start at a bookmark (outline entries down to `level`), in page order."""
    if level < 1:
        raise DocToolsError("Bookmark level must be 1 or more")
    try:
        outline = reader.outline
    except Exception:
        outline = []
    found: list[tuple[int, str]] = []
    _outline_starts(reader, outline or [], 1, level, found)
    if not found:
        raise DocToolsError("This PDF has no bookmarks to split at")

    starts: list[tuple[int, str]] = []
    for page, title in sorted(found, key=lambda entry: entry[0]):  # stable: same-page entries keep outline order
        if not starts or starts[-1][0] != page:
            starts.append((page, title))
    if starts[0][0] != 1:
        starts.insert(0, (1, "Start"))

    total = len(reader.pages)
    width = max(2, len(str(len(starts))))
    parts = []
    for i, (page, title) in enumerate(starts):
        end = starts[i + 1][0] - 1 if i + 1 < len(starts) else total
        label = title or f"Part {i + 1}"
        parts.append(Part(label, list(range(page, end + 1)), f"{i + 1:0{width}d}-{safe_name(label)}.pdf"))
    return parts


def bookmark_files(reader: PdfReader, parts: list[Part]):
    import io

    for part in parts:
        buffer = io.BytesIO()
        ops._pages_writer(reader, part.pages).write(buffer)
        yield part.name, buffer.getvalue()


# ---------- Insert or duplicate pages ----------


def parse_position(text: str, total: int) -> int:
    """Insert position: number of original pages that come before the insertion (0 = before page 1)."""
    value = text.strip().lower()
    if value in ("end", "last"):
        return total
    if value in ("start", "first", "begin"):
        return 0
    try:
        position = int(value)
    except ValueError:
        raise DocToolsError(f"Invalid position '{text}'; use a page number, 0 (before page 1) or 'end'") from None
    if not 0 <= position <= total:
        raise DocToolsError(f"Position {position} is outside 0-{total}")
    return position


def _page_size(reader: PdfReader, number: int) -> tuple[float, float]:
    page = reader.pages[number - 1]
    box = page.mediabox
    width, height = float(box.width), float(box.height)
    if page.rotation % 180:
        width, height = height, width
    return width, height


def insert_blank(reader: PdfReader, count: int, position: int, output: Path) -> Path:
    """Add `count` blank pages after original page `position`, sized like the page beside them."""
    if count < 1:
        raise DocToolsError("Number of blank pages must be 1 or more")
    if count > 1000:
        raise DocToolsError("At most 1000 blank pages at a time")
    width, height = _page_size(reader, max(1, position))
    writer = ops._new_writer(reader)
    for number in range(0, len(reader.pages) + 1):
        if number:
            writer.add_page(reader.pages[number - 1])
        if number == position:
            for _ in range(count):
                writer.add_blank_page(width=width, height=height)
    return ops._write(writer, output)


def insert_from(reader: PdfReader, other: PdfReader, pages: list[int], position: int, output: Path) -> Path:
    """Add pages of `other` after original page `position`."""
    writer = ops._new_writer(reader)
    for number in range(0, len(reader.pages) + 1):
        if number:
            writer.add_page(reader.pages[number - 1])
        if number == position:
            for page in pages:
                writer.add_page(other.pages[page - 1])
    return ops._write(writer, output)


def duplicate(reader: PdfReader, pages: set[int], output: Path) -> Path:
    """Each listed page is followed by a copy of itself."""
    order = []
    for number in range(1, len(reader.pages) + 1):
        order.append(number)
        if number in pages:
            order.append(number)
    return ops.write_pages(reader, order, output)
