"""Permissions (owner-password restrictions) and removal of hidden data from PDFs.

Passwords pass through these functions only as arguments; nothing here prints or logs them.
"""

from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions as P
from pypdf.generic import ArrayObject, DictionaryObject, NameObject

from doctools.errors import DocToolsError

# ---------------------------------------------------------------- permissions

# name -> (bits cleared when restricted, human label)
RESTRICTIONS: dict[str, tuple[int, str]] = {
    "print": (P.PRINT | P.PRINT_TO_REPRESENTATION, "printing"),
    "high_quality_print": (P.PRINT_TO_REPRESENTATION, "high-quality printing"),
    "copy": (P.EXTRACT, "copying text and images"),
    "edit": (P.MODIFY | P.ASSEMBLE_DOC, "editing and changing pages"),
    # Bit 6 also allows filling forms, so blocking forms has to block comments too.
    "annotate": (P.ADD_OR_MODIFY, "adding comments"),
    "forms": (P.FILL_FORM_FIELDS | P.ADD_OR_MODIFY, "filling in forms"),
}

# Flags reported by --show: name -> (bit, label)
FLAGS: dict[str, tuple[int, str]] = {
    "print": (P.PRINT, "Printing"),
    "high_quality_print": (P.PRINT_TO_REPRESENTATION, "High-quality printing"),
    "copy": (P.EXTRACT, "Copying text and images"),
    "edit": (P.MODIFY, "Editing"),
    "assemble": (P.ASSEMBLE_DOC, "Inserting, rotating or deleting pages"),
    "annotate": (P.ADD_OR_MODIFY, "Adding comments"),
    "forms": (P.FILL_FORM_FIELDS, "Filling in forms"),
    "accessibility": (P.EXTRACT_TEXT_AND_GRAPHICS, "Text extraction for accessibility"),
}


def permissions_flag(restrict: set[str]) -> P:
    unknown = restrict - RESTRICTIONS.keys()
    if unknown:
        raise DocToolsError(f"Unknown restriction: {', '.join(sorted(unknown))}")
    flag = P.all()
    for name in restrict:
        flag &= ~P(RESTRICTIONS[name][0])
    return P(flag)


def restrict(reader: PdfReader, output: Path, owner_password: str, user_password: str | None,
             restrictions: set[str]) -> Path:
    """Copy the document and encrypt it with AES-256 and the given restrictions."""
    if not owner_password:
        raise DocToolsError("An owner password is required to set permissions")
    if user_password and user_password == owner_password:
        raise DocToolsError("The open password and the owner password must be different")
    writer = PdfWriter(clone_from=reader)
    writer.encrypt(user_password or "", owner_password, permissions_flag=permissions_flag(restrictions),
                   algorithm="AES-256")
    with output.open("wb") as handle:
        writer.write(handle)
    return output


def show_permissions(path: Path, password: str | None = None) -> dict:
    """Current encryption and permission flags of a PDF (no password needed unless it has an open password)."""
    try:
        reader = PdfReader(str(path))
    except Exception as error:  # noqa: BLE001 - pypdf raises several types for broken files
        raise DocToolsError(f"{path.name} is not a readable PDF: {error}") from None
    if not reader.is_encrypted:
        return {"encrypted": False, "needs_password": False, "restricted": [], "permissions": {}}
    needs_password = PdfReader(str(path)).decrypt("") == 0
    if needs_password and (not password or reader.decrypt(password) == 0):
        raise DocToolsError(f"{path.name} is password protected; pass --password")
    bits = int(reader.user_access_permissions or 0)
    allowed = {name: bool(bits & bit) for name, (bit, _) in FLAGS.items()}
    return {
        "encrypted": True,
        "needs_password": needs_password,
        "restricted": [FLAGS[name][1] for name, ok in allowed.items() if not ok],
        "permissions": allowed,
    }


# ---------------------------------------------------------------- hidden data

SAFE = ("metadata", "xmp", "attachments", "javascript", "thumbnails")
CATEGORIES = (*SAFE, "annotations", "links", "forms")


def _get(obj, key, default=None):
    """dict.get that resolves indirect references."""
    if obj is None:
        return default
    value = obj.get(key, default)
    return value.get_object() if hasattr(value, "get_object") and value is not None else value


def _text(value) -> str:
    try:
        return str(value)
    except Exception:  # noqa: BLE001
        return repr(value)


def _is_js(action) -> bool:
    """True if this action (or any in its /Next chain) runs JavaScript."""
    seen = 0
    pending = [action]
    while pending and seen < 100:
        item = pending.pop()
        item = item.get_object() if hasattr(item, "get_object") else item
        seen += 1
        if isinstance(item, ArrayObject):
            pending.extend(item)
        elif isinstance(item, DictionaryObject):
            if _get(item, "/S") == "/JavaScript" or "/JS" in item:
                return True
            if "/Next" in item:
                pending.append(item["/Next"])
    return False


def _annots(page) -> list:
    annots = _get(page, "/Annots")
    return [a.get_object() for a in annots] if isinstance(annots, ArrayObject) else []


