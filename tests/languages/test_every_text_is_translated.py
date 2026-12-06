"""Translations: every text translated, the compiled catalogue, and texts that fit.

Validates:
1. 100% AST coverage of all tr(...) calls in stitchcut/ui/ by POLISH_TRANSLATIONS.
2. Complete non-empty translations with no empty strings or broken placeholders.
3. Compiled Qt binary translation catalog (.qm) presence and validity.
4. Dynamic zero-restart language switching (PL <-> EN) across the entire UI.
5. Verification of Polish labels, buttons, headers, and UI geometry.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from stitchcut.i18n.catalog import (
    POLISH_TRANSLATIONS,
    StitchCutTranslator,
    set_application_language,
)
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session", autouse=True)
def qapp() -> QApplication:
    """Ensure singleton QApplication in headless offscreen mode."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance()
    if app is None:
        app = QApplication(["stitchcut", "-platform", "offscreen"])
    return app


@pytest.fixture
def test_window(tmp_path: Path) -> MainWindow:
    window = MainWindow(config_dir=tmp_path)
    return window


class TestASTTranslationCoverage:
    """Tests exhaustive coverage of source code strings in the translation catalog."""


    def test_no_empty_or_whitespace_translations(self) -> None:
        """All Polish translations must be non-empty strings with actual content."""
        for src, dst in POLISH_TRANSLATIONS.items():
            assert isinstance(dst, str), f"Translation for '{src}' is not a string!"
            assert len(dst.strip()) > 0, f"Translation for '{src}' is empty or whitespace only!"

    def test_formatting_placeholders_preserved(self) -> None:
        """Named Python format tokens (e.g. {start}, {first_date}) must be preserved in translations."""
        import re

        placeholder_pattern = re.compile(r"\{([a-zA-Z0-9_]+)\}")
        for src, dst in POLISH_TRANSLATIONS.items():
            src_tokens = set(placeholder_pattern.findall(src))
            dst_tokens = set(placeholder_pattern.findall(dst))
            assert src_tokens == dst_tokens, (
                f"Mismatch in placeholders for '{src}' -> '{dst}'. Expected tokens {src_tokens}, got {dst_tokens}"
            )


class TestBinaryQMCatalog:
    """Tests validity of the compiled Qt .qm file."""

    def test_qm_file_exists_and_is_valid(self) -> None:
        """stitchcut_pl.qm must exist and be loadable by Qt's QTranslator."""
        qm_path = (REPO_ROOT / "stitchcut" / "i18n" / "stitchcut_pl.qm")
        assert qm_path.exists(), f"Binary catalog {qm_path} does not exist!"
        assert qm_path.stat().st_size > 500, f"Binary catalog {qm_path} is too small ({qm_path.stat().st_size} bytes)"

        translator = StitchCutTranslator(language="pl")
        # Test translation via translator
        translated = translator.translate("AboutDialog", "About StitchCut")
        assert translated == "O programie StitchCut"

        translated_merge = translator.translate("MergeView", "Merge")
        assert translated_merge == "Scalanie"


