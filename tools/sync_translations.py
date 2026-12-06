#!/usr/bin/env python3
"""Copies the texts used by the interface from catalog.py to the .ts file and compiles the .qm.

catalog.py is where a new Polish text is written.  Run this script afterwards:

    python tools/sync_translations.py

It only adds what is missing.  A text already in the .ts file is left as it is.
"""

from __future__ import annotations

import ast
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
TS_FILE = REPO_ROOT / "stitchcut" / "i18n" / "stitchcut_pl.ts"
UI_DIR = REPO_ROOT / "stitchcut" / "ui"
CATALOG_FILE = REPO_ROOT / "stitchcut" / "i18n" / "catalog.py"

# Windows that pass their own self.tr to format_verification_badge in catalog.py.
_BADGE_CONTEXTS = ("MergeView", "HistoryView", "Verification")


def _literal_arg(call: ast.Call) -> str | None:
    if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
        return call.args[0].value
    return None


def _ui_texts() -> list[tuple[str, str, str, int]]:
    """(window class, source text, file, line) of every self.tr("...") of the interface."""
    found: list[tuple[str, str, str, int]] = []
    for path in sorted(UI_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            for call in ast.walk(node):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "tr"
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "self"
                ):
                    text = _literal_arg(call)
                    if text is not None:
                        found.append((node.name, text, path.relative_to(UI_DIR.parent).as_posix(), call.lineno))
    return found


def _badge_texts() -> list[tuple[str, str, str, int]]:
    """Texts of format_verification_badge in catalog.py, translated with the window's own self.tr."""
    found: list[tuple[str, str, str, int]] = []
    tree = ast.parse(CATALOG_FILE.read_text(encoding="utf-8"), filename=str(CATALOG_FILE))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "format_verification_badge":
            for call in ast.walk(node):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "tr":
                    text = _literal_arg(call)
                    if text is not None:
                        found.extend((context, text, "i18n/catalog.py", call.lineno) for context in _BADGE_CONTEXTS)
    return found


def used_texts() -> list[tuple[str, str, str, int]]:
    return _ui_texts() + _badge_texts()


def _source_of(message: ET.Element) -> str:
    return message.findtext("source") or ""


def missing_from_ts(root: ET.Element | None = None) -> list[tuple[str, str, str, int]]:
    """Texts the interface uses that the .ts file does not have, one entry per window and text."""
    root = root if root is not None else ET.parse(TS_FILE).getroot()
    present = {
        (context.findtext("name"), _source_of(message))
        for context in root.findall("context")
        for message in context.findall("message")
    }
    missing: dict[tuple[str, str], tuple[str, str, str, int]] = {}
    for item in used_texts():
        key = (item[0], item[1])
        if key not in present and key not in missing:
            missing[key] = item
    return list(missing.values())


def add_missing_texts() -> list[tuple[str, str, str, int]]:
    from stitchcut.i18n.catalog import POLISH_TRANSLATIONS

    tree = ET.parse(TS_FILE)
    root = tree.getroot()
    contexts = {context.findtext("name"): context for context in root.findall("context")}
    added: list[tuple[str, str, str, int]] = []
    for item in missing_from_ts(root):
        name, source, file_name, line = item
        translation = POLISH_TRANSLATIONS.get(source)
        if translation is None:
            print(f"[Translations] No Polish text in catalog.py for: {source!r}")
            continue
        context = contexts.get(name)
        if context is None:
            context = ET.SubElement(root, "context")
            ET.SubElement(context, "name").text = name
            contexts[name] = context
        message = ET.SubElement(context, "message")
        ET.SubElement(message, "location", {"filename": f"../{file_name}", "line": str(line)})
        ET.SubElement(message, "source").text = source
        ET.SubElement(message, "translation").text = translation
        added.append(item)
    # The file has <context> at the left edge, so only the inside of each one is indented.
    root.text = "\n"
    for context in root.findall("context"):
        ET.indent(context, space="    ")
        context.tail = "\n"
    with open(TS_FILE, "wb") as f:  # binary: LF on every system, like the rest of the repository
        tree.write(f, encoding="utf-8", xml_declaration=True)
    return added


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build_release import compile_translations

    added = add_missing_texts()
    print(f"[Translations] Added to the .ts file: {len(added)}")
    compile_translations()
    return 0


if __name__ == "__main__":
    sys.exit(main())
