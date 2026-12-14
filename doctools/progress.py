"""Progress reporting for long commands.

Two kinds of line go to stderr:

- the friendly line people read in a terminal, e.g. ``Step 3 of 10`` (unchanged from before), and
- a machine-readable line the web UI parses into a progress bar::

      @@progress {"done": 3, "total": 10, "label": "Reading page 3 of 10"}

Machine lines are written when stderr is not a terminal (a pipe, a log file, a test's capture),
so a person running a command never sees them. ``DOCTOOLS_PROGRESS=1`` forces them on and
``DOCTOOLS_PROGRESS=0`` turns them off.
"""

import json
import os
import sys
from collections.abc import Callable, Iterable, Iterator
from typing import TypeVar

PREFIX = "@@progress "

T = TypeVar("T")


def enabled() -> bool:
    setting = os.environ.get("DOCTOOLS_PROGRESS", "").strip()
    if setting in ("0", "1"):
        return setting == "1"
    try:
        return not sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


def report(done: int, total: int, label: str = "") -> None:
    """Write one machine-readable progress line (if enabled) and flush it straight away."""
    if not enabled():
        return
    line = json.dumps({"done": int(done), "total": int(total), "label": label}, ensure_ascii=False)
    try:
        sys.stderr.write(PREFIX + line + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass  # stderr closed (e.g. the reader went away); progress is best effort


def step(
    human: str | None = "Step {done} of {total}", label: str | None = None, before: bool = False
) -> Callable[[int, int], None]:
    """A ``progress(done, total)`` callback that prints the friendly line and the machine line.

    ``human`` is printed as-is (formatted with done/total); None prints nothing for people.
    ``label`` is what the web UI shows; it defaults to the human text.
    ``before``: the callback is called as item ``done`` *starts* (not when it is finished), so the
    machine line reports ``done - 1`` items finished.
    """

    def callback(done: int, total: int) -> None:
        text = human.format(done=done, total=total) if human else ""
        if text:
            print(text, file=sys.stderr, flush=True)
        report(done - 1 if before else done, total, label.format(done=done, total=total) if label else text)

    return callback


def track(items: Iterable[T], total: int, label: str = "Item {done} of {total}") -> Iterator[T]:
    """Yield ``items``, reporting (machine line only) after each one is consumed."""
    report(0, total)
    for done, item in enumerate(items, start=1):
        yield item
        report(done, total, label.format(done=done, total=total))
