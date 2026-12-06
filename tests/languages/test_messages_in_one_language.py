"""Messages of the tabs and of the check in one language."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.main_window import MainWindow
from tests.window.test_merge_tab_banner_and_toolbar import (
    _wait_for_merge_completion,
    _wait_for_probe_completion,
)


class TestErrorMessages:
    """E2: Error messages must be clean, without tracebacks, unhandled tokens, or hardcoded English."""

    def test_tab_errors_have_no_english_prefix(
        self, tmp_path: Path
    ) -> None:
        """Tab errors have no English prefix.

        Earlier: MergeView and CutView display error status via `Error: {message}`"""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = CutView(queue_manager=qm)
        view.retranslate_ui()

        # Simulate task error event
        view._active_task_ids = ["task_err_1"]
        view._on_queue_task_error("task_err_1", "FFmpeg crashed")

        status_text = view.lbl_status.text()
        # In a fully internationalized application, prefix should not be hardcoded untranslated ASCII "Error: "
        assert not status_text.startswith("Error: "), (
            f"CutView uses hardcoded English 'Error: ' prefix: '{status_text}'"
        )


def test_the_check_message_is_in_one_language(tmp_path: Path, make_synthetic_audio) -> None:
    """3C: the check message is in one language only."""
    f1 = make_synthetic_audio("v3c_1.wav", duration_sec=0.5)
    f2 = make_synthetic_audio("v3c_2.mp3", duration_sec=0.5)

    # 1. Test in English
    win_en = MainWindow(config_dir=tmp_path / "en")
    win_en._on_language_changed("en")
    win_en.show()
    QApplication.processEvents()

    mv_en = win_en.merge_view
    mv_en.add_files([f1, f2])
    QApplication.processEvents()
    _wait_for_probe_completion(mv_en)
    mv_en.btn_merge_now.click()
    _wait_for_merge_completion(mv_en)

    msg_en = mv_en.lbl_success_message.text().lower()
    for forbidden in ("weryfikacja", "próbek", "czasowa"):
        assert forbidden not in msg_en, f"English message contains Polish word '{forbidden}': {msg_en!r}"

    # 2. Test in Polish
    win_pl = MainWindow(config_dir=tmp_path / "pl")
    win_pl._on_language_changed("pl")
    win_pl.show()
    QApplication.processEvents()

    mv_pl = win_pl.merge_view
    mv_pl.add_files([f1, f2])
    QApplication.processEvents()
    _wait_for_probe_completion(mv_pl)
    mv_pl.btn_merge_now.click()
    _wait_for_merge_completion(mv_pl)

    msg_pl = mv_pl.lbl_success_message.text().lower()
    for forbidden in ("verification", "samples", "tolerance"):
        assert forbidden not in msg_pl, f"Polish message contains English word '{forbidden}': {msg_pl!r}"
