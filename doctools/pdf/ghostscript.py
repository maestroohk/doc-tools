"""Locate and run Ghostscript (gs / gswin64c), the engine behind the PDF/A conversion."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from doctools.errors import DocToolsError

_NAMES = ["gswin64c", "gswin32c", "gs"] if sys.platform == "win32" else ["gs"]
_WINDOWS_ROOTS = [
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "gs",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "gs",
]

if sys.platform == "win32":
    INSTALL_HINT = (
        "Ghostscript is not installed. On Windows run: winget install ArtifexSoftware.GhostScript "
        "(or set DOCTOOLS_GHOSTSCRIPT to gswin64c.exe)"
    )
else:
    INSTALL_HINT = (
        "Ghostscript is not installed. Install it with: sudo apt install ghostscript "
        "(or set DOCTOOLS_GHOSTSCRIPT to the gs program)"
    )


def _version_key(folder: Path) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", folder.name)) or (0,)


def find_ghostscript() -> str:
    configured = os.environ.get("DOCTOOLS_GHOSTSCRIPT")
    if configured:
        if not Path(configured).is_file():
            raise DocToolsError(f"DOCTOOLS_GHOSTSCRIPT points to a missing file: {configured}")
        return configured
    for name in _NAMES:
        found = shutil.which(name)
        if found:
            return found
    for root in _WINDOWS_ROOTS:
        if not root.is_dir():
            continue
        # C:\Program Files\gs\gs10.02.1\bin\gswin64c.exe; the newest version wins.
        for folder in sorted((p for p in root.iterdir() if p.is_dir()), key=_version_key, reverse=True):
            for name in ("gswin64c.exe", "gswin32c.exe"):
                candidate = folder / "bin" / name
                if candidate.is_file():
                    return str(candidate)
    raise DocToolsError(INSTALL_HINT)


def run(args: list[str]) -> subprocess.CompletedProcess:
    """Run Ghostscript with `args` (the program is located automatically)."""
    return subprocess.run(
        [find_ghostscript(), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def version() -> str:
    result = run(["--version"])
    if result.returncode:
        raise DocToolsError(f"Ghostscript failed to start: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout.strip()


def icc_profile(name: str) -> Path | None:
    """A colour profile shipped with Ghostscript (e.g. 'srgb.icc'), found next to the program."""
    program = Path(find_ghostscript()).resolve()
    bases = [program.parent.parent, program.parent, Path("/usr/share/ghostscript"), Path("/usr/local/share/ghostscript")]
    for base in bases:
        direct = base / "iccprofiles" / name
        if direct.is_file():
            return direct
        if base.is_dir() and base.name == "ghostscript":
            # Linux packages: /usr/share/ghostscript/<version>/iccprofiles
            for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=_version_key, reverse=True):
                if (folder / "iccprofiles" / name).is_file():
                    return folder / "iccprofiles" / name
    for extra in (Path("/usr/share/color/icc/ghostscript") / name,):
        if extra.is_file():
            return extra
    return None


def ps_string(value: str) -> str:
    """A PostScript string literal: backslashes and parentheses escaped."""
    return "(" + value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"
