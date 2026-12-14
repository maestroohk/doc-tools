import json
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from conftest import make_scanned_pdf, run
from doctools.pdf import compare

TOPICS = {
    "title": "This service agreement explains how the supplier delivers support to the customer every month",
    "payment": "Payment is due net 30 days after the invoice date and late payments carry interest charges",
    "scope": "The scope covers installation maintenance upgrades and training for staff at every office location",
    "removed": "Warranty claims must be filed in writing within ninety days and include the original receipt",
    "term": "This agreement starts on signature and runs for two years unless either party ends it early",
    "inserted": "Confidential information shared under this contract stays private and protected by both sides",
    "drawing": "The site plan below shows where the equipment will be placed inside the main building hall",
}
EXTRA = "A new paragraph about data protection was added here so readers know how personal records are kept"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _lines(text: str, width: int = 60) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + len(word) + 1 > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return lines + [line]


def make_doc(path: Path, pages: list[dict]) -> Path:
    """Text pages: each dict has 'heading', 'body' (wrapped into lines) and an optional 'box' drawing."""
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    }))
    for spec in pages:
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
        })
        ops = [f"BT /F1 20 Tf 72 720 Td ({_escape(spec['heading'])}) Tj ET"]
        y = 680
        for paragraph in spec["body"]:
            for line in _lines(paragraph):
                ops.append(f"BT /F1 12 Tf 72 {y} Td ({_escape(line)}) Tj ET")
                y -= 16
            y -= 10
        if spec.get("box"):
            x, by, w, h = spec["box"]
            ops.append(f"0.2 0.3 0.8 rg {x} {by} {w} {h} re f")
        stream = DecodedStreamObject()
        stream.set_data(" ".join(ops).encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)
    return path


def _page(topic: str, heading: str, body: str | None = None, extra: list[str] | None = None, box=None) -> dict:
    text = body or TOPICS[topic]
    return {"heading": heading, "body": [text, text + " again"] + (extra or []), "box": box}


def old_version(path: Path) -> Path:
    return make_doc(path, [
        _page("title", "Service agreement"),
        _page("payment", "Payment terms"),
        _page("scope", "Scope of work"),
        _page("removed", "Warranty"),
        _page("term", "Term and ending"),
        _page("drawing", "Site plan", box=(100, 200, 120, 80)),
    ])


def new_version(path: Path) -> Path:
    return make_doc(path, [
        _page("title", "Service agreement"),
        _page("payment", "Payment terms", body=TOPICS["payment"].replace("net 30 days", "net 45 days")),
        _page("scope", "Scope of work", extra=[EXTRA]),
        _page("term", "Term and ending"),
        _page("inserted", "Confidentiality"),
        _page("drawing", "Site plan", box=(350, 200, 120, 80)),
    ])


@pytest.fixture
def versions(tmp_path):
    return old_version(tmp_path / "old.pdf"), new_version(tmp_path / "new.pdf")


def _result(old, new, **kwargs) -> dict:
    with compare.Comparison(old, new, **kwargs) as comparison:
        return comparison.result


def test_alignment_pairs_added_removed(versions):
    result = _result(*versions)
    assert [(p["old"], p["new"]) for p in result["pairs"]] == [(1, 1), (2, 2), (3, 3), (5, 4), (6, 6)]
    assert result["added"] == [5]
    assert result["removed"] == [4]
    assert result["summary"] == {"pages_old": 6, "pages_new": 6, "changed": 3, "added": 1, "removed": 1, "unchanged": 2}
    changed = {p["old"] for p in result["pairs"] if p["changed"]}
    assert changed == {2, 3, 6}


def test_word_change_with_boxes(versions):
    result = _result(*versions)
    pair = next(p for p in result["pairs"] if p["old"] == 2)
    text = pair["text"]
    assert [r["text"] for r in text["deleted"]] == ["30", "30"]
    assert [r["text"] for r in text["inserted"]] == ["45", "45"]
    assert text["words"] == 2
    x0, top, x1, bottom = text["deleted"][0]["box"]
    # First body line is at y=680 (of 792) with 12pt text: about 13% from the top, right of the margin.
    assert 72 / 612 < x0 < x1 < 0.9
    assert 0.11 < top < bottom < 0.16
    assert text["inserted"][0]["box"][1] == pytest.approx(top, abs=0.01)
    assert pair["similarity"] > 0.9


def test_paragraph_added(versions):
    result = _result(*versions)
    pair = next(p for p in result["pairs"] if p["old"] == 3)
    assert pair["text"]["deleted"] == []
    assert [r["text"] for r in pair["text"]["inserted"]] == [EXTRA]
    run_ = pair["text"]["inserted"][0]
    assert len(run_["boxes"]) == len(_lines(EXTRA))  # one box per line
    assert run_["box"][1] > 0.15  # below the existing paragraphs


def test_visual_diff_finds_drawing_and_ignores_identical(versions):
    result = _result(*versions)
    pairs = {p["old"]: p for p in result["pairs"]}
    assert pairs[1]["visual"] == {"percent": 0.0, "boxes": [], "other": 0}
    drawing = pairs[6]
    assert drawing["text"]["changes"] == []
    assert drawing["visual"]["percent"] > 1
    boxes = drawing["visual"]["boxes"]
    assert len(boxes) == 2  # where the shape was and where it is now
    left, right = boxes if boxes[0][0] < boxes[1][0] else boxes[::-1]
    assert left[0] == pytest.approx(100 / 612, abs=0.02) and right[0] == pytest.approx(350 / 612, abs=0.02)
    assert left[1] == pytest.approx(1 - 280 / 792, abs=0.02) and left[3] == pytest.approx(1 - 200 / 792, abs=0.02)
    assert drawing["visual"]["other"] == 2


