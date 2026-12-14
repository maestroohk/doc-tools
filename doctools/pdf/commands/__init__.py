"""Plug-in `doctools pdf` commands.

Every module in this package that defines `register(sub)` is loaded automatically, so a new
command is one new file here; no shared list to edit. Use the helpers in doctools.pdf.cliutil.

    from doctools.pdf.cliutil import command, load, output

    def cmd_example(args): ...

    def register(sub):
        command(sub, "example", "One-line help", cmd_example).add_argument(...)
"""

import importlib
import pkgutil


def register_all(sub) -> None:
    for module_info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if module_info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{module_info.name}")
        if hasattr(module, "register"):
            module.register(sub)
