"""Every text of the translation files is one the program still shows.

tools/sync_translations.py only adds texts, so the old ones stayed: the About window's
"lossless merging", the FFmpeg install steps for Linux, and dozens of keys of catalog.py that no
code used (redteam 3, D-04).  They went out in the .qm of every release and in the public code.
"""

from __future__ import annotations

import ast
from pathlib import Path
import xml.etree.ElementTree as ET

from stitchcut.i18n.catalog import POLISH_TRANSLATIONS

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE = REPO_ROOT / "stitchcut"
TS_FILE = PACKAGE / "i18n" / "stitchcut_pl.ts"
# Short texts that Qt's own widgets may ask the translator for (StitchCutTranslator looks in
# POLISH_TRANSLATIONS before Qt's translations), so they stay without a literal in the code.
QT_TEXTS = {"About", "OK", "Clear All", "files", "MP4", "Error:", "Preview:"}


def program_texts(package: Path = PACKAGE) -> set[str]:
    """Every string literal of the program, without the keys of POLISH_TRANSLATIONS themselves."""
    texts: set[str] = set()
    for path in package.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            targets = [node.target] if isinstance(node, ast.AnnAssign) else getattr(node, "targets", [])
            if path.name == "catalog.py" and any(getattr(t, "id", None) == "POLISH_TRANSLATIONS" for t in targets):
                continue
            texts.update(n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str))
    return texts


def unused_ts_entries(ts_text: str, texts: set[str]) -> list[str]:
    root = ET.fromstring(ts_text)
    return [f"{context.findtext('name')}: {message.findtext('source')!r}"
            for context in root.iter("context") for message in context.iter("message")
            if message.findtext("source") not in texts]


def unused_catalog_keys(keys, texts: set[str]) -> list[str]:
    return [key for key in keys if key not in texts and key not in QT_TEXTS]


def test_every_entry_of_the_ts_file_is_a_text_of_the_program():
    assert unused_ts_entries(TS_FILE.read_text(encoding="utf-8"), program_texts()) == []


def test_every_key_of_the_catalog_is_a_text_of_the_program():
    assert unused_catalog_keys(POLISH_TRANSLATIONS, program_texts()) == []


def test_an_old_text_is_found():
    ts = ("<TS><context><name>AboutDialog</name>"
          "<message><source>used</source><translation>u</translation></message>"
          "<message><source>for lossless merging</source><translation>x</translation></message>"
          "</context></TS>")
    assert unused_ts_entries(ts, {"used"}) == ["AboutDialog: 'for lossless merging'"]
    assert unused_catalog_keys({"used": "u", "Kontynuuj": "Kontynuuj", "OK": "OK"}, {"used"}) == ["Kontynuuj"]