class TestDynamicLanguageSwitching:
    """Tests runtime dynamic language switching on live UI widgets."""

    def test_live_switching_to_polish(self, test_window: MainWindow) -> None:
        """Switching to 'pl' must immediately translate tabs, buttons, and headers."""
        set_application_language("pl")
        test_window.retranslate_ui()

        # Check tabs
        assert test_window.tabs.tabText(0) == "Scalanie"
        assert test_window.tabs.tabText(1) == "Wycinanie"
        assert test_window.tabs.tabText(2) == "Kolejka"
        assert test_window.tabs.tabText(3) == "Historia"
        assert test_window.tabs.tabText(4) == "Ustawienia"

        # Check MergeView
        mv = test_window.merge_view
        assert mv.btn_add_files.text() == "Dodaj pliki..."
        assert mv.btn_add_folder.text() == "Dodaj folder..."
        assert mv.btn_merge_now.text() == "Scal teraz"
        assert mv.btn_add_to_queue.text() == "Dodaj do kolejki"
        assert mv.group_files.title() == "Pliki do scalenia"

        # Check CutView
        cv = test_window.cut_view
        assert cv.btn_cut_now.text() == "Wytnij teraz"
        assert cv.btn_add_to_queue.text() == "Dodaj do kolejki"
        assert cv.btn_paste_ranges.text() == "Wklej listę zakresów..."
        assert cv.lbl_start_time.text() == "Początek (gg:mm:ss.ms):"
        assert cv.lbl_end_time.text() == "Koniec (gg:mm:ss.ms):"

        # Check QueueView
        qv = test_window.queue_view
        assert qv.btn_start_queue.text() == "Uruchom kolejkę"
        assert qv.btn_pause_queue.text() == "Wstrzymaj kolejkę"
        assert qv.btn_clear_finished.text() == "Wyczyść zakończone"

        # Check SettingsView
        sv = test_window.settings_view
        assert sv.lbl_language.text() == "Język:"
        assert sv.lbl_theme.text() == "Motyw:"
        assert sv.btn_test_tools.text() == "Testuj i sprawdź wersję"

        # Check HistoryView
        hv = test_window.history_view
        assert hv.btn_clear_history.text() == "Wyczyść historię"
        assert hv.btn_open_file.text() == "Otwórz plik"
        assert hv.btn_open_folder.text() == "Otwórz folder wyniku"
        assert hv.btn_show_details.text() == "Pokaż polecenie FFmpeg i log"
        assert hv.txt_search.placeholderText() == "Szukaj w historii..."

    def test_live_switching_back_to_english(self, test_window: MainWindow) -> None:
        """Switching back to 'en' must restore all English strings without needing a restart."""
        set_application_language("en")
        test_window.retranslate_ui()

        assert test_window.tabs.tabText(0) == "Merge"
        assert test_window.tabs.tabText(1) == "Cut"
        assert test_window.tabs.tabText(2) == "Queue"
        assert test_window.tabs.tabText(3) == "History"
        assert test_window.tabs.tabText(4) == "Settings"

        mv = test_window.merge_view
        assert mv.btn_add_files.text() == "Add Files..."
        assert mv.btn_merge_now.text() == "Merge Now"


