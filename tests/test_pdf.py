import json
import zipfile

import pytest
from pypdf import PdfReader

from conftest import make_text_pdf, page_texts, run


def test_info_json(text_pdf, capsys):
    assert run("pdf", "info", text_pdf, "--json") == 0
    details = json.loads(capsys.readouterr().out)
    assert details["pages"] == 5 and details["encrypted"] is False


def test_text_extracts_each_page(text_pdf, capsys):
    assert run("pdf", "text", text_pdf, "--pages", "2-3") == 0
    out = capsys.readouterr().out
    assert "Page 2" in out and "Page 3" in out and "Page 1\n" not in out


def test_remove_and_keep(tmp_path, text_pdf):
    assert run("pdf", "remove", text_pdf, "2,4-5", "-o", tmp_path / "r.pdf") == 0
    assert page_texts(tmp_path / "r.pdf") == ["Page 1", "Page 3"]
    assert run("pdf", "keep", text_pdf, "4-", "-o", tmp_path / "k.pdf") == 0
    assert page_texts(tmp_path / "k.pdf") == ["Page 4", "Page 5"]


def test_remove_everything_is_refused(tmp_path, text_pdf, capsys):
    assert run("pdf", "remove", text_pdf, "1-5", "-o", tmp_path / "none.pdf") == 1
    assert "no pages" in capsys.readouterr().err
    assert not (tmp_path / "none.pdf").exists()


def test_source_is_never_changed_and_output_not_overwritten(tmp_path, text_pdf, capsys):
    before = text_pdf.read_bytes()
    out = tmp_path / "out.pdf"
    assert run("pdf", "keep", text_pdf, "1", "-o", out) == 0
    assert run("pdf", "keep", text_pdf, "2", "-o", out) == 1
    assert "already exists" in capsys.readouterr().err
    assert page_texts(out) == ["Page 1"]
    assert run("pdf", "keep", text_pdf, "2", "-o", out, "--force") == 0
    assert page_texts(out) == ["Page 2"]
    assert text_pdf.read_bytes() == before


def test_reorder_allows_repeats(tmp_path, text_pdf):
    assert run("pdf", "reorder", text_pdf, "3,1,3", "-o", tmp_path / "o.pdf") == 0
    assert page_texts(tmp_path / "o.pdf") == ["Page 3", "Page 1", "Page 3"]


def test_rotate(tmp_path, rotated_pdf):
    reader = PdfReader(str(rotated_pdf))
    assert [p.rotation for p in reader.pages] == [90, 0, 0, 0, 0]


def test_rotate_rejects_odd_angles(tmp_path, text_pdf):
    assert run("pdf", "rotate", text_pdf, "45", "-o", tmp_path / "x.pdf") == 1


def test_merge_with_page_selections(tmp_path):
    a = make_text_pdf(tmp_path / "a.pdf", 3, "A")
    b = make_text_pdf(tmp_path / "b.pdf", 2, "B")
    out = tmp_path / "m.pdf"
    assert run("pdf", "merge", f"{a}@3", b, f"{a}@1", "-o", out) == 0
    assert page_texts(out) == ["A 3", "B 1", "B 2", "A 1"]


def test_merge_needs_two_inputs(tmp_path, text_pdf):
    assert run("pdf", "merge", text_pdf, "-o", tmp_path / "m.pdf") == 1


def test_split_every_and_ranges(tmp_path, text_pdf):
    assert run("pdf", "split", text_pdf, "--every", "2", "-o", tmp_path / "parts") == 0
    assert sorted(p.name for p in (tmp_path / "parts").iterdir()) == ["text-p1-2.pdf", "text-p3-4.pdf", "text-p5.pdf"]
    assert run("pdf", "split", text_pdf, "--ranges", "1;2-5", "--zip", "-o", tmp_path / "r") == 0
    with zipfile.ZipFile(tmp_path / "r.zip") as archive:
        assert archive.namelist() == ["text-p1.pdf", "text-p2-5.pdf"]


def test_protect_and_unlock(tmp_path, encrypted_pdf, capsys):
    assert PdfReader(str(encrypted_pdf)).is_encrypted
    assert run("pdf", "info", encrypted_pdf) == 1
    assert "password" in capsys.readouterr().err
    assert run("pdf", "unlock", encrypted_pdf, "-p", "s3cret", "-o", tmp_path / "open.pdf") == 0
    assert not PdfReader(str(tmp_path / "open.pdf")).is_encrypted
    assert page_texts(tmp_path / "open.pdf")[0] == "Page 1"


def test_wrong_password(tmp_path, encrypted_pdf):
    assert run("pdf", "unlock", encrypted_pdf, "-p", "nope", "-o", tmp_path / "x.pdf") == 1


def test_not_a_pdf(tmp_path, capsys):
    fake = tmp_path / "fake.pdf"
    fake.write_text("hello")
    assert run("pdf", "info", fake) == 1
    assert "not a readable PDF" in capsys.readouterr().err
    assert run("pdf", "info", tmp_path / "missing.pdf") == 1
