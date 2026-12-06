"""Every text of the interface is in the .ts file and in the compiled .qm file."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from PySide6.QtCore import QTranslator

from stitchcut.i18n.catalog import POLISH_TRANSLATIONS

REPO_ROOT = Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location("sync_translations", REPO_ROOT / "tools" / "sync_translations.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_interface_text_is_missing_from_the_ts_file():
    assert [(context, text) for context, text, _, _ in _tool().missing_from_ts()] == []


def test_compiled_file_has_every_interface_text():
    translator = QTranslator()
    assert translator.load(str(REPO_ROOT / "stitchcut" / "i18n" / "stitchcut_pl.qm"))
    not_compiled = [
        (context, text)
        for context, text, _, _ in _tool().used_texts()
        if text in POLISH_TRANSLATIONS and not translator.translate(context, text)
    ]
    assert not_compiled == []


def test_compiled_file_says_the_same_as_the_catalog_for_texts_of_both_packages():
    translator = QTranslator()
    assert translator.load(str(REPO_ROOT / "stitchcut" / "i18n" / "stitchcut_pl.qm"))
    for context, text in (
        ("MainWindow", "Open Settings"),
        ("MergeView", "Show Details"),
        ("ErrorDetailsDialog", "Error Details"),
        ("MergeView", "not bit-exact"),
        ("PasteRangesDialog", "Negative time"),
        ("CutView", "All Files"),
        ("HistoryView", "[verification: sample count]"),
    ):
        assert translator.translate(context, text) == POLISH_TRANSLATIONS[text]
