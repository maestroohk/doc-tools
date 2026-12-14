import json
import zipfile
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

from doctools.pdf import forms
from tests.conftest import make_text_pdf, run


def _name(value: str) -> NameObject:
    return NameObject(value)


def _rect(*values) -> ArrayObject:
    return ArrayObject(FloatObject(v) for v in values)


def _stream(writer: PdfWriter, data: bytes, width: float, height: float):
    stream = DecodedStreamObject()
    stream.set_data(data)
    stream.update({
        _name("/Type"): _name("/XObject"),
        _name("/Subtype"): _name("/Form"),
        _name("/BBox"): _rect(0, 0, width, height),
    })
    return writer._add_object(stream)


def make_form_pdf(path: Path) -> Path:
    """Two pages with real AcroForm fields of every common kind."""
    writer = PdfWriter()
    pages = [writer.add_blank_page(612, 792) for _ in range(2)]
    helv = writer._add_object(DictionaryObject({
        _name("/Type"): _name("/Font"),
        _name("/Subtype"): _name("/Type1"),
        _name("/BaseFont"): _name("/Helvetica"),
        _name("/Encoding"): _name("/WinAnsiEncoding"),
    }))
    fields = ArrayObject()

    def widget(page_index: int, rect, extra: dict | None = None) -> DictionaryObject:
        annotation = DictionaryObject({
            _name("/Type"): _name("/Annot"),
            _name("/Subtype"): _name("/Widget"),
            _name("/Rect"): _rect(*rect),
            _name("/F"): NumberObject(4),
            _name("/P"): pages[page_index].indirect_reference,
        })
        annotation.update(extra or {})
        return annotation

    def attach(page_index: int, ref) -> None:
        page = pages[page_index]
        if "/Annots" not in page:
            page[_name("/Annots")] = ArrayObject()
        page["/Annots"].append(ref)

    def simple(name, ft, rect, page_index=0, **entries):
        """A field merged with its single widget."""
        annotation = widget(page_index, rect)
        annotation.update({_name("/FT"): _name(ft), _name("/T"): TextStringObject(name)})
        for key, value in entries.items():
            annotation[_name(f"/{key}")] = value
        ref = writer._add_object(annotation)
        attach(page_index, ref)
        fields.append(ref)
        return ref

    simple("name", "/Tx", (72, 700, 372, 724), TU=TextStringObject("Full name"), Ff=NumberObject(2))
    simple("address", "/Tx", (72, 600, 372, 680), Ff=NumberObject(4096))
    simple("ref", "/Tx", (400, 700, 540, 724), Ff=NumberObject(1), V=TextStringObject("A-1"))
    simple("zip", "/Tx", (400, 650, 540, 674), MaxLen=NumberObject(5))
    simple(
        "country", "/Ch", (72, 550, 272, 574), Ff=NumberObject(1 << 17),
        Opt=ArrayObject(TextStringObject(v) for v in ("Uganda", "Kenya", "Tanzania")),
        TU=TextStringObject("Country of birth"),
    )
    simple(
        "langs", "/Ch", (300, 500, 450, 560), Ff=NumberObject(1 << 21),
        Opt=ArrayObject(ArrayObject([TextStringObject(v), TextStringObject(l)]) for v, l in (("en", "English"), ("fr", "French"))),
    )

    # Checkbox with on/off appearances.
    on = _stream(writer, b"0 g 2 2 14 14 re f", 18, 18)
    off = _stream(writer, b"", 18, 18)
    simple(
        "agree", "/Btn", (72, 500, 90, 518), V=_name("/Off"), AS=_name("/Off"),
        AP=DictionaryObject({_name("/N"): DictionaryObject({_name("/Yes"): on, _name("/Off"): off})}),
    )

    # Radio group with three widgets.
    radio = DictionaryObject({
        _name("/FT"): _name("/Btn"),
        _name("/T"): TextStringObject("color"),
        _name("/Ff"): NumberObject((1 << 15) | (1 << 14)),
        _name("/V"): _name("/Off"),
    })
    radio_ref = writer._add_object(radio)
    kids = ArrayObject()
    for i, state in enumerate(("Red", "Green", "Blue")):
        kid = widget(0, (72 + 30 * i, 450, 90 + 30 * i, 468), {
            _name("/Parent"): radio_ref,
            _name("/AS"): _name("/Off"),
            _name("/AP"): DictionaryObject({
                _name("/N"): DictionaryObject({_name(f"/{state}"): on, _name("/Off"): off}),
            }),
        })
        kid_ref = writer._add_object(kid)
        attach(0, kid_ref)
        kids.append(kid_ref)
    radio[_name("/Kids")] = kids
    fields.append(radio_ref)

    # Hierarchical name: person.email
    person = DictionaryObject({_name("/T"): TextStringObject("person")})
    person_ref = writer._add_object(person)
    email = widget(0, (72, 400, 372, 424), {
        _name("/FT"): _name("/Tx"),
        _name("/T"): TextStringObject("email"),
        _name("/Parent"): person_ref,
    })
    email_ref = writer._add_object(email)
    attach(0, email_ref)
    person[_name("/Kids")] = ArrayObject([email_ref])
    fields.append(person_ref)

    # One field, two widgets on two pages.
    initials = DictionaryObject({_name("/FT"): _name("/Tx"), _name("/T"): TextStringObject("initials")})
    initials_ref = writer._add_object(initials)
    initial_kids = ArrayObject()
    for page_index in (0, 1):
        kid_ref = writer._add_object(widget(page_index, (500, 50, 560, 74), {_name("/Parent"): initials_ref}))
        attach(page_index, kid_ref)
        initial_kids.append(kid_ref)
    initials[_name("/Kids")] = initial_kids
    fields.append(initials_ref)

    # A link annotation that flattening must keep.
    attach(1, writer._add_object(DictionaryObject({
        _name("/Type"): _name("/Annot"),
        _name("/Subtype"): _name("/Link"),
        _name("/Rect"): _rect(72, 72, 200, 90),
        _name("/A"): DictionaryObject({_name("/S"): _name("/URI"), _name("/URI"): TextStringObject("https://example.com")}),
    })))

    writer.root_object[_name("/AcroForm")] = writer._add_object(DictionaryObject({
        _name("/Fields"): fields,
        _name("/DA"): TextStringObject("/Helv 0 Tf 0 g"),
        _name("/DR"): DictionaryObject({_name("/Font"): DictionaryObject({_name("/Helv"): helv})}),
    }))
    writer.write(path)
    return path


