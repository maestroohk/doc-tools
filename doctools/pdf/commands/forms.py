"""`doctools pdf form-fields` (list a PDF's form fields) and `doctools pdf fill-form` (fill one or many)."""

import argparse
import json
import sys
from pathlib import Path

from doctools.common import require_file
from doctools.errors import DocToolsError
from doctools.pdf import forms
from doctools.pdf import operations as ops
from doctools.pdf.cliutil import command, load, output, parts_output, report_parts


def _describe(value) -> str:
    if value is True:
        return "checked"
    if value is False:
        return "not checked"
    if value in (None, "", []):
        return "(empty)"
    if isinstance(value, list):
        return ", ".join(value)
    return str(value).replace("\n", "\n         ")


def cmd_form_fields(args: argparse.Namespace) -> None:
    form = forms.read_form(load(args))
    if args.json:
        print(json.dumps(form.to_json(), ensure_ascii=False))
        return
    if form.note and form.xfa != "none":
        print(form.note)
    if not form.fields:
        if form.xfa == "none":
            print(form.note)
        return
    print(f"{len(form.fields)} field{'' if len(form.fields) == 1 else 's'}")
    for f in form.fields:
        details = [f.type_label]
        if f.required:
            details.append("required")
        if f.read_only:
            details.append("read-only")
        if f.editable:
            details.append("accepts own text")
        if f.multi_select:
            details.append("several choices allowed")
        if f.max_length is not None:
            details.append(f"max {f.max_length} characters")
        if f.pages:
            details.append(("page " if len(f.pages) == 1 else "pages ") + ", ".join(map(str, f.pages)))
        print(f"\n{f.name}" + (f'  "{f.label}"' if f.label else ""))
        print(f"  {'; '.join(details)}")
        if f.kind in forms.FILLABLE:
            print(f"  Value: {_describe(f.value)}")
        if f.options and f.kind != "checkbox":
            shown = [o["value"] if o["value"] == o["label"] else f"{o['value']} ({o['label']})" for o in f.options]
            print(f"  Options: {', '.join(shown)}")
        elif f.kind == "checkbox" and f.options:
            print(f"  Export value: {f.options[0]['value']}")


def _load_values(path: Path) -> dict:
    require_file(path, ".json")
    try:
        values = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise DocToolsError(f"{path.name} is not valid JSON: {error}") from None
    except UnicodeDecodeError:
        raise DocToolsError(f"{path.name} is not UTF-8 text") from None
    if not isinstance(values, dict):
        raise DocToolsError(f"{path.name} should hold an object of field names and values, like {{\"name\": \"Ada\"}}")
    return values


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _fill_one(args: argparse.Namespace) -> None:
    reader = load(args)
    values = _load_values(args.data)
    path = output(args, "filled")
    count = forms.fill(reader, values, path, flatten=args.flatten)
    print(f"Saved {path} (filled {_plural(count, 'field')}{'; flattened' if args.flatten else ''})")


def _fill_many(args: argparse.Namespace) -> None:
    reader = load(args)
    form = forms.read_form(reader)
    if form.xfa == "only" or not form.fields:
        forms.resolve(form, {})  # raises the plain explanation
    sheet = forms.read_sheet(require_file(args.csv, ".csv", ".xlsx", ".txt"))
    match = forms.match_columns(form, sheet.columns)
    if args.dry_run:
        report = {
            "rows": len(sheet.rows),
            "columns": sheet.columns,
            "matched": [{"column": c, "field": f} for c, f in match.matched.items()],
            "unmatched_columns": match.unmatched,
            "uncovered_fields": match.uncovered,
            "problems": forms.check_rows(form, sheet, match),
        }
        if args.json:
            print(json.dumps(report, ensure_ascii=False))
            return
        print(f"{_plural(len(sheet.rows), 'row')}")
        for column, name in match.matched.items():
            print(f"  {column} -> {name}" if column != name else f"  {column}")
        if match.unmatched:
            print(f"Columns that match no field: {', '.join(match.unmatched)}")
        if match.uncovered:
            print(f"Fields not in the spreadsheet: {', '.join(match.uncovered)}")
        for line in report["problems"]:
            print(line)
        return

    if not sheet.rows:
        raise DocToolsError(f"{args.csv.name} has no data rows")
    if not match.matched:
        raise DocToolsError(
            f"None of the columns match a field name. Columns: {', '.join(sheet.columns)}. "
            f"Fields: {', '.join(f.name for f in form.fields if f.kind in forms.FILLABLE)}"
        )
    problems = forms.check_rows(form, sheet, match, limit=1)
    if problems:
        raise DocToolsError(problems[0])
    names = forms.file_names(sheet, args.name_column, args.input.stem)
    path = parts_output(args, "filled")
    if path.suffix.lower() != ".zip" and not args.force:
        existing = [n for n in names if (path / n).exists()]
        if existing:
            raise DocToolsError(f"{path / existing[0]} already exists; pass --force to overwrite")
    if match.unmatched:
        print(f"Columns that match no field (ignored): {', '.join(match.unmatched)}", file=sys.stderr)
    if match.uncovered:
        print(f"Fields not in the spreadsheet (left as they are): {', '.join(match.uncovered)}", file=sys.stderr)

    def progress(done: int, total: int) -> None:
        print(f"Step {done} of {total}", file=sys.stderr, flush=True)

    data = args.input.read_bytes()
    parts = forms.batch_parts(data, args.password, sheet, match, names, flatten=args.flatten, progress=progress)
    report_parts(ops.save_parts(parts, path), path, "PDFs")


def cmd_fill_form(args: argparse.Namespace) -> None:
    if (args.data is None) == (args.csv is None):
        raise DocToolsError("Give the values with --data values.json, or a spreadsheet with --csv people.csv")
    if args.data is not None:
        if args.zip or args.name_column or args.dry_run:
            raise DocToolsError("--zip, --name-column and --dry-run are for filling from a spreadsheet (--csv)")
        _fill_one(args)
    else:
        _fill_many(args)


def register(sub) -> None:
    p = command(sub, "form-fields", "List a PDF's form fields: names, types, values and options", cmd_form_fields)
    p.add_argument("--json", action="store_true", help="Print the fields as JSON")

    p = command(
        sub, "fill-form", "Fill in a PDF form from a JSON file, or one copy per row of a CSV/Excel sheet", cmd_fill_form,
        output_help="Output PDF (with --data), or folder / .zip (with --csv)",
    )
    p.add_argument("--data", type=Path, help="JSON file of field names and values")
    p.add_argument("--csv", type=Path, help="CSV or .xlsx file: one filled PDF per row; column headers are field names")
    p.add_argument("--name-column", help="Spreadsheet column used for the file names (default: numbered)")
    p.add_argument("--zip", action="store_true", help="Put the filled PDFs in a .zip file")
    p.add_argument("--flatten", action="store_true", help="Make the filled values part of the page (fields are removed)")
    p.add_argument("--dry-run", action="store_true", help="With --csv: only report how columns match fields")
    p.add_argument("--json", action="store_true", help="With --dry-run: print the report as JSON")
