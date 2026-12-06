"""Internationalization, translations and locales (F1 - F6).

Covers:
F1 - Automated quality check of stitchcut_pl.ts (vanished, identical, punctuation, accelerators)
F2 - QM vs TS compilation consistency (pyside6-lrelease compilation results)
F3 - Polish language coverage across views (untranslated labels, status messages)
F4 - Zero-restart live language switching (components failing to update dynamically)
F5 - String concatenation, Polish plural declensions (1 plik / 2 pliki / 5 plików), and summaries
F6 - Default behavior under non-PL/EN system languages
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest
from PySide6.QtWidgets import QApplication

from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType
from stitchcut.i18n.catalog import (
    StitchCutTranslator,
    set_application_language,
)
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import WorkspaceService
from stitchcut.ui.history_view import HistoryView
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from stitchcut.ui.queue_view import QueueView

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session", autouse=True)
def ensure_headless_qt() -> QApplication:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance()
    if app is None:
        app = QApplication(["stitchcut_audit_f", "-platform", "offscreen"])
    return app


@pytest.fixture
def audit_window(tmp_path: Path) -> MainWindow:
    """Creates a MainWindow instance with an isolated configuration directory."""
    win = MainWindow(config_dir=tmp_path)
    return win


# ============================================================================
# F1: AUTOMATED QUALITY CONTROL OF .TS FILE
# ============================================================================

class TestTranslationFile:
    """Checks the Qt translation source file stitchcut/i18n/stitchcut_pl.ts."""

    def test_the_translation_file_has_no_vanished_texts(self) -> None:
        """Every translation in stitchcut_pl.ts should be active, not vanished."""
        ts_path = (REPO_ROOT / "stitchcut" / "i18n" / "stitchcut_pl.ts")
        assert ts_path.exists(), "stitchcut_pl.ts not found"

        tree = ET.parse(ts_path)
        root = tree.getroot()

        total = 0
        vanished = 0
        valid = 0

        for msg in root.iter("message"):
            total += 1
            tr = msg.find("translation")
            if tr is not None:
                if tr.get("type") == "vanished":
                    vanished += 1
                elif tr.get("type") == "unfinished":
                    pass
                elif tr.text and tr.text.strip():
                    valid += 1

        assert vanished == 0, (
            f"All translations in stitchcut_pl.ts are marked as 'vanished'! "
            f"vanished={vanished}, valid={valid}, total={total}"
        )


    def test_keyboard_hints_are_kept_in_translations(self) -> None:
        """Button accelerators and mnemonic ampersands should be preserved or properly mapped."""
        ts_path = (REPO_ROOT / "stitchcut" / "i18n" / "stitchcut_pl.ts")
        tree = ET.parse(ts_path)
        root = tree.getroot()

        mismatched_amps = []
        for ctx in root.findall("context"):
            cname = ctx.find("name").text if ctx.find("name") is not None else ""
            for msg in ctx.findall("message"):
                src_elem = msg.find("source")
                tr_elem = msg.find("translation")
                src = src_elem.text if src_elem is not None and src_elem.text else ""
                tr = tr_elem.text if tr_elem is not None and tr_elem.text else ""
                if "&" in src.replace(" & ", " ") and "&" not in tr:
                    mismatched_amps.append((cname, src, tr))

        assert len(mismatched_amps) == 0, (
            f"Found {len(mismatched_amps)} strings with dropped ampersands: {mismatched_amps[:3]}"
        )


# ============================================================================
# F2: QM COMPILATION CONSISTENCY AGAINST TS
# ============================================================================

class TestCompiledTranslations:
    """Checks the compilation of stitchcut_pl.ts into stitchcut_pl.qm via lrelease."""

    def test_the_translation_file_compiles(self, tmp_path: Path) -> None:
        """Compiling stitchcut_pl.ts with pyside6-lrelease must generate active translations."""
        lrelease = shutil.which("pyside6-lrelease")
        if not lrelease:
            cand = Path(sys.executable).parent / "pyside6-lrelease.exe"
            if cand.exists():
                lrelease = str(cand)

        if not lrelease:
            pytest.skip("pyside6-lrelease executable not available")

        ts_file = (REPO_ROOT / "stitchcut" / "i18n" / "stitchcut_pl.ts").resolve()
        temp_qm = tmp_path / "compiled_test.qm"

        cmd = [lrelease, str(ts_file), "-qm", str(temp_qm)]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        assert res.returncode == 0, f"lrelease failed: {res.stderr}"

        assert temp_qm.exists(), "temp_qm was not created"
        file_size = temp_qm.stat().st_size

        # A valid compiled catalog with 200+ strings is > 5000 bytes.
        # When all entries are vanished, lrelease produces a stub ~16 bytes.
        assert file_size >= 5000, (
            f"Compiled QM file from stitchcut_pl.ts is empty ({file_size} bytes). "
            f"lrelease discarded all translations because they are marked 'vanished'!"
        )



# ============================================================================
# F3: POLISH LANGUAGE COVERAGE ACROSS VIEWS
# ============================================================================

class TestPolishTexts:
    """Verifies that in Polish mode, all user-facing labels and messages are translated."""




    def test_sending_a_merge_to_cut_says_so_in_polish(self, audit_window: MainWindow) -> None:
        """Loading merged output into CutView must display localized status message."""
        set_application_language("pl")
        audit_window.retranslate_ui()

        test_file = Path("test_merged.wav")
        audit_window._on_merge_send_to_cut(test_file)

        msg = audit_window.status_bar.currentMessage()
        assert "Loaded" not in msg and "into Cut View" not in msg, (
            f"Status bar message contains untranslated English: '{msg}'"
        )

    def test_the_channels_of_the_cut_source_are_described_in_polish(self, audit_window: MainWindow) -> None:
        """CutView source media channels description should be localized in Polish."""
        from stitchcut.core.models import AudioStreamInfo, MediaMetadata
        set_application_language("pl")
        audit_window.retranslate_ui()

        cv = audit_window.cut_view
        cv._source_path = Path("sample.wav")
        audio_stream = AudioStreamInfo(
            index=0,
            codec_name="pcm_s16le",
            sample_rate=44100,
            channels=2,
        )
        cv._source_metadata = MediaMetadata(
            path=Path("sample.wav"),
            format_name="wav",
            duration=60.0,
            size_bytes=1024 * 1024,
            audio_streams=(audio_stream,),
        )
        cv.retranslate_ui()

        meta_text = cv.lbl_source_meta.text()
        assert " ch" not in meta_text, (
            f"CutView source metadata displays English 'ch' abbreviation: '{meta_text}'"
        )



# ============================================================================
# F4: ZERO-RESTART LIVE LANGUAGE SWITCHING
# ============================================================================

class TestLanguageSwitchWithoutRestart:
    """Verifies dynamic runtime language switching without application restart."""

    def test_switching_the_language_changes_the_status_bar(self, audit_window: MainWindow) -> None:
        """Switching from EN to PL must update the status bar without restart."""
        # Start in English
        set_application_language("en")
        audit_window.retranslate_ui()
        assert audit_window.status_bar.currentMessage() == "Ready"

        # Dynamically switch to Polish
        set_application_language("pl")
        audit_window.retranslate_ui()

        assert audit_window.status_bar.currentMessage() == "Gotowy", (
            f"Expected status bar 'Gotowy', got '{audit_window.status_bar.currentMessage()}'"
        )

    def test_switching_the_language_changes_the_merge_banner(self, audit_window: MainWindow) -> None:
        """Switching from EN to PL must update MergeView.lbl_success_message without restart."""
        set_application_language("en")
        audit_window.retranslate_ui()
        assert audit_window.merge_view.lbl_success_message.text() == "Merge completed successfully!"

        set_application_language("pl")
        audit_window.retranslate_ui()

        assert audit_window.merge_view.lbl_success_message.text() == "Scalanie zakończone pomyślnie!", (
            f"Expected 'Scalanie zakończone pomyślnie!', got '{audit_window.merge_view.lbl_success_message.text()}'"
        )

    def test_switching_the_language_changes_the_cut_banner(self, audit_window: MainWindow) -> None:
        """Switching from EN to PL must update CutView.lbl_success_message without restart."""
        set_application_language("en")
        audit_window.retranslate_ui()
        assert audit_window.cut_view.lbl_success_message.text() == "Cut completed successfully!"

        set_application_language("pl")
        audit_window.retranslate_ui()

        assert audit_window.cut_view.lbl_success_message.text() == "Wycinanie zakończone pomyślnie!", (
            f"Expected 'Wycinanie zakończone pomyślnie!', got '{audit_window.cut_view.lbl_success_message.text()}'"
        )



# ============================================================================
# F5: STRING CONCATENATION, PLURALS, AND LOCALES
# ============================================================================

class TestPluralForms:
    """Verifies Polish grammatical declensions, plurals, and string formatting."""

    def test_one_file_in_the_queue_is_1_plik(self, tmp_path: Path) -> None:
        """1 file should be formatted as '1 plik', never '1 plików'."""
        set_application_language("pl")
        hist = HistoryService(config_dir=tmp_path)
        qm = QueueManager(config_dir=tmp_path, history_service=hist)
        qv = QueueView(queue_manager=qm)
        qv.retranslate_ui()

        cfg = MergeTaskConfig(input_paths=(Path("a.wav"),), output_path=Path("out.wav"))
        task = TaskItem(
            task_id="t1",
            task_type=TaskType.MERGE,
            source_description="[1]",
            target_description="out.wav",
            merge_config=cfg,
        )
        qm.add_task(task, run_now=False)
        qv._refresh_table()

        source_cell = qv.table_queue.item(0, 2).text()
        assert source_cell == "Scalanie (1 plik)", (
            f"Incorrect Polish plural declension for 1 file: expected 'Scalanie (1 plik)', got '{source_cell}'"
        )

    def test_two_files_in_the_queue_are_2_pliki(self, tmp_path: Path) -> None:
        """2, 3, 4 files should be formatted as '2 pliki', never '2 plików'."""
        set_application_language("pl")
        hist = HistoryService(config_dir=tmp_path)
        qm = QueueManager(config_dir=tmp_path, history_service=hist)
        qv = QueueView(queue_manager=qm)
        qv.retranslate_ui()

        cfg = MergeTaskConfig(input_paths=(Path("a.wav"), Path("b.wav")), output_path=Path("out.wav"))
        task = TaskItem(
            task_id="t2",
            task_type=TaskType.MERGE,
            source_description="[2]",
            target_description="out.wav",
            merge_config=cfg,
        )
        qm.add_task(task, run_now=False)
        qv._refresh_table()

        source_cell = qv.table_queue.item(0, 2).text()
        assert source_cell == "Scalanie (2 pliki)", (
            f"Incorrect Polish plural declension for 2 files: expected 'Scalanie (2 pliki)', got '{source_cell}'"
        )

    def test_two_files_in_the_history_are_2_pliki(self, tmp_path: Path) -> None:
        """HistoryView with 2 input files should show '2 pliki', never '2 plików'."""
        set_application_language("pl")
        hist = HistoryService(config_dir=tmp_path)
        entry = HistoryEntry(
            id="h1",
            timestamp="2026-10-28T12:00:00",
            task_type=TaskType.MERGE,
            input_paths=[Path("a.wav"), Path("b.wav")],
            output_path=Path("out.wav"),
            output_format="WAV",
            status=TaskStatus.COMPLETED,
            execution_time_sec=1.5,
            command=["ffmpeg"],
        )
        hist.add_entry(entry)

        hv = HistoryView(history_service=hist)
        hv.retranslate_ui()

        src_cell = hv.table_history.item(0, 3).text()
        assert src_cell.startswith("2 pliki"), (
            f"Incorrect Polish plural declension in history: expected starting with '2 pliki', got '{src_cell}'"
        )

    def test_five_files_in_the_queue_are_5_plikow(self, tmp_path: Path) -> None:
        """5 files in Polish is '5 plików' and matches the simple dictionary translation."""
        set_application_language("pl")
        hist = HistoryService(config_dir=tmp_path)
        qm = QueueManager(config_dir=tmp_path, history_service=hist)
        qv = QueueView(queue_manager=qm)
        qv.retranslate_ui()

        cfg = MergeTaskConfig(input_paths=tuple(Path(f"{i}.wav") for i in range(5)), output_path=Path("out.wav"))
        task = TaskItem(
            task_id="t5",
            task_type=TaskType.MERGE,
            source_description="[5]",
            target_description="out.wav",
            merge_config=cfg,
        )
        qm.add_task(task, run_now=False)
        qv._refresh_table()

        source_cell = qv.table_queue.item(0, 2).text()
        assert source_cell == "Scalanie (5 plików)"

    def test_the_paste_window_summary_is_a_sentence(self) -> None:
        """PasteRangesDialog summary label must not assemble clumsy glued labels with colons."""
        set_application_language("pl")
        dlg = PasteRangesDialog()
        dlg.retranslate_ui()

        summary = dlg.lbl_status_summary.text()
        # In Polish or English, a colon ':' should never appear in the middle of a summary sentence
        assert ":" not in summary, (
            f"Clumsy string concatenation in PasteRangesDialog summary contains stray colon: '{summary}'"
        )


# ============================================================================
# F6: NON-PL/EN SYSTEM LANGUAGE DEFAULT BEHAVIOR
# ============================================================================

class TestDefaultLanguage:
    """Verifies system locale handling and default language behavior."""

    def test_the_default_language_is_english(self, tmp_path: Path) -> None:
        """StitchCut AppSettings defaults to hardcoded 'en' regardless of system locale.
        
        AppSettings(language='en') is hardcoded and QLocale.system()
        is never queried during initial workspace configuration.
        """
        ws = WorkspaceService(config_dir=tmp_path)
        state = ws.load()
        assert state.settings.language == "en"

    def test_an_unknown_language_falls_back_to_english(self) -> None:
        """When an unsupported language like 'de' or 'de_DE' is specified, translator falls back to source English."""
        translator = StitchCutTranslator(language="de")
        assert translator.translate("MergeView", "Merge") == "Merge"
        assert translator.translate("AboutDialog", "About StitchCut") == "About StitchCut"