@pytest.fixture
def form_pdf(tmp_path: Path) -> Path:
    return make_form_pdf(tmp_path / "form.pdf")


def _fields(path: Path) -> dict[str, forms.Field]:
    return {f.name: f for f in forms.read_form(PdfReader(str(path))).fields}


def _write_json(path: Path, data) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _render(path: Path, page: int = 0, scale: float = 2.0):
    """Render with pdfium drawing form widgets from their stored appearance streams only.

    /NeedAppearances is switched off in a copy first, so pdfium can't build its own appearances and
    the pixels prove the file carries visible appearances for every viewer.
    """
    import pypdfium2 as pdfium

    copy = path.with_name(f"{path.stem}-render.pdf")
    writer = PdfWriter(clone_from=PdfReader(str(path)))
    acro = writer.root_object.get("/AcroForm")
    if acro is not None:
        acro.get_object()[_name("/NeedAppearances")] = BooleanObject(False)
    writer.write(copy)
    doc = pdfium.PdfDocument(str(copy))
    try:
        doc.init_forms()
        return doc[page].render(scale=scale, may_draw_forms=True).to_pil().convert("L")
    finally:
        doc.close()


def _dark_pixels(image, rect, page_height: float = 792, scale: float = 2.0) -> int:
    x1, y1, x2, y2 = rect
    box = (int(x1 * scale), int((page_height - y2) * scale), int(x2 * scale), int((page_height - y1) * scale))
    crop = image.crop(box)
    return sum(1 for p in (crop.get_flattened_data() if hasattr(crop, "get_flattened_data") else crop.getdata()) if p < 128)


