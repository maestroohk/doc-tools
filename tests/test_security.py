import json
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.actions import JavaScript
from pypdf.annotations import Link, Text
from pypdf.constants import UserAccessPermissions as P
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, TextStringObject

from conftest import make_text_pdf, page_texts, run

AUTHOR = "Jane Q. Secretauthor"
XMP = f"""<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>XmpOnlyCreator</dc:creator></rdf:Description>
</rdf:RDF></x:xmpmeta><?xpacket end="w"?>"""


def make_dirty_pdf(path: Path, incremental: bool = False) -> Path:
    """A PDF with every kind of hidden data the strip command knows about."""
    make_text_pdf(path, pages=2)
    writer = PdfWriter(clone_from=PdfReader(str(path)))
    writer.add_metadata({"/Author": AUTHOR, "/Creator": "Secret Word Processor", "/Title": "Draft"})
    xmp = DecodedStreamObject()
    xmp.set_data(XMP.encode("utf-8"))
    xmp[NameObject("/Type")] = NameObject("/Metadata")
    xmp[NameObject("/Subtype")] = NameObject("/XML")
    writer._root_object[NameObject("/Metadata")] = writer._add_object(xmp)
    writer.add_attachment("salaries.txt", b"Top secret salary list")
    writer.add_open_action(JavaScript("app.alert('hello');"))  # document-level script (name tree)
    writer._root_object[NameObject("/OpenAction")] = DictionaryObject({
        NameObject("/S"): NameObject("/JavaScript"), NameObject("/JS"): TextStringObject("app.alert('open');"),
    })
    writer.add_annotation(0, Text(text="Reviewer note", rect=(50, 550, 200, 650)))
    writer.add_annotation(0, Link(rect=(50, 50, 200, 100), url="https://example.com/"))
    thumb = DecodedStreamObject()
    thumb.set_data(b"\x00" * 12)
    writer.pages[1][NameObject("/Thumb")] = writer._add_object(thumb)
    writer.write(path)
    if incremental:
        updated = PdfWriter(str(path), incremental=True)
        updated.add_metadata({"/Title": "Final"})
        updated.write(path)
    return path


# ------------------------------------------------------------------ password (protect / unlock)

def test_protect_unlock_round_trip_keeps_text(tmp_path, text_pdf):
    locked, opened = tmp_path / "locked.pdf", tmp_path / "open.pdf"
    assert run("pdf", "protect", text_pdf, "-o", locked, "--", "-dash pass") == 0
    assert PdfReader(str(locked)).is_encrypted
    assert run("pdf", "unlock", locked, "--password=-dash pass", "-o", opened) == 0
    assert not PdfReader(str(opened)).is_encrypted
    assert page_texts(opened) == page_texts(text_pdf)


def test_wrong_password_message_does_not_echo_password(tmp_path, encrypted_pdf, capsys):
    assert run("pdf", "unlock", encrypted_pdf, "-p", "guessed-wrong", "-o", tmp_path / "x.pdf") == 1
    err = capsys.readouterr().err
    assert "password" in err and "guessed-wrong" not in err


# ------------------------------------------------------------------ permissions

@pytest.mark.parametrize(
    ("options", "denied", "allowed"),
    [
        (["--no-print"], P.PRINT | P.PRINT_TO_REPRESENTATION, P.EXTRACT | P.MODIFY),
        (["--low-res-print"], P.PRINT_TO_REPRESENTATION, P.PRINT | P.EXTRACT),
        (["--no-copy", "--no-edit"], P.EXTRACT | P.MODIFY | P.ASSEMBLE_DOC, P.PRINT | P.EXTRACT_TEXT_AND_GRAPHICS),
        (["--no-annotate"], P.ADD_OR_MODIFY, P.FILL_FORM_FIELDS | P.PRINT),
        (["--no-forms"], P.FILL_FORM_FIELDS | P.ADD_OR_MODIFY, P.PRINT | P.EXTRACT),
    ],
)
def test_permission_flags(tmp_path, text_pdf, options, denied, allowed):
    out = tmp_path / "r.pdf"
    assert run("pdf", "permissions", text_pdf, "--owner-password", "owner1", *options, "-o", out) == 0
    reader = PdfReader(str(out))
    assert reader.is_encrypted and reader.decrypt("") != 0
    bits = int(reader.user_access_permissions)
    assert bits & denied == 0
    assert bits & allowed == allowed


def test_owner_only_opens_without_password(tmp_path, text_pdf, capsys):
    out = tmp_path / "r.pdf"
    assert run("pdf", "permissions", text_pdf, "--owner-password", "owner1", "--no-print", "-o", out) == 0
    printed = capsys.readouterr().out
    assert "not enforced" in printed and "owner1" not in printed
    assert page_texts(out)[0] == "Page 1"
    assert PdfReader(str(out)).decrypt("owner1") != 0


