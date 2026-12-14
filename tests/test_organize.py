import json
import zipfile

from pypdf import PdfReader, PdfWriter

from conftest import make_text_pdf, page_texts, run


def make_bookmarked_pdf(path, pages=6, marks=((1, "Intro"), (3, "Chapter 1: Start?"), (5, "Appendix"))):
    """Text PDF with top-level bookmarks at the given 1-based pages (plus one nested entry)."""
    source = make_text_pdf(path.with_name("plain-" + path.name), pages)
    writer = PdfWriter(clone_from=str(source))
    parents = [writer.add_outline_item(title=title, page_number=page - 1) for page, title in marks]
    writer.add_outline_item(title="Nested section", page_number=marks[0][0], parent=parents[0])
    writer.write(path)
    return path


def test_rotate_each_applies_angles(tmp_path, text_pdf, capsys):
    out = tmp_path / "r.pdf"
    assert run("pdf", "rotate-each", text_pdf, "--angles", "1-2:90,4:180,5:-90", "-o", out) == 0
    assert [p.rotation for p in PdfReader(str(out)).pages] == [90, 90, 0, 180, 270]
    assert "rotated 4 of 5" in capsys.readouterr().out


def test_rotate_each_adds_to_existing_rotation(tmp_path, rotated_pdf):
    out = tmp_path / "r.pdf"
    assert run("pdf", "rotate-each", rotated_pdf, "--angles", "1:270,2:90", "-o", out) == 0
    assert [p.rotation for p in PdfReader(str(out)).pages][:2] == [0, 90]


def test_rotate_each_rejects_bad_specs(tmp_path, text_pdf, capsys):
    for spec in ("1-2:45", "3", "1:x", "9:90"):
        assert run("pdf", "rotate-each", text_pdf, "--angles", spec, "-o", tmp_path / "x.pdf") == 1
    err = capsys.readouterr().err
    assert "multiple of 90" in err and "pages:angle" in err and "outside" in err
    assert not (tmp_path / "x.pdf").exists()


def test_split_bookmarks_names_and_pages(tmp_path):
    source = make_bookmarked_pdf(tmp_path / "book.pdf")
    assert run("pdf", "split-bookmarks", source, "--zip", "-o", tmp_path / "parts") == 0
    with zipfile.ZipFile(tmp_path / "parts.zip") as archive:
        names = archive.namelist()
        assert names == ["01-Intro.pdf", "02-Chapter 1_ Start.pdf", "03-Appendix.pdf"]
        archive.extractall(tmp_path / "out")
    assert page_texts(tmp_path / "out" / names[0]) == ["Page 1", "Page 2"]
    assert page_texts(tmp_path / "out" / names[1]) == ["Page 3", "Page 4"]
    assert page_texts(tmp_path / "out" / names[2]) == ["Page 5", "Page 6"]


def test_split_bookmarks_front_matter_level_and_list(tmp_path, capsys):
    source = make_bookmarked_pdf(tmp_path / "book.pdf", marks=((3, "One"), (5, "Two")))
    assert run("pdf", "split-bookmarks", source, "--list", "--json") == 0
    parts = json.loads(capsys.readouterr().out)
    assert [(p["name"], p["first"], p["last"]) for p in parts] == [
        ("01-Start.pdf", 1, 2), ("02-One.pdf", 3, 4), ("03-Two.pdf", 5, 6),
    ]
    # Level 2 also splits at the nested entry (on page 4).
    assert run("pdf", "split-bookmarks", source, "--level", "2", "-o", tmp_path / "deep") == 0
    assert sorted(p.name for p in (tmp_path / "deep").iterdir()) == [
        "01-Start.pdf", "02-One.pdf", "03-Nested section.pdf", "04-Two.pdf",
    ]


def test_split_bookmarks_without_bookmarks(tmp_path, text_pdf, capsys):
    assert run("pdf", "split-bookmarks", text_pdf, "-o", tmp_path / "parts") == 1
    assert "no bookmarks" in capsys.readouterr().err
    assert not (tmp_path / "parts").exists()


def _sizes(path):
    return [(round(float(p.mediabox.width)), round(float(p.mediabox.height))) for p in PdfReader(str(path)).pages]


def test_insert_blank_at_start_middle_end(tmp_path):
    source = tmp_path / "mixed.pdf"
    writer = PdfWriter()
    writer.add_blank_page(612, 792)
    writer.add_blank_page(842, 595)
    writer.write(source)

    assert run("pdf", "insert", source, "--blank", "2", "--at", "0", "-o", tmp_path / "a.pdf") == 0
    assert _sizes(tmp_path / "a.pdf") == [(612, 792), (612, 792), (612, 792), (842, 595)]
    assert run("pdf", "insert", source, "--blank", "1", "--at", "2", "-o", tmp_path / "b.pdf") == 0
    assert _sizes(tmp_path / "b.pdf") == [(612, 792), (842, 595), (842, 595)]
    assert run("pdf", "insert", source, "--blank", "1", "--at", "1", "-o", tmp_path / "c.pdf") == 0
    assert _sizes(tmp_path / "c.pdf") == [(612, 792), (612, 792), (842, 595)]


def test_insert_blank_keeps_text_order(tmp_path, text_pdf):
    assert run("pdf", "insert", text_pdf, "--blank", "1", "--at", "end", "-o", tmp_path / "e.pdf") == 0
    assert page_texts(tmp_path / "e.pdf") == ["Page 1", "Page 2", "Page 3", "Page 4", "Page 5", ""]


def test_insert_from_other_pdf(tmp_path, text_pdf):
    other = make_text_pdf(tmp_path / "other.pdf", 4, "Other")
    out = tmp_path / "f.pdf"
    assert run("pdf", "insert", text_pdf, "--from", other, "--from-pages", "4,2-3", "--at", "2", "-o", out) == 0
    assert page_texts(out) == ["Page 1", "Page 2", "Other 4", "Other 2", "Other 3", "Page 3", "Page 4", "Page 5"]


def test_insert_duplicate(tmp_path, text_pdf):
    out = tmp_path / "d.pdf"
    assert run("pdf", "insert", text_pdf, "--duplicate", "1,4-5", "-o", out) == 0
    assert page_texts(out) == ["Page 1", "Page 1", "Page 2", "Page 3", "Page 4", "Page 4", "Page 5", "Page 5"]


def test_insert_errors(tmp_path, text_pdf, capsys):
    assert run("pdf", "insert", text_pdf, "--blank", "1", "-o", tmp_path / "x.pdf") == 1
    assert run("pdf", "insert", text_pdf, "--blank", "1", "--at", "9", "-o", tmp_path / "x.pdf") == 1
    err = capsys.readouterr().err
    assert "--at" in err and "outside 0-5" in err


def test_insert_refuses_overwrite_without_force(tmp_path, text_pdf, capsys):
    out = tmp_path / "o.pdf"
    before = text_pdf.read_bytes()
    assert run("pdf", "insert", text_pdf, "--duplicate", "1", "-o", out) == 0
    assert run("pdf", "insert", text_pdf, "--duplicate", "2", "-o", out) == 1
    assert "already exists" in capsys.readouterr().err
    assert page_texts(out)[:2] == ["Page 1", "Page 1"]
    assert run("pdf", "insert", text_pdf, "--duplicate", "2", "-o", out, "--force") == 0
    assert page_texts(out)[1:3] == ["Page 2", "Page 2"]
    assert text_pdf.read_bytes() == before
