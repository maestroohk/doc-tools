"""`doctools pdf permissions` and `doctools pdf strip`. Passwords are never printed."""

import argparse
import json

from doctools.common import require_file
from doctools.errors import DocToolsError
from doctools.pdf import security
from doctools.pdf.cliutil import command, load, output

_RESTRICT_OPTIONS = {
    "no_print": "print",
    "low_res_print": "high_quality_print",
    "no_copy": "copy",
    "no_edit": "edit",
    "no_annotate": "annotate",
    "no_forms": "forms",
}


def cmd_permissions(args: argparse.Namespace) -> None:
    if args.show:
        details = security.show_permissions(require_file(args.input, ".pdf"), args.password)
        if args.json:
            print(json.dumps(details))
        elif not details["encrypted"] or not details["restricted"]:
            print("No restrictions" + (" (encrypted, but everything is allowed)" if details["encrypted"] else ""))
        else:
            print("Opens without a password" if not details["needs_password"] else "Needs a password to open")
            print("Restricted:")
            for label in details["restricted"]:
                print(f"  {label}")
        return

    if not args.owner_password:
        raise DocToolsError("Pass --owner-password (needed to change the restrictions later)")
    restrictions = {name for option, name in _RESTRICT_OPTIONS.items() if getattr(args, option)}
    if not restrictions:
        raise DocToolsError("Choose at least one restriction, e.g. --no-print or --no-copy")
    reader = load(args)
    path = security.restrict(reader, output(args, "restricted"), args.owner_password, args.user_password, restrictions)
    labels = [security.RESTRICTIONS[name][1] for name in security.RESTRICTIONS if name in restrictions]
    if "print" in restrictions:
        labels = [label for label in labels if label != "high-quality printing"]
    opens = "needs a password to open" if args.user_password else "opens without a password"
    print(f"Saved {path} (blocked: {', '.join(labels)}; {opens})")
    if not args.user_password:
        print("Note: restrictions are honoured by PDF viewers, not enforced by encryption; "
              "add --user-password to also require a password to open.")


def cmd_strip(args: argparse.Namespace) -> None:
    source = require_file(args.input, ".pdf")
    reader = load(args)
    raw = source.read_bytes()
    if args.scan:
        found = security.scan(reader, raw)
        if args.json:
            print(json.dumps(found.as_dict()))
            return
        _print_scan(found)
        return

    chosen = {name for name in security.CATEGORIES if getattr(args, name)}
    if args.all or not chosen:
        chosen |= set(security.SAFE)
    path = output(args, "clean")
    removed = security.strip(reader, path, chosen, args.password, raw)
    for item in removed:
        print(f"Removed {item}")
    print(f"Saved {path} (removed {'; '.join(removed) if removed else 'nothing; no hidden data of the chosen kinds was found'})")


def _print_scan(found: security.Scan) -> None:
    lines = []
    for key, value in found.metadata.items():
        lines.append(f"{key}: {value}")
    if found.xmp is not None:
        lines.append(f"XMP metadata ({found.xmp} bytes)")
    for item in found.attachments:
        lines.append(f"Attachment: {item['name']} ({item['size']} bytes, {item['where']})")
    lines.extend(f"JavaScript: {item}" for item in found.javascript)
    if found.thumbnails:
        lines.append(f"Page thumbnails: {found.thumbnails}")
    for kind, count in sorted(found.annotations.items()):
        lines.append(f"Annotations ({kind}): {count}")
    if found.links:
        lines.append(f"Links: {found.links}")
    if found.form_fields:
        lines.append(f"Form fields: {found.form_fields}")
    if found.incremental_updates:
        lines.append(f"Earlier saved versions: {found.incremental_updates}")
    print("\n".join(lines) if lines else "No hidden data found")


def register(sub) -> None:
    perms = command(sub, "permissions", "Restrict printing, copying or editing (or --show the current restrictions)",
                    cmd_permissions)
    perms.add_argument("--show", action="store_true", help="Report the current restrictions instead of saving")
    perms.add_argument("--json", action="store_true", help="With --show: print as JSON")
    perms.add_argument("--owner-password", help="Password needed to change the restrictions later (required)")
    perms.add_argument("--user-password", help="Also require this password to open the file")
    perms.add_argument("--no-print", action="store_true", help="Block printing")
    perms.add_argument("--low-res-print", action="store_true", help="Allow only low-resolution printing")
    perms.add_argument("--no-copy", action="store_true", help="Block copying text and images")
    perms.add_argument("--no-edit", action="store_true", help="Block editing and inserting/removing pages")
    perms.add_argument("--no-annotate", action="store_true", help="Block adding comments")
    perms.add_argument("--no-forms", action="store_true", help="Block filling in forms (also blocks comments)")

    strip = command(sub, "strip", "Remove hidden data: metadata, attachments, scripts... (default: --all)", cmd_strip)
    strip.add_argument("--scan", action="store_true", help="Only report what hidden data is present")
    strip.add_argument("--json", action="store_true", help="With --scan: print as JSON")
    strip.add_argument("--all", action="store_true",
                       help="Metadata, XMP, attachments, JavaScript and thumbnails (the default)")
    strip.add_argument("--metadata", action="store_true", help="Document info: author, title, software, dates")
    strip.add_argument("--xmp", action="store_true", help="XMP metadata stream")
    strip.add_argument("--attachments", action="store_true", help="Embedded files and file attachment annotations")
    strip.add_argument("--javascript", action="store_true", help="Document, page, open-action and link scripts")
    strip.add_argument("--thumbnails", action="store_true", help="Embedded page thumbnails")
    strip.add_argument("--annotations", action="store_true", help="Comments and markup (links are kept)")
    strip.add_argument("--links", action="store_true", help="Link annotations")
    strip.add_argument("--forms", action="store_true", help="Form fields")
