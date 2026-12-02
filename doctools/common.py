from pathlib import Path

from doctools.errors import DocToolsError


def parse_ranges(spec: str, total: int, label: str = "Page") -> list[int]:
    return sorted(set(parse_sequence(spec, total, label)))


def parse_sequence(spec: str, total: int, label: str = "Page") -> list[int]:
    selected: list[int] = []
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        try:
            if "-" in part:
                start_text, end_text = part.split("-", 1)
                start = int(start_text) if start_text else 1
                end = int(end_text) if end_text else total
            else:
                start = end = int(part)
        except ValueError:
            raise DocToolsError(f"Invalid {label.lower()} range '{part}'") from None
        if start < 1 or end > total or start > end:
            raise DocToolsError(f"{label} range '{part}' is outside 1-{total}")
        selected.extend(range(start, end + 1))
    if not selected:
        raise DocToolsError(f"No {label.lower()}s specified")
    return selected


def require_file(path: Path, *extensions: str) -> Path:
    if not path.is_file():
        raise DocToolsError(f"File not found: {path}")
    if extensions and path.suffix.lower() not in extensions:
        raise DocToolsError(f"{path.name} is not a {'/'.join(extensions)} file")
    return path


def resolve_output(output: Path | None, source: Path, suffix: str, force: bool) -> Path:
    target = output or source.with_name(f"{source.stem}-{suffix}{source.suffix}")
    if target.resolve() == source.resolve():
        raise DocToolsError("Output must differ from the input file")
    if target.exists() and not force:
        raise DocToolsError(f"{target} already exists; pass --force to overwrite")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target