def _walk_fields(fields, out: list) -> None:
    for item in fields or []:
        item = item.get_object()
        out.append(item)
        if len(out) < 100000:
            _walk_fields(_get(item, "/Kids"), out)


@dataclass
class Scan:
    pages: int = 0
    metadata: dict[str, str] = field(default_factory=dict)
    xmp: int | None = None  # size in bytes when present
    attachments: list[dict] = field(default_factory=list)
    javascript: list[str] = field(default_factory=list)
    thumbnails: int = 0
    annotations: dict[str, int] = field(default_factory=dict)
    links: int = 0
    form_fields: int = 0
    revisions: int = 1
    encrypted: bool = False

    @property
    def incremental_updates(self) -> int:
        return max(0, self.revisions - 1)

    def as_dict(self) -> dict:
        return {
            "pages": self.pages,
            "encrypted": self.encrypted,
            "metadata": self.metadata,
            "xmp": {"present": self.xmp is not None, "bytes": self.xmp or 0},
            "attachments": self.attachments,
            "javascript": self.javascript,
            "thumbnails": self.thumbnails,
            "annotations": self.annotations,
            "links": self.links,
            "form_fields": self.form_fields,
            "revisions": self.revisions,
            "incremental_updates": self.incremental_updates,
        }


def _embedded_files(root) -> list[tuple[str, int]]:
    """(name, size) for each file in the /EmbeddedFiles name tree."""
    found: list[tuple[str, int]] = []
    tree = _get(_get(root, "/Names"), "/EmbeddedFiles")
    pending = [tree] if tree is not None else []
    while pending and len(found) < 10000:
        node = pending.pop()
        names = _get(node, "/Names")
        if isinstance(names, ArrayObject):
            for i in range(0, len(names) - 1, 2):
                found.append((_text(names[i]), _filespec_size(names[i + 1].get_object())))
        for kid in _get(node, "/Kids") or []:
            pending.append(kid.get_object())
    return found


def _filespec_size(spec) -> int:
    stream = _get(_get(spec, "/EF"), "/F")
    if stream is None:
        return 0
    size = _get(_get(stream, "/Params"), "/Size")
    if isinstance(size, int):
        return int(size)
    try:
        return len(stream.get_data())
    except Exception:  # noqa: BLE001
        return 0


def _js_names(root) -> list[str]:
    tree = _get(_get(root, "/Names"), "/JavaScript")
    names: list[str] = []
    pending = [tree] if tree is not None else []
    while pending and len(names) < 10000:
        node = pending.pop()
        items = _get(node, "/Names")
        if isinstance(items, ArrayObject):
            names.extend(_text(items[i]) for i in range(0, len(items) - 1, 2))
        for kid in _get(node, "/Kids") or []:
            pending.append(kid.get_object())
    return names


def scan(reader: PdfReader, raw: bytes | None = None) -> Scan:
    """What hidden data the document holds. `raw` (file bytes) lets it count saved revisions."""
    root = reader.trailer["/Root"].get_object()
    result = Scan(pages=len(reader.pages), encrypted=reader.is_encrypted)
    if raw is not None:
        result.revisions = max(1, raw.count(b"%%EOF"))

    info = reader.trailer.get("/Info")
    info = info.get_object() if info is not None else None
    if isinstance(info, DictionaryObject):
        for key, value in info.items():
            text = _text(value.get_object() if hasattr(value, "get_object") else value).strip()
            if text:
                result.metadata[key.lstrip("/")] = text
    if "/PieceInfo" in root:
        result.metadata.setdefault("PieceInfo", "private application data")

    xmp = _get(root, "/Metadata")
    if xmp is not None:
        try:
            result.xmp = len(xmp.get_data())
        except Exception:  # noqa: BLE001
            result.xmp = 0

    for name, size in _embedded_files(root):
        result.attachments.append({"name": name, "size": size, "where": "document"})

    for name in _js_names(root):
        result.javascript.append(f"Document script '{name}'")
    if _is_js(_get(root, "/OpenAction")):
        result.javascript.append("Runs when the document opens")
    if "/AA" in root:
        result.javascript.append("Document actions (on close, save or print)")

    annotation_ids = set()
    for number, page in enumerate(reader.pages, start=1):
        if "/Thumb" in page:
            result.thumbnails += 1
        if "/AA" in page:
            result.javascript.append(f"Page {number} open/close action")
        for annot in _annots(page):
            annotation_ids.add(id(annot))
            subtype = _text(_get(annot, "/Subtype", "/Unknown")).lstrip("/")
            if subtype == "Link":
                result.links += 1
            elif subtype not in ("Widget", "Popup"):
                result.annotations[subtype] = result.annotations.get(subtype, 0) + 1
            if subtype == "FileAttachment":
                spec = _get(annot, "/FS")
                name = _text(_get(spec, "/UF") or _get(spec, "/F") or "attachment") if spec is not None else "attachment"
                result.attachments.append({"name": name, "size": _filespec_size(spec), "where": f"page {number}"})
            if _is_js(_get(annot, "/A")) or "/AA" in annot:
                kind = "Link" if subtype == "Link" else "Form field" if subtype == "Widget" else subtype
                result.javascript.append(f"{kind} on page {number}")

    fields: list = []
    _walk_fields(_get(_get(root, "/AcroForm"), "/Fields"), fields)
    result.form_fields = sum(1 for f in fields if "/FT" in f)
    if any("/AA" in f and id(f) not in annotation_ids for f in fields):
        result.javascript.append("Form field calculations or validation")
    return result