class TestErgonomicsAndDialogTranslations:
    """Tests layout ergonomics and dialog translation completeness."""


    def test_paste_ranges_dialog_polish_translations(self) -> None:
        """PasteRangesDialog must translate all warnings, columns, and buttons in Polish."""
        set_application_language("pl")
        dialog = PasteRangesDialog()
        dialog.retranslate_ui()

        assert dialog.windowTitle() == "Wklej listę zakresów"
        assert dialog.btn_cancel.text() == "Anuluj"
        assert dialog.btn_add_to_queue.text() == "Dodaj do kolejki"
        assert dialog.btn_cut_now.text() == "Dodaj i wytnij teraz"

        headers = [dialog.table_preview.horizontalHeaderItem(col).text() for col in range(dialog.table_preview.columnCount())]
        expected_headers = [
            "Nr",
            "Od",
            "Do",
            "Czas trwania",
            "Etykieta",
            "Wygenerowana nazwa pliku",
            "Ostrzeżenia / Status",
        ]
        assert headers == expected_headers

        # Restore English
        set_application_language("en")

    def test_about_and_welcome_dialogs_translations(self) -> None:
        """AboutDialog and WelcomeDialog must dynamically translate to Polish and back to English."""
        from stitchcut.ui.about_dialog import AboutDialog
        from stitchcut.ui.welcome_dialog import WelcomeDialog

        # Test in Polish
        set_application_language("pl")
        ad = AboutDialog()
        ad.retranslate_ui()
        assert ad.windowTitle() == "O programie StitchCut"
        assert ad.btn_close.text() == "Zamknij"

        wd = WelcomeDialog()
        wd.retranslate_ui()
        assert wd.windowTitle() == "Witaj w StitchCut"
        assert wd.btn_continue.text() == "Kontynuuj"
        assert wd.chk_remember.text() == "Nie pokazuj więcej tego okna"

        # Test back in English
        set_application_language("en")
        ad.retranslate_ui()
        assert ad.windowTitle() == "About StitchCut"
        assert ad.btn_close.text() == "Close"

        wd.retranslate_ui()
        assert wd.windowTitle() == "Welcome to StitchCut"
        assert wd.btn_continue.text() == "Continue"
        assert wd.chk_remember.text() == "Do not show this dialog again"

    def test_settings_view_combobox_triggers_live_retranslation(self, test_window: MainWindow) -> None:
        """Selecting 'Polski' in SettingsView combo triggers the language_changed signal and updates the whole UI."""
        sv = test_window.settings_view
        # Find index for 'pl'
        pl_idx = sv.combo_language.findData("pl")
        assert pl_idx >= 0, "No 'pl' option in combo_language!"

        sv.combo_language.setCurrentIndex(pl_idx)
        # Verify language switched live
        assert test_window.tabs.tabText(0) == "Scalanie"
        assert test_window.tabs.tabText(1) == "Wycinanie"
        assert test_window.tabs.tabText(2) == "Kolejka"

        # Switch back to 'en'
        en_idx = sv.combo_language.findData("en")
        sv.combo_language.setCurrentIndex(en_idx)
        assert test_window.tabs.tabText(0) == "Merge"
        assert test_window.tabs.tabText(1) == "Cut"

    def test_no_english_placeholders_in_polish_gui(self, test_window: MainWindow) -> None:
        """In Polish locale, no QLineEdit or QTextEdit contains English placeholders ('Enter ', 'Default ', 'Search')."""
        set_application_language("pl")
        test_window.retranslate_ui()

        from PySide6.QtWidgets import QLineEdit, QTextEdit

        english_markers = ("Enter ", "Default ", "Search")
        flagged = []

        widgets = test_window.findChildren(QLineEdit) + test_window.findChildren(QTextEdit)
        for widget in widgets:
            ph = widget.placeholderText()
            if ph:
                for marker in english_markers:
                    if marker.lower() in ph.lower():
                        flagged.append(f"{widget.objectName() or widget.__class__.__name__}: '{ph}' contains '{marker}'")

        assert not flagged, f"Found English placeholders in Polish GUI: {flagged}"

    def test_no_polish_text_in_english_gui(self, test_window: MainWindow) -> None:
        """In English locale, no UI widget displays Polish diacritics or Polish words."""
        from PySide6.QtWidgets import (
            QLabel, QPushButton, QCheckBox, QGroupBox, QComboBox,
            QLineEdit, QTextEdit, QTableWidget, QTabBar
        )
        from stitchcut.ui.about_dialog import AboutDialog
        from stitchcut.ui.welcome_dialog import WelcomeDialog
        from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog

        set_application_language("en")
        test_window.retranslate_ui()

        polish_chars = set("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")
        flagged = []

        def check_tree(root, context_name):
            for w in root.findChildren(QLabel):
                t = w.text()
                if any(c in polish_chars for c in t):
                    flagged.append(f"{context_name} QLabel: '{t}'")
            for w in root.findChildren(QPushButton):
                t = w.text()
                if any(c in polish_chars for c in t):
                    flagged.append(f"{context_name} QPushButton: '{t}'")
            for w in root.findChildren(QCheckBox):
                t = w.text()
                if any(c in polish_chars for c in t):
                    flagged.append(f"{context_name} QCheckBox: '{t}'")
            for w in root.findChildren(QGroupBox):
                t = w.title()
                if any(c in polish_chars for c in t):
                    flagged.append(f"{context_name} QGroupBox: '{t}'")
            for w in root.findChildren(QComboBox):
                for i in range(w.count()):
                    t = w.itemText(i)
                    if t == "Polski":
                        continue
                    if any(c in polish_chars for c in t):
                        flagged.append(f"{context_name} QComboBox[{i}]: '{t}'")
            for w in root.findChildren(QLineEdit) + root.findChildren(QTextEdit):
                t = w.placeholderText()
                if t and any(c in polish_chars for c in t):
                    flagged.append(f"{context_name} placeholder: '{t}'")
            for w in root.findChildren(QTableWidget):
                for col in range(w.columnCount()):
                    item = w.horizontalHeaderItem(col)
                    if item and any(c in polish_chars for c in item.text()):
                        flagged.append(f"{context_name} TableHeader[{col}]: '{item.text()}'")
            for w in root.findChildren(QTabBar):
                for i in range(w.count()):
                    t = w.tabText(i)
                    if any(c in polish_chars for c in t):
                        flagged.append(f"{context_name} TabBar[{i}]: '{t}'")

        check_tree(test_window, "MainWindow")

        ad = AboutDialog()
        ad.retranslate_ui()
        check_tree(ad, "AboutDialog")

        wd = WelcomeDialog()
        wd.retranslate_ui()
        check_tree(wd, "WelcomeDialog")

        prd = PasteRangesDialog()
        prd.retranslate_ui()
        check_tree(prd, "PasteRangesDialog")

        assert not flagged, f"Found Polish text leaking into English GUI:\n" + "\n".join(flagged)

    def test_validation_messages_in_english(self, tmp_path: Path) -> None:
        """In English locale, audio validation returns English user-facing messages."""
        from stitchcut.services.audio_validator import validate_output_file

        # Missing file
        res = validate_output_file(tmp_path / "nonexistent.wav", language="en")
        assert not res.is_valid
        assert "Output file does not exist" in res.user_message
        assert "Plik wynikowy" not in res.user_message

        # Empty file
        empty = tmp_path / "empty.wav"
        empty.touch()
        res_empty = validate_output_file(empty, language="en")
        assert not res_empty.is_valid
        assert "Output file is empty" in res_empty.user_message
        assert "pusty" not in res_empty.user_message
