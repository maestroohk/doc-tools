from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from doctools.errors import DocToolsError


@dataclass
class PdfInfo:
    path: Path
    pages: int
    encrypted: bool
    metadata: dict[str, str]


def open_pdf(path: Path, password: str | None = None) -> PdfReader:
    try:
        reader = PdfReader(str(path))
    except PdfReadError as error:
        raise DocToolsError(f"{path.name} is not a readable PDF: {error}") from None
    if reader.is_encrypted and reader.decrypt(password or "") == 0:
        raise DocToolsError(f"{path.name} is password protected; pass --password")
    return reader


def _new_writer(reader: PdfReader) -> PdfWriter:
    writer = PdfWriter()
    if reader.metadata:
        writer.add_metadata({k: v for k, v in reader.metadata.items() if isinstance(v, str)})
    return writer


def _write(writer: PdfWriter, output: Path) -> Path:
    with output.open("wb") as handle:
        writer.write(handle)
    return output


def info(path: Path, password: str | None = None) -> PdfInfo:
    reader = open_pdf(path, password)
    metadata = {k.lstrip("/"): str(v) for k, v in (reader.metadata or {}).items()}
    return PdfInfo(path, len(reader.pages), reader.is_encrypted, metadata)


def page_count(reader: PdfReader) -> int:
    return len(reader.pages)


def extract_text(reader: PdfReader, pages: Iterable[int]) -> str:
    chunks = []
    for number in pages:
        text = reader.pages[number - 1].extract_text() or ""
        chunks.append(f"--- Page {number} ---\n{text.strip()}\n")
    return "\n".join(chunks)


def write_pages(reader: PdfReader, pages: Iterable[int], output: Path) -> Path:
    writer = _new_writer(reader)
    for number in pages:
        writer.add_page(reader.pages[number - 1])
    if not writer.pages:
        raise DocToolsError("That would leave no pages; nothing to save")
    return _write(writer, output)


def rotate(reader: PdfReader, pages: set[int], degrees: int, output: Path) -> Path:
    if degrees % 90:
        raise DocToolsError("Rotation must be a multiple of 90 degrees")
    writer = _new_writer(reader)
    for number, page in enumerate(reader.pages, start=1):
        added = writer.add_page(page)
        if number in pages:
            added.rotate(degrees)
    return _write(writer, output)


def merge(sources: list[tuple[PdfReader, list[int]]], output: Path) -> Path:
    writer = _new_writer(sources[0][0])
    for reader, pages in sources:
        for number in pages:
            writer.add_page(reader.pages[number - 1])
    return _write(writer, output)


def split(reader: PdfReader, groups: list[list[int]], output_dir: Path, stem: str) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for pages in groups:
        label = f"{pages[0]}" if len(pages) == 1 else f"{pages[0]}-{pages[-1]}"
        written.append(write_pages(reader, pages, output_dir / f"{stem}-p{label}.pdf"))
    return written


def set_password(reader: PdfReader, user_password: str | None, output: Path) -> Path:
    writer = _new_writer(reader)
    for page in reader.pages:
        writer.add_page(page)
    if user_password:
        writer.encrypt(user_password, algorithm="AES-256")
    return _write(writer, output)