def _drop_annots(page, should_drop) -> int:
    """Remove matching annotations (and the popups attached to them); returns how many matched."""
    annots = [ref for ref in (_get(page, "/Annots") or [])]
    dropped = [ref.get_object() for ref in annots if should_drop(ref.get_object())]
    if not dropped:
        return 0
    gone = {id(a) for a in dropped}
    gone |= {id(_get(a, "/Popup")) for a in dropped if "/Popup" in a}
    kept = ArrayObject(
        ref for ref in annots
        if id(ref.get_object()) not in gone and id(_get(ref.get_object(), "/Parent")) not in gone
    )
    if kept:
        page[NameObject("/Annots")] = kept
    else:
        del page["/Annots"]
    return len(dropped)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def strip(reader: PdfReader, output: Path, remove: set[str], password: str | None = None,
          raw: bytes | None = None) -> list[str]:
    """Write a fresh copy without the chosen kinds of hidden data. Returns what was removed."""
    unknown = remove - set(CATEGORIES)
    if unknown:
        raise DocToolsError(f"Unknown category: {', '.join(sorted(unknown))}")
    found = scan(reader, raw)
    writer = PdfWriter(clone_from=reader)
    root = writer._root_object
    names = _get(root, "/Names")
    removed: list[str] = []

    if "metadata" in remove:
        writer.metadata = None
        had_piece = "/PieceInfo" in root
        root.pop("/PieceInfo", None)
        for page in writer.pages:
            had_piece = page.pop("/PieceInfo", None) is not None or had_piece
        keys = [k for k in found.metadata if k != "PieceInfo"]
        if keys:
            removed.append(f"document info ({', '.join(keys)})")
        elif had_piece:
            removed.append("private application data")

    if "xmp" in remove:
        had = root.pop("/Metadata", None) is not None
        for page in writer.pages:
            had = page.pop("/Metadata", None) is not None or had
        if had:
            removed.append("XMP metadata")

    if "attachments" in remove:
        count = len(_embedded_files(root))
        if isinstance(names, DictionaryObject):
            names.pop("/EmbeddedFiles", None)
        root.pop("/AF", None)
        root.pop("/Collection", None)
        for page in writer.pages:
            count += _drop_annots(page, lambda a: _get(a, "/Subtype") == "/FileAttachment")
        if count:
            removed.append(_plural(count, "attachment"))

    if "javascript" in remove:
        count = len(_js_names(root))
        if isinstance(names, DictionaryObject):
            names.pop("/JavaScript", None)
        if _is_js(_get(root, "/OpenAction")):
            del root["/OpenAction"]
            count += 1
        if root.pop("/AA", None) is not None:
            count += 1
        for page in writer.pages:
            if page.pop("/AA", None) is not None:
                count += 1
            for annot in _annots(page):
                if _is_js(_get(annot, "/A")):
                    del annot["/A"]
                    count += 1
                if annot.pop("/AA", None) is not None:
                    count += 1
        fields: list = []
        _walk_fields(_get(_get(root, "/AcroForm"), "/Fields"), fields)
        for item in fields:
            if item.pop("/AA", None) is not None:
                count += 1
        if count:
            removed.append(_plural(count, "script"))

    if "thumbnails" in remove:
        count = sum(1 for page in writer.pages if page.pop("/Thumb", None) is not None)
        if count:
            removed.append(_plural(count, "page thumbnail"))

    if "annotations" in remove:
        keep = {"/Link", "/Widget", "/Popup"}
        count = sum(_drop_annots(page, lambda a: _get(a, "/Subtype") not in keep) for page in writer.pages)
        if count:
            removed.append(_plural(count, "comment") + " or markup")

    if "links" in remove:
        count = sum(_drop_annots(page, lambda a: _get(a, "/Subtype") == "/Link") for page in writer.pages)
        if count:
            removed.append(_plural(count, "link"))

    if "forms" in remove:
        count = found.form_fields
        for page in writer.pages:
            _drop_annots(page, lambda a: _get(a, "/Subtype") == "/Widget")
        root.pop("/AcroForm", None)
        if count:
            removed.append(_plural(count, "form field"))

    if isinstance(names, DictionaryObject) and not names:
        del root["/Names"]
    if found.incremental_updates:
        # Every output is written from scratch, so earlier saved versions never carry over.
        removed.append(_plural(found.incremental_updates, "earlier saved version"))

    # Drop everything no longer referenced so removed data does not linger in the file.
    writer.compress_identical_objects(remove_duplicates=False, remove_unreferenced=True)
    if reader.is_encrypted and password:
        writer.encrypt(password, algorithm="AES-256")
    with output.open("wb") as handle:
        writer.write(handle)
    return removed
