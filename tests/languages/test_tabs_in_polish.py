"""Lists and texts of the tabs in Polish."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files

AudioFactory = Callable[..., Path]


class TestTabsInPolish:
    """Attacks on dynamic zero-restart i18n, static AST compliance, and untranslated ComboBoxes."""


    def test_lists_are_polish_after_switching_to_polish(self, tmp_path: Path) -> None:
        """Lists are Polish after switching to Polish.

        Earlier: Switching to Polish leaves ComboBox items in English because retranslate_ui() ignores them."""
        win = MainWindow(config_dir=tmp_path)
        win.show()
        QApplication.processEvents()

        # Switch language to Polish via settings combo
        pl_idx = win.settings_view.combo_language.findData("pl")
        win.settings_view.combo_language.setCurrentIndex(pl_idx)
        QApplication.processEvents()

        # Earlier: ComboBox items across multiple views were never retranslated in retranslate_ui()!
        # 1. MergeView combo_sort
        sort_text_0 = win.merge_view.combo_sort.itemText(0)
        assert sort_text_0 != "Manual / Drop Order", (
            f"MergeView.combo_sort item 0 is '{sort_text_0}'! "
            "It was never translated to 'Kolejność ręczna / dodania'!"
        )

        # 2. MergeView combo_template
        tmpl_text_0 = win.merge_view.combo_template.itemText(0)
        assert tmpl_text_0 != "Date Range ({first_date}-{last_date})", (
            f"MergeView.combo_template item 0 is '{tmpl_text_0}'! "
            "It was never translated to Polish!"
        )

        # 3. HistoryView combo_status_filter
        status_text_0 = win.history_view.combo_status_filter.itemText(0)
        assert status_text_0 != "All Statuses", (
            f"HistoryView.combo_status_filter item 0 is '{status_text_0}'! "
            "It was never translated to 'Wszystkie statusy'!"
        )

        win.close()

    def test_texts_built_by_the_tabs_are_polish(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Texts built by the tabs are Polish.

        Earlier: Views construct hardcoded English strings into UI labels and task descriptions."""
        f1 = make_synthetic_audio("f1.wav", duration_sec=1.0)
        f2 = make_synthetic_audio("f2.mp3", duration_sec=1.0)  # Incompatible streams!

        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)
        set_application_language("pl")
        mv.retranslate_ui()

        # 1. Stream differences description in MergeView
        mv.set_files([f1, f2])
        wait_for_merge_files(mv)
        QApplication.processEvents()
        compat_text = mv.lbl_compatibility.text()

        # Earlier: merge_view.py hardcodes 'stream differences detected'
        assert "stream differences detected" not in compat_text, (
            f"Hardcoded English text '{compat_text}' in Polish mode!"
        )

        # 2. Merge task source description hardcodes 'Merge ... files'
        task = mv._create_merge_task_item()
        assert not task.source_description.startswith("Merge "), (
            f"Hardcoded English '{task.source_description}' in task model!"
        )