def test_modes(versions):
    text_only = _result(*versions, mode="text")
    assert all(p["visual"] is None for p in text_only["pairs"])
    assert {p["old"] for p in text_only["pairs"] if p["changed"]} == {2, 3}
    visual_only = _result(*versions, mode="visual")
    assert all(p["text"] is None for p in visual_only["pairs"])
    assert {p["old"] for p in visual_only["pairs"] if p["changed"]} == {2, 3, 6}


def test_identical_files(tmp_path, capsys):
    old = old_version(tmp_path / "a.pdf")
    copy = old_version(tmp_path / "b.pdf")
    assert run("pdf", "compare", old, copy) == 0
    out = capsys.readouterr().out
    assert "No differences found" in out
    result = _result(old, copy)
    assert result["identical"] and result["summary"]["unchanged"] == 6


def test_text_summary(versions, capsys):
    assert run("pdf", "compare", *versions) == 0
    out = capsys.readouterr().out
    assert "Page 2 → 2: 2 words changed: 'net 30 days' → 'net 45 days'\n" in out
    assert "Page 3 → 3: 17 words added" in out
    assert "Page 4 removed" in out
    assert "Page 5 added" in out
    assert "Page 6 → 6: visual change in 2 areas" in out
    assert "Pages 1, 5 unchanged" in out
    lines = out.splitlines()
    assert lines.index("Page 4 removed") < lines.index("Page 5 added")


def test_json_schema(versions, capsys):
    assert run("pdf", "compare", *versions, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data["summary"]) == {"pages_old", "pages_new", "changed", "added", "removed", "unchanged"}
    assert data["added"] == [5] and data["removed"] == [4]
    for pair in data["pairs"]:
        assert {"old", "new", "similarity", "text", "visual"} <= set(pair)
        assert {"inserted", "deleted"} <= set(pair["text"])
        assert {"percent", "boxes"} <= set(pair["visual"])
        for item in pair["text"]["inserted"] + pair["text"]["deleted"]:
            assert isinstance(item["text"], str) and len(item["box"]) == 4
            assert all(0 <= v <= 1 for v in item["box"])


def test_report_pdf(versions, tmp_path, capsys):
    report = tmp_path / "out" / "report.pdf"
    assert run("pdf", "compare", *versions, "--report", report) == 0
    out = capsys.readouterr().out
    assert f"Saved {report}" in out
    reader = PdfReader(str(report))
    # Summary, 3 changed pairs, one page holding the added and the removed page.
    assert len(reader.pages) == 5
    first = reader.pages[0].extract_text()
    assert "Comparison report" in first and "Page 4 removed" in first
    assert "Page 2 -> 2" in reader.pages[1].extract_text()
    # Refuses to overwrite without --force.
    assert run("pdf", "compare", *versions, "--report", report) == 1
    assert run("pdf", "compare", *versions, "--report", report, "--force") == 0


def test_report_for_identical_files(tmp_path):
    old = old_version(tmp_path / "a.pdf")
    report = tmp_path / "r.pdf"
    assert run("pdf", "compare", old, old, "--report", report) == 0
    assert len(PdfReader(str(report)).pages) == 1


def test_passwords(versions, tmp_path, capsys):
    old, new = versions
    locked_old, locked_new = tmp_path / "lo.pdf", tmp_path / "ln.pdf"
    assert run("pdf", "protect", old, "first", "-o", locked_old) == 0
    assert run("pdf", "protect", new, "second", "-o", locked_new) == 0
    capsys.readouterr()
    assert run("pdf", "compare", locked_old, locked_new) == 1
    assert "--password-old" in capsys.readouterr().err
    assert run("pdf", "compare", locked_old, locked_new, "--password-old", "first", "--password-new", "nope") == 1
    assert "Wrong password" in capsys.readouterr().err
    assert run("pdf", "compare", locked_old, locked_new, "--password-old=first", "--password-new=second", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["changed"] == 3 and data["added"] == [5]


def test_scanned_pages_align_visually(tmp_path):
    old = make_scanned_pdf(tmp_path / "a.pdf", pages=3)
    # Same scan with the middle page removed.
    reader = PdfReader(str(old))
    writer = PdfWriter()
    writer.add_page(reader.pages[0])
    writer.add_page(reader.pages[2])
    new = tmp_path / "b.pdf"
    writer.write(new)
    result = _result(old, new)
    assert [(p["old"], p["new"]) for p in result["pairs"]] == [(1, 1), (3, 2)]
    assert result["removed"] == [2]
    assert all(not p["changed"] for p in result["pairs"])


def test_user_errors(versions, tmp_path, capsys):
    old, _ = versions
    assert run("pdf", "compare", old, tmp_path / "missing.pdf") == 1
    assert "not found" in capsys.readouterr().err
    assert run("pdf", "compare", old, old, "--dpi", "5") == 1
    assert "--dpi" in capsys.readouterr().err
    assert run("pdf", "compare", old, old, "--report", old) == 1
