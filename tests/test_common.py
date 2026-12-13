import pytest

from doctools.common import parse_ranges, parse_sequence, resolve_output
from doctools.errors import DocToolsError


@pytest.mark.parametrize(
    ("spec", "expected"),
    [("3", [3]), ("2,5", [2, 5]), ("4-6", [4, 5, 6]), ("8-", [8, 9, 10]), ("-2", [1, 2]), ("5,1-2,5", [1, 2, 5]), (" 1 , 3 ", [1, 3])],
)
def test_parse_ranges(spec, expected):
    assert parse_ranges(spec, 10) == expected


def test_parse_sequence_keeps_order_and_repeats():
    assert parse_sequence("3,1-2,3", 5) == [3, 1, 2, 3]


@pytest.mark.parametrize("spec", ["0", "11", "5-3", "a", "1-x", ""])
def test_parse_ranges_rejects_bad_input(spec):
    with pytest.raises(DocToolsError):
        parse_ranges(spec, 10)


def test_resolve_output_defaults_next_to_source(tmp_path):
    source = tmp_path / "report.pdf"
    assert resolve_output(None, source, "trimmed", force=False) == tmp_path / "report-trimmed.pdf"


def test_resolve_output_refuses_overwrite_and_same_file(tmp_path):
    source = tmp_path / "report.pdf"
    source.write_bytes(b"x")
    existing = tmp_path / "out.pdf"
    existing.write_bytes(b"x")
    with pytest.raises(DocToolsError, match="already exists"):
        resolve_output(existing, source, "x", force=False)
    assert resolve_output(existing, source, "x", force=True) == existing
    with pytest.raises(DocToolsError, match="differ"):
        resolve_output(source, source, "x", force=True)