def test_user_password_required_when_set(tmp_path, text_pdf):
    out = tmp_path / "r.pdf"
    assert run("pdf", "permissions", text_pdf, "--owner-password", "owner1", "--user-password", "open1",
               "--no-copy", "-o", out) == 0
    assert PdfReader(str(out)).decrypt("") == 0
    assert page_texts(out, "open1")[0] == "Page 1"
    assert run("pdf", "permissions", out, "--show") == 1
    assert run("pdf", "permissions", out, "--show", "-p", "open1") == 0


def test_show_reports_flags(tmp_path, text_pdf, capsys):
    out = tmp_path / "r.pdf"
    assert run("pdf", "permissions", text_pdf, "--owner-password", "o", "--no-print", "--no-copy", "-o", out) == 0
    capsys.readouterr()
    assert run("pdf", "permissions", out, "--show", "--json") == 0
    details = json.loads(capsys.readouterr().out)
    assert details["encrypted"] and not details["needs_password"]
    assert details["permissions"]["print"] is False and details["permissions"]["copy"] is False
    assert details["permissions"]["edit"] is True
    assert "Printing" in details["restricted"]


def test_show_unencrypted_says_none(text_pdf, capsys):
    assert run("pdf", "permissions", text_pdf, "--show") == 0
    assert "No restrictions" in capsys.readouterr().out
    assert run("pdf", "permissions", text_pdf, "--show", "--json") == 0
    assert json.loads(capsys.readouterr().out)["restricted"] == []


def test_permissions_needs_owner_password_and_a_restriction(tmp_path, text_pdf, capsys):
    assert run("pdf", "permissions", text_pdf, "--no-print", "-o", tmp_path / "a.pdf") == 1
    assert run("pdf", "permissions", text_pdf, "--owner-password", "o", "-o", tmp_path / "b.pdf") == 1
    assert not (tmp_path / "a.pdf").exists() and not (tmp_path / "b.pdf").exists()


# ------------------------------------------------------------------ strip (remove hidden data)

def scan(path, capsys) -> dict:
    capsys.readouterr()
    assert run("pdf", "strip", path, "--scan", "--json") == 0
    return json.loads(capsys.readouterr().out)


def test_scan_finds_everything(tmp_path, capsys):
    dirty = make_dirty_pdf(tmp_path / "dirty.pdf")
    before = dirty.read_bytes()
    found = scan(dirty, capsys)
    assert found["metadata"]["Author"] == AUTHOR
    assert found["xmp"]["present"]
    assert [a["name"] for a in found["attachments"]] == ["salaries.txt"]
    assert found["attachments"][0]["size"] == len(b"Top secret salary list")
    assert any("opens" in item for item in found["javascript"])
    assert any("Document script" in item for item in found["javascript"])
    assert found["annotations"] == {"Text": 1}
    assert found["links"] == 1
    assert found["thumbnails"] == 1
    assert dirty.read_bytes() == before


def test_strip_all_removes_safe_set_and_keeps_links(tmp_path, capsys):
    dirty = make_dirty_pdf(tmp_path / "dirty.pdf", incremental=True)
    assert scan(dirty, capsys)["incremental_updates"] >= 1
    out = tmp_path / "clean.pdf"
    assert run("pdf", "strip", dirty, "--all", "-o", out) == 0
    printed = capsys.readouterr().out
    assert "XMP" in printed and "attachment" in printed and "script" in printed
    found = scan(out, capsys)
    assert not any(k in found["metadata"] for k in ("Author", "Creator", "Title"))
    assert not found["xmp"]["present"]
    assert found["attachments"] == [] and found["javascript"] == [] and found["thumbnails"] == 0
    assert found["links"] == 1 and found["annotations"] == {"Text": 1}
    assert found["revisions"] == 1
    data = out.read_bytes()
    for secret in (AUTHOR.encode(), b"XmpOnlyCreator", b"Secret Word Processor", b"app.alert", b"salaries"):
        assert secret not in data
    assert page_texts(out) == ["Page 1", "Page 2"]


def test_strip_annotations_and_links(tmp_path, capsys):
    dirty = make_dirty_pdf(tmp_path / "dirty.pdf")
    out = tmp_path / "a.pdf"
    assert run("pdf", "strip", dirty, "--annotations", "-o", out) == 0
    found = scan(out, capsys)
    assert found["annotations"] == {} and found["links"] == 1
    assert found["metadata"]["Author"] == AUTHOR  # only what was asked for is removed
    assert run("pdf", "strip", dirty, "--links", "-o", tmp_path / "b.pdf") == 0
    assert scan(tmp_path / "b.pdf", capsys)["links"] == 0


def test_strip_clean_file_and_encrypted_input(tmp_path, text_pdf, encrypted_pdf, capsys):
    assert run("pdf", "strip", text_pdf, "--javascript", "-o", tmp_path / "c.pdf") == 0
    assert "nothing" in capsys.readouterr().out
    assert run("pdf", "strip", encrypted_pdf, "-o", tmp_path / "e.pdf") == 1
    assert run("pdf", "strip", encrypted_pdf, "-p", "s3cret", "-o", tmp_path / "e.pdf") == 0
    assert PdfReader(str(tmp_path / "e.pdf")).is_encrypted
    assert page_texts(tmp_path / "e.pdf", "s3cret")[0] == "Page 1"
