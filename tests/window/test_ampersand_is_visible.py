"""Qt treats a single & on buttons and group titles as a keyboard hint and hides it."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QAbstractButton, QApplication, QGroupBox, QWidget

from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog


def _texts(root: QWidget) -> list[str]:
    texts = [w.title() for w in root.findChildren(QGroupBox)]
    texts += [w.text() for w in root.findChildren(QAbstractButton)]
    return [t for t in texts if t]


def _hidden_ampersands(texts: list[str]) -> list[str]:
    """Texts with a single & that is not a keyboard hint for the letter right after it."""
    hidden = []
    for text in texts:
        rest = text.replace("&&", "")
        if "&" in rest and not rest[rest.index("&") + 1:][:1].isalpha():
            hidden.append(text)
    return hidden


@pytest.mark.parametrize("language", ["pl", "en"])
def test_no_ampersand_disappears_anywhere(tmp_path, language):
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    dialog = PasteRangesDialog(source_path=Path("a.wav"), total_duration=10.0, target_ext="wav")
    dialog.retranslate_ui()

    assert _hidden_ampersands(_texts(window) + _texts(dialog)) == []


@pytest.mark.parametrize(
    ("language", "widget", "shown"),
    [
        ("en", lambda w: w.cut_view.group_formats.title(), "Output Formats & Profiles"),
        ("en", lambda w: w.cut_view.group_naming.title(), "Naming & Destination"),
        ("en", lambda w: w.settings_view.group_tools.title(), "FFmpeg & External Tools"),
        ("en", lambda w: w.queue_view.btn_show_command.text(), "Show FFmpeg Command & Log"),
        ("en", lambda w: w.history_view.btn_show_details.text(), "Show FFmpeg Command & Log"),
        ("en", lambda w: w.settings_view.btn_test_tools.text(), "Test & Verify Version"),
        ("pl", lambda w: w.cut_view.group_formats.title(), "Formaty wyjściowe i profile"),
        ("pl", lambda w: w.cut_view.group_naming.title(), "Nazewnictwo i folder docelowy"),
        ("pl", lambda w: w.settings_view.group_tools.title(), "FFmpeg i narzędzia zewnętrzne"),
    ],
)
def test_text_on_screen(tmp_path, language, widget, shown):
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    assert widget(window).replace("&&", "&") == shown
    assert "&" not in widget(window).replace("&&", "")


def test_paste_window_button_in_english(tmp_path):
    set_application_language("en")
    dialog = PasteRangesDialog(source_path=Path("a.wav"), total_duration=10.0, target_ext="wav")
    dialog.retranslate_ui()
    assert dialog.btn_cut_now.text() == "Add && Cut Now"


def test_keyboard_hint_stays_a_keyboard_hint(tmp_path):
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language("pl")
    window.retranslate_ui()
    assert window.merge_view.btn_clear.text() == "&Wyczyść wszystko"
    QApplication.processEvents()
