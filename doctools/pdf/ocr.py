"""Make scanned PDFs searchable: add an invisible OCR text layer over each page, leaving the scan untouched."""

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import DecodedStreamObject, NameObject

from doctools import progress as progress_lines
from doctools import proc
from doctools.errors import DocToolsError

# Pages with at least this many characters of real text are treated as already searchable.
_HAS_TEXT = 20

_WINDOWS_PATHS = [
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Tesseract-OCR" / "tesseract.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
]

INSTALL_HINT = (
    "Tesseract OCR is not installed. On Windows run: winget install UB-Mannheim.TesseractOCR "
    "(or set DOCTOOLS_TESSERACT to tesseract.exe)"
)


@dataclass
class OcrResult:
    output: Path
    read: list[int] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)


def find_tesseract() -> str:
    configured = os.environ.get("DOCTOOLS_TESSERACT")
    if configured:
        if not Path(configured).is_file():
            raise DocToolsError(f"DOCTOOLS_TESSERACT points to a missing file: {configured}")
        return configured
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in _WINDOWS_PATHS:
        if candidate.is_file():
            return str(candidate)
    raise DocToolsError(INSTALL_HINT)


def _run(args: list[str], threads: int | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if threads:
        env["OMP_THREAD_LIMIT"] = str(threads)
    # Tracked, so cancelling the command also stops Tesseract (see doctools.proc).
    return proc.run(args, env=env)


def languages() -> list[str]:
    """Installed Tesseract language packs, e.g. ['eng', 'fra']."""
    result = _run([find_tesseract(), "--list-langs"])
    if result.returncode:
        raise DocToolsError(f"Tesseract failed: {result.stderr.strip()}")
    lines = (result.stdout + result.stderr).splitlines()
    return sorted(line.strip() for line in lines if line.strip() and " " not in line.strip() and line.strip() != "osd")


def _check_languages(lang: str) -> None:
    installed = set(languages())
    missing = [code for code in lang.split("+") if code not in installed]
    if missing:
        raise DocToolsError(f"Language pack not installed: {', '.join(missing)} (installed: {', '.join(sorted(installed))})")


def _text_layer(tesseract: str, image: Path, lang: str, dpi: int, threads: int) -> Path:
    """Run Tesseract on one page image; returns a PDF holding only the invisible text."""
    base = image.with_suffix("")
    result = _run(
        [tesseract, str(image), str(base), "-l", lang, "--dpi", str(dpi), "-c", "textonly_pdf=1", "pdf"],
        threads=threads,
    )
    output = base.with_suffix(".pdf")
    if result.returncode or not output.is_file():
        raise DocToolsError(f"Tesseract failed on {image.stem}: {result.stderr.strip().splitlines()[-1:] or 'no output'}")
    return output


def make_searchable(
    path: Path,
    output: Path,
    pages: Iterable[int] | None = None,
    lang: str = "eng",
    dpi: int = 300,
    redo: bool = False,
    password: str | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> OcrResult:
    import pypdfium2 as pdfium

    if not 72 <= dpi <= 600:
        raise DocToolsError("OCR DPI must be between 72 and 600")
    tesseract = find_tesseract()
    _check_languages(lang)

    reader = PdfReader(str(path))
    if reader.is_encrypted and reader.decrypt(password or "") == 0:
        raise DocToolsError(f"{path.name} is password protected; pass --password")
    total = len(reader.pages)
    wanted = sorted(set(pages)) if pages is not None else list(range(1, total + 1))
    result = OcrResult(output)

    with tempfile.TemporaryDirectory(prefix="doctools-ocr-") as tmp:
        work = Path(tmp)
        document = pdfium.PdfDocument(str(path), password=password or None)
        images: dict[int, Path] = {}
        try:
            for index, number in enumerate(wanted, start=1):
                progress_lines.report(index - 1, len(wanted), f"Preparing page {index} of {len(wanted)}")
                page = document[number - 1]
                try:
                    if not redo:
                        textpage = page.get_textpage()
                        chars = len(textpage.get_text_range().strip())
                        textpage.close()
                        # Any real text on a page without images, or plenty of it alongside a scan.
                        has_image = next(iter(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])), None)
                        if chars >= _HAS_TEXT or (chars and has_image is None):
                            result.skipped.append(number)
                            continue
                    image = page.render(scale=dpi / 72, grayscale=True).to_pil()
                finally:
                    page.close()
                images[number] = work / f"page-{number:05d}.png"
                image.save(images[number], "PNG", compress_level=1, dpi=(dpi, dpi))
        finally:
            document.close()

        # Tesseract is single-threaded per page here; run pages side by side instead.
        workers = max(1, min(len(images), (os.cpu_count() or 2) - 1, 6))
        layers: dict[int, Path] = {}
        done = 0
        pool = ThreadPoolExecutor(max_workers=workers)
        try:
            futures = {n: pool.submit(_text_layer, tesseract, img, lang, dpi, 1) for n, img in images.items()}
            for number, future in futures.items():
                layers[number] = future.result()
                done += 1
                if progress:
                    progress(done, len(images))
        except BaseException as error:
            # Cancelled or failed: drop the queued pages instead of finishing them (and on cancel, stop Tesseract).
            if isinstance(error, KeyboardInterrupt):
                proc.terminate_children()
            pool.shutdown(wait=True, cancel_futures=True)
            raise
        pool.shutdown()

        writer = PdfWriter()
        if reader.metadata:
            writer.add_metadata({k: v for k, v in reader.metadata.items() if isinstance(v, str)})
        for number, page in enumerate(reader.pages, start=1):
            added = writer.add_page(page)
            if number not in layers:
                continue
            # Pages may share one content stream (Shrink writes identical pages that way); give this page
            # its own copy so the text layer is added to this page only.
            contents = added.get_contents()
            if contents is not None:
                private = DecodedStreamObject()
                private.set_data(contents.get_data())
                added[NameObject("/Contents")] = writer._add_object(private)
            # The image was rendered upright, so make the page's rotation part of its content first.
            added.transfer_rotation_to_content()
            overlay = PdfReader(str(layers[number])).pages[0]
            box = added.mediabox
            scale_x = float(box.width) / float(overlay.mediabox.width)
            scale_y = float(box.height) / float(overlay.mediabox.height)
            added.merge_transformed_page(
                overlay, Transformation().scale(scale_x, scale_y).translate(float(box.left), float(box.bottom))
            )
            result.read.append(number)
        # Write in the temporary folder first so a cancelled run never leaves half a PDF behind.
        staged = work / "output.pdf"
        with staged.open("wb") as handle:
            writer.write(handle)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(staged, output)
    return result