# ---------------------------------------------------------------------------------------------------


def test_lists_fields(form_pdf, capsys):
    assert run("pdf", "form-fields", form_pdf, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    by_name = {f["name"]: f for f in data["fields"]}
    assert data["xfa"] == "none"
    assert list(by_name) == ["name", "address", "ref", "zip", "country", "langs", "agree", "color", "person.email", "initials"]
    assert {n: f["type"] for n, f in by_name.items()} == {
        "name": "text", "address": "multiline text", "ref": "text", "zip": "text", "country": "dropdown",
        "langs": "list box", "agree": "checkbox", "color": "radio group", "person.email": "text", "initials": "text",
    }
    assert by_name["name"]["label"] == "Full name" and by_name["name"]["required"]
    assert by_name["ref"]["read_only"] and by_name["ref"]["value"] == "A-1"
    assert by_name["zip"]["max_length"] == 5
    assert [o["value"] for o in by_name["country"]["options"]] == ["Uganda", "Kenya", "Tanzania"]
    assert by_name["langs"]["options"][1] == {"value": "fr", "label": "French"}
    assert by_name["langs"]["multi_select"] and by_name["langs"]["value"] == []
    assert [o["value"] for o in by_name["color"]["options"]] == ["Red", "Green", "Blue"]
    assert by_name["agree"]["options"] == [{"value": "Yes", "label": "Yes"}] and by_name["agree"]["value"] is False
    assert by_name["initials"]["pages"] == [1, 2] and len(by_name["initials"]["widgets"]) == 2
    left, top, width, height = by_name["name"]["widgets"][0]["rect"]
    assert left == pytest.approx(72 / 612, abs=1e-4)
    assert top == pytest.approx((792 - 724) / 792, abs=1e-4)
    assert width == pytest.approx(300 / 612, abs=1e-4)
    assert height == pytest.approx(24 / 792, abs=1e-4)


def test_lists_fields_as_text(form_pdf, capsys):
    assert run("pdf", "form-fields", form_pdf) == 0
    out = capsys.readouterr().out
    assert "10 fields" in out
    assert 'name  "Full name"' in out
    assert "Options: Uganda, Kenya, Tanzania" in out


def test_rect_follows_page_rotation(form_pdf, tmp_path):
    rotated = tmp_path / "rotated.pdf"
    writer = PdfWriter(clone_from=PdfReader(str(form_pdf)))
    writer.pages[0].rotate(90)
    writer.write(rotated)
    left, top, width, height = _fields(rotated)["name"].widgets[0].rect
    # Turned clockwise: the field near the top-left now sits near the top-right, standing up.
    assert left == pytest.approx(700 / 792, abs=1e-4)
    assert top == pytest.approx(72 / 612, abs=1e-4)
    assert (width, height) == (pytest.approx(24 / 792, abs=1e-4), pytest.approx(300 / 612, abs=1e-4))


def test_fills_every_kind(form_pdf, tmp_path, capsys):
    values = _write_json(tmp_path / "v.json", {
        "name": "Ada Lovelace",
        "address": "12 Analytical Row\nLondon",
        "zip": "12345",
        "country": "kenya",
        "langs": ["en", "French"],
        "agree": True,
        "color": "Green",
        "person.email": "ada@example.com",
        "initials": "AL",
    })
    out = tmp_path / "out.pdf"
    assert run("pdf", "fill-form", form_pdf, "--data", values, "-o", out) == 0
    assert capsys.readouterr().out.strip() == f"Saved {out} (filled 9 fields)"
    fields = _fields(out)
    assert fields["name"].value == "Ada Lovelace"
    assert fields["address"].value == "12 Analytical Row\nLondon"
    assert fields["country"].value == "Kenya"
    assert fields["langs"].value == ["en", "fr"]
    assert fields["agree"].value is True
    assert fields["color"].value == "Green"
    assert fields["person.email"].value == "ada@example.com"
    assert fields["initials"].value == "AL"
    assert fields["ref"].value == "A-1"
    reader = PdfReader(str(out))
    assert reader.trailer["/Root"]["/AcroForm"]["/NeedAppearances"] == True  # noqa: E712 (a pypdf BooleanObject)
    states = [w.annotation["/AS"] for w in fields["color"].widgets]
    assert states == ["/Off", "/Green", "/Off"]
    assert fields["agree"].widgets[0].annotation["/AS"] == "/Yes"


def test_filled_text_is_visible(form_pdf, tmp_path):
    out = tmp_path / "out.pdf"
    values = _write_json(tmp_path / "v.json", {"name": "Ada Lovelace", "initials": "AL", "agree": "yes"})
    assert run("pdf", "fill-form", form_pdf, "--data", values, "-o", out) == 0
    blank = _render(form_pdf)
    filled = _render(out)
    assert _dark_pixels(blank, (72, 700, 372, 724)) == 0
    assert _dark_pixels(filled, (72, 700, 372, 724)) > 50
    assert _dark_pixels(filled, (72, 500, 90, 518)) > 50
    assert _dark_pixels(_render(out, page=1), (500, 50, 560, 74)) > 20  # the second widget, on page 2


def test_checkbox_and_radio_can_be_cleared(form_pdf, tmp_path):
    first, second = tmp_path / "1.pdf", tmp_path / "2.pdf"
    assert run("pdf", "fill-form", form_pdf, "--data", _write_json(tmp_path / "a.json", {"agree": "Yes", "color": "blue"}), "-o", first) == 0
    assert _fields(first)["color"].value == "Blue"
    assert run("pdf", "fill-form", first, "--data", _write_json(tmp_path / "b.json", {"agree": False, "color": ""}), "-o", second) == 0
    fields = _fields(second)
    assert fields["agree"].value is False and fields["color"].value is None


def test_unknown_field_suggests_close_match(form_pdf, tmp_path, capsys):
    values = _write_json(tmp_path / "v.json", {"nmae": "Ada"})
    assert run("pdf", "fill-form", form_pdf, "--data", values, "-o", tmp_path / "out.pdf") != 0
    err = capsys.readouterr().err
    assert "No field named 'nmae'" in err and "'name'" in err
    assert not (tmp_path / "out.pdf").exists()


@pytest.mark.parametrize(
    "values, message",
    [
        ({"country": "Narnia"}, "not an option of 'country'"),
        ({"color": "Purple"}, "not an option of 'color'"),
        ({"ref": "B-2"}, "read-only"),
        ({"zip": "123456"}, "at most 5 characters"),
        ({"agree": "maybe"}, "checkbox"),
    ],
)
def test_invalid_values(form_pdf, tmp_path, capsys, values, message):
    assert run("pdf", "fill-form", form_pdf, "--data", _write_json(tmp_path / "v.json", values), "-o", tmp_path / "o.pdf") != 0
    assert message in capsys.readouterr().err


def test_flatten_bakes_values_into_page(form_pdf, tmp_path, capsys):
    out = tmp_path / "flat.pdf"
    values = _write_json(tmp_path / "v.json", {"name": "Ada Lovelace", "agree": True, "initials": "AL"})
    assert run("pdf", "fill-form", form_pdf, "--data", values, "-o", out, "--flatten") == 0
    assert "filled 3 fields; flattened" in capsys.readouterr().out
    reader = PdfReader(str(out))
    assert "/AcroForm" not in reader.trailer["/Root"]
    for page in reader.pages:
        assert all(a.get_object()["/Subtype"] != "/Widget" for a in page.get("/Annots", []))
    assert [a.get_object()["/Subtype"] for a in reader.pages[1]["/Annots"]] == ["/Link"]
    assert "Ada Lovelace" in reader.pages[0].extract_text()
    assert "AL" in reader.pages[1].extract_text()
    assert _dark_pixels(_render(out), (72, 700, 372, 724)) > 50
    assert _dark_pixels(_render(out), (72, 500, 90, 518)) > 50


def test_pdf_without_form(text_pdf, tmp_path, capsys):
    assert run("pdf", "form-fields", text_pdf, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["fields"] == [] and "Fill & sign" in data["note"]
    assert run("pdf", "form-fields", text_pdf) == 0
    assert "no form fields" in capsys.readouterr().out
    assert run("pdf", "fill-form", text_pdf, "--data", _write_json(tmp_path / "v.json", {"a": "b"})) != 0
    assert "no form fields" in capsys.readouterr().err


def test_xfa_only_form_is_explained(tmp_path, capsys):
    path = make_text_pdf(tmp_path / "xfa.pdf", pages=1)
    writer = PdfWriter(clone_from=PdfReader(str(path)))
    writer.root_object[_name("/AcroForm")] = DictionaryObject({
        _name("/Fields"): ArrayObject(),
        _name("/XFA"): TextStringObject("<xdp/>"),
    })
    writer.write(path)
    assert run("pdf", "form-fields", path, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["xfa"] == "only" and "XFA" in data["note"]
    assert run("pdf", "fill-form", path, "--data", _write_json(tmp_path / "v.json", {"a": "b"})) != 0
    assert "XFA" in capsys.readouterr().err


def test_csv_batch(form_pdf, tmp_path, capsys):
    sheet = tmp_path / "people.csv"
    sheet.write_text(
        "Full name,country,agree,color,Shoe size,initials\n"
        "Ada Lovelace,Kenya,yes,Red,38,AL\n"
        "Ada Lovelace,Uganda,no,Blue,40,AL\n"
        "\n"
        "Grace Hopper,Tanzania,,Green,39,GH\n",
        encoding="utf-8-sig",
    )
    out = tmp_path / "out.zip"
    assert run("pdf", "fill-form", form_pdf, "--csv", sheet, "--name-column", "Full name", "--zip", "-o", out) == 0
    captured = capsys.readouterr()
    assert f"Saved {out} (3 PDFs)" in captured.out
    assert "Shoe size" in captured.err  # unmatched column reported
    assert "address" in captured.err  # field not covered reported
    with zipfile.ZipFile(out) as archive:
        assert archive.namelist() == ["Ada Lovelace.pdf", "Ada Lovelace (2).pdf", "Grace Hopper.pdf"]
        archive.extractall(tmp_path / "x")
    grace = _fields(tmp_path / "x" / "Grace Hopper.pdf")
    assert grace["name"].value == "Grace Hopper"
    assert grace["country"].value == "Tanzania"
    assert grace["agree"].value is False
    assert grace["color"].value == "Green"
    assert _fields(tmp_path / "x" / "Ada Lovelace.pdf")["agree"].value is True


def test_csv_dry_run_reports_matches(form_pdf, tmp_path, capsys):
    sheet = tmp_path / "people.csv"
    sheet.write_text("FULL NAME;country;Shoe size\nAda;Narnia;38\n", encoding="utf-8")
    assert run("pdf", "fill-form", form_pdf, "--csv", sheet, "--dry-run", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rows"] == 1
    assert report["matched"] == [{"column": "FULL NAME", "field": "name"}, {"column": "country", "field": "country"}]
    assert report["unmatched_columns"] == ["Shoe size"]
    assert "address" in report["uncovered_fields"] and "ref" not in report["uncovered_fields"]
    assert "Row 2, column 'country'" in report["problems"][0]


def test_csv_batch_numbered_into_folder(form_pdf, tmp_path, capsys):
    sheet = tmp_path / "rows.csv"
    sheet.write_text("name,person.email\nA,a@example.com\nB,b@example.com\n", encoding="utf-8")
    folder = tmp_path / "filled"
    assert run("pdf", "fill-form", form_pdf, "--csv", sheet, "-o", folder, "--flatten") == 0
    assert sorted(p.name for p in folder.iterdir()) == ["form-001.pdf", "form-002.pdf"]
    assert "b@example.com" in PdfReader(str(folder / "form-002.pdf")).pages[0].extract_text()
    assert run("pdf", "fill-form", form_pdf, "--csv", sheet, "-o", folder) != 0  # refuses to overwrite
    assert "already exists" in capsys.readouterr().err


def test_csv_bad_value_names_the_row(form_pdf, tmp_path, capsys):
    sheet = tmp_path / "rows.csv"
    sheet.write_text("name,country\nA,Kenya\nB,Atlantis\n", encoding="utf-8")
    assert run("pdf", "fill-form", form_pdf, "--csv", sheet, "--zip", "-o", tmp_path / "o.zip") != 0
    assert "Row 3, column 'country'" in capsys.readouterr().err
    assert not (tmp_path / "o.zip").exists()


def test_xlsx_batch(form_pdf, tmp_path, capsys):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Full name", "zip", "agree", "File"])
    sheet.append(["Ada Lovelace", 12345, True, "ada/1"])
    sheet.append(["Grace Hopper", 54321, False, "grace"])
    path = tmp_path / "people.xlsx"
    book.save(path)
    out = tmp_path / "out.zip"
    assert run("pdf", "fill-form", form_pdf, "--csv", path, "--name-column", "File", "--zip", "-o", out) == 0
    with zipfile.ZipFile(out) as archive:
        assert archive.namelist() == ["ada_1.pdf", "grace.pdf"]
        archive.extractall(tmp_path / "x")
    ada = _fields(tmp_path / "x" / "ada_1.pdf")
    assert ada["name"].value == "Ada Lovelace" and ada["zip"].value == "12345" and ada["agree"].value is True


def test_needs_exactly_one_source(form_pdf, capsys):
    assert run("pdf", "fill-form", form_pdf) != 0
    assert "--data" in capsys.readouterr().err


def _add_text_field(path: Path, name: str, rect) -> None:
    writer = PdfWriter(clone_from=PdfReader(str(path)))
    page = writer.pages[0]
    ref = writer._add_object(DictionaryObject({
        _name("/Type"): _name("/Annot"),
        _name("/Subtype"): _name("/Widget"),
        _name("/FT"): _name("/Tx"),
        _name("/T"): TextStringObject(name),
        _name("/Rect"): _rect(*rect),
        _name("/F"): NumberObject(4),
    }))
    page["/Annots"].append(ref)
    writer.root_object["/AcroForm"]["/Fields"].append(ref)
    writer.write(path)


def test_short_name_does_not_fill_nested_field(form_pdf, tmp_path):
    _add_text_field(form_pdf, "email", (72, 300, 372, 324))
    out = tmp_path / "out.pdf"
    values = _write_json(tmp_path / "v.json", {"person.email": "nested@example.com", "email": "top@example.com"})
    assert run("pdf", "fill-form", form_pdf, "--data", values, "-o", out) == 0
    fields = _fields(out)
    assert fields["email"].value == "top@example.com"
    assert fields["person.email"].value == "nested@example.com"


def test_hybrid_xfa_form_fills_acroform(form_pdf, tmp_path, capsys):
    writer = PdfWriter(clone_from=PdfReader(str(form_pdf)))
    writer.root_object["/AcroForm"][_name("/XFA")] = TextStringObject("<xdp/>")
    writer.write(form_pdf)
    assert run("pdf", "form-fields", form_pdf, "--json") == 0
    assert json.loads(capsys.readouterr().out)["xfa"] == "hybrid"
    out = tmp_path / "out.pdf"
    assert run("pdf", "fill-form", form_pdf, "--data", _write_json(tmp_path / "v.json", {"name": "Ada"}), "-o", out) == 0
    assert "/XFA" not in PdfReader(str(out)).trailer["/Root"]["/AcroForm"]
    assert _fields(out)["name"].value == "Ada"
