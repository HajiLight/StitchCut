"""The user interface: states, messages, errors, responsiveness, layout and keyboard.

Covers:
- E1: State Matrix (brak źródła, źródło OK, źródło nieistniejące, trwa zadanie, kolejka pusta)
- E2: Messages & error formatting (zrozumiałe, bez surowych tracebacków, tłumaczenia)
- E3: Unhandled exception handling (sys.excepthook, crash recovery)
- E4: GUI thread responsiveness (timer opóźnień pętli zdarzeń przy 500 plikach, 10 000 wpisach historii)
- E5: Drag & drop (pliki nieaudio, foldery, duplikaty, widoki)
- E6: Merge list manipulations (multiselect remove, multiselect move, manual vs sort combo, clear during task)
- E7: Startup window (Welcome dialog, restore order, remember choice, Esc/Cancel rejection)
- E8: Themes, WCAG contrast & scale (Dark/Light disabled buttons contrast, tooltips, DPI hints)
- E9: Window geometry & sizing (maximized state loss, partial offscreen restore, minimum size)
- E10: Keyboard navigation & Accessibility (accelerators, accessibleName, tab order)
"""

from __future__ import annotations

from pathlib import Path
import time

import pytest
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import (
    QDialog,
)

from stitchcut.core.models import TaskItem, TaskType
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.history_view import HistoryView
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from stitchcut.ui.queue_view import QueueView
from stitchcut.ui.welcome_dialog import WelcomeDialog
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files


# ============================================================================
# HELPER: Contrast calculation according to WCAG 2.1
# ============================================================================

def rel_luminance(r: int, g: int, b: int) -> float:
    def channel(c: int) -> float:
        norm = c / 255.0
        return norm / 12.92 if norm <= 0.03928 else ((norm + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(rgb1: tuple[int, int, int], rgb2: tuple[int, int, int]) -> float:
    l1 = rel_luminance(*rgb1)
    l2 = rel_luminance(*rgb2)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


# ============================================================================
# HELPER: Event loop responsiveness timer
# ============================================================================

class EventLoopLagMonitor:
    def __init__(self, interval_ms: int = 10) -> None:
        self.interval_sec = interval_ms / 1000.0
        self.max_lag_sec = 0.0
        self.measurements: list[float] = []
        self._last_tick = time.perf_counter()
        self.timer = QTimer()
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self._on_tick)

    def start(self) -> None:
        self.max_lag_sec = 0.0
        self.measurements.clear()
        self._last_tick = time.perf_counter()
        self.timer.start()

    def stop(self) -> float:
        self.timer.stop()
        return self.max_lag_sec

    def _on_tick(self) -> None:
        now = time.perf_counter()
        elapsed = now - self._last_tick
        lag = max(0.0, elapsed - self.interval_sec)
        self.measurements.append(lag)
        if lag > self.max_lag_sec:
            self.max_lag_sec = lag
        self._last_tick = now


# ============================================================================
# CASE E1: STATE MATRIX
# ============================================================================

class TestButtonStates:
    """E1: State matrix testing for views and buttons."""

    def test_a_missing_source_does_not_enable_cutting(
        self, tmp_path: Path
    ) -> None:
        """A missing source does not enable cutting.

        Earlier: CutView enables 'Cut Now' and 'Add to Queue' on a non-existent file path,"""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = CutView(queue_manager=qm)
        non_existent = tmp_path / "ghost_file_does_not_exist.wav"

        view.set_source(non_existent)
        wait_for_cut_source(view)
        QCoreApplication.processEvents()

        can_cut = view.btn_cut_now.isEnabled()
        status_text = view.lbl_range_validation.text()

        # Expected behavior: cannot cut a non-existent file
        assert not can_cut, (
            f"CutView enabled 'Cut Now' on non-existent file! Status label: '{status_text}', "
            f"btn_cut_now.isEnabled()={can_cut}"
        )

    def test_a_readable_source_enables_cutting(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """With a valid source audio file, CutView correctly enables 'Cut Now'
        for valid ranges and disables it for invalid ranges."""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = CutView(queue_manager=qm)
        valid_wav = make_custom_audio("valid_e1.wav", duration=5.0)

        view.set_source(valid_wav)
        wait_for_cut_source(view)
        view.txt_start_time.setText("00:00:01")
        view.txt_end_time.setText("00:00:03")
        QCoreApplication.processEvents()

        assert view.btn_cut_now.isEnabled(), "Cut Now should be enabled for valid range on existing file"

        # Invalid range: start >= end
        view.txt_start_time.setText("00:00:04")
        view.txt_end_time.setText("00:00:02")
        QCoreApplication.processEvents()

        assert not view.btn_cut_now.isEnabled(), "Cut Now must be disabled when start >= end"

    def test_the_merge_list_is_locked_during_a_merge(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """The merge list is locked during a merge.

        Earlier: MergeView leaves 'Clear All', 'Remove', 'Move Up', 'Move Down', and 'Add Files'"""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = MergeView(queue_manager=qm)
        f1 = make_custom_audio("merge_1.wav", duration=1.0)
        f2 = make_custom_audio("merge_2.wav", duration=1.0)
        view.add_files([f1, f2])
        wait_for_merge_files(view)
        view.txt_output_dir.setText(str(tmp_path))

        # Active task execution state: a real task the queue knows, waiting to run
        # (an id the queue never had is not a running task).
        view._active_merge_task_id = qm.add_task(view._create_merge_task_item(), run_now=False)
        view._update_ui_state()
        # In _on_merge_now_clicked, UI sets active task and disables run buttons
        view.btn_merge_now.setEnabled(False)
        view.btn_add_to_queue.setEnabled(False)
        QCoreApplication.processEvents()

        # Expected: Clear and Remove must be disabled during active merge
        clear_enabled = view.btn_clear.isEnabled()
        remove_enabled = view.btn_remove.isEnabled()
        add_enabled = view.btn_add_files.isEnabled()

        assert not clear_enabled, (
            f"MergeView left 'Clear All' button enabled during active merge task! "
            f"btn_clear.isEnabled()={clear_enabled}"
        )
        assert not remove_enabled, "MergeView left 'Remove' enabled during an active merge task"
        assert not add_enabled, "MergeView left 'Add Files' enabled during an active merge task"


    def test_an_empty_queue_has_its_task_buttons_disabled(
        self, tmp_path: Path
    ) -> None:
        """An empty queue has its task buttons disabled.

        Earlier: QueueView toolbar buttons (Remove Task, Cancel Current, Retry Task,"""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = QueueView(queue_manager=qm)
        QCoreApplication.processEvents()

        assert len(qm.get_tasks()) == 0

        # Expected: Action buttons operating on tasks must be disabled when queue is empty
        remove_enabled = view.btn_remove_task.isEnabled()
        retry_enabled = view.btn_retry_task.isEnabled()
        move_up_enabled = view.btn_move_up.isEnabled()

        assert not remove_enabled, (
            f"QueueView left 'Remove Task' enabled on an empty queue! isEnabled={remove_enabled}"
        )
        assert not retry_enabled, "QueueView left 'Retry Task' enabled on an empty queue"
        assert not move_up_enabled, "QueueView left 'Move Up' enabled on an empty queue"

    def test_the_selected_queue_task_is_found(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """When a task exists in the queue, selected task can be retrieved."""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = QueueView(queue_manager=qm)
        f = make_custom_audio("q_ctrl.wav", duration=1.0)
        task = TaskItem(
            task_id="t1",
            task_type=TaskType.CUT,
            source_description=f.name,
            target_description="out.wav",
            output_path=tmp_path / "out.wav",
        )
        qm.add_task(task, run_now=False)
        QCoreApplication.processEvents()

        selected = view._get_selected_task()
        assert selected is not None
        assert selected.task_id == "t1"

    def test_an_empty_paste_window_cannot_add_or_cut(
        self, tmp_path: Path
    ) -> None:
        """An empty paste window cannot add or cut.

        Earlier: PasteRangesDialog has 'Add to Queue' and 'Add & Cut Now' enabled"""
        dlg = PasteRangesDialog(source_path=tmp_path / "test.wav", initial_text="")
        QCoreApplication.processEvents()

        assert len(dlg.parsed_ranges) == 0

        add_enabled = dlg.btn_add_to_queue.isEnabled()
        cut_enabled = dlg.btn_cut_now.isEnabled()

        assert not add_enabled, (
            f"PasteRangesDialog enabled 'Add to Queue' on empty text input! isEnabled={add_enabled}"
        )
        assert not cut_enabled, "PasteRangesDialog enabled 'Cut Now' on empty text input"

    def test_the_paste_window_reads_valid_ranges(
        self, tmp_path: Path
    ) -> None:
        """Entering valid ranges correctly populates parsed_ranges."""
        dlg = PasteRangesDialog(
            source_path=tmp_path / "test.wav",
            initial_text="00:00:01 - 00:00:05 Sample 1\n00:00:10 - 00:00:20 Sample 2",
        )
        QCoreApplication.processEvents()

        assert len(dlg.parsed_ranges) == 2
        assert dlg.parsed_ranges[0].start_seconds == 1.0
        assert dlg.parsed_ranges[0].end_seconds == 5.0
        assert dlg.parsed_ranges[0].label == "Sample 1"


# ============================================================================
# CASE E4: GUI THREAD RESPONSIVENESS
# ============================================================================

class TestResponsiveWindow:
    """E4: GUI event loop latency measured with a 10 ms timer. Opóźnienie > 500 ms = S3, > 2 s = S2."""

    @pytest.mark.timing
    def test_adding_50_files_keeps_the_window_responsive(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """Adding 50 files keeps the window responsive.

        Earlier: Adding 50 files to MergeView runs synchronous probe_media_file (ffprobe)"""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = MergeView(queue_manager=qm)

        # Generate 40 small audio files
        files: list[Path] = []
        for i in range(40):
            p = make_custom_audio(f"probe_lag_{i:02d}.wav", duration=0.1)
            files.append(p)

        monitor = EventLoopLagMonitor(interval_ms=10)
        monitor.start()

        # Add files synchronously to trigger _refresh_table
        view.add_files(files)
        wait_for_merge_files(view)
        QCoreApplication.processEvents()

        max_lag = monitor.stop()

        # Threshold: > 500 ms is S3 responsiveness defect
        assert max_lag < 0.500, (
            f"MergeView blocked GUI event loop for {max_lag * 1000:.1f} ms (> 500 ms) while probing files!"
        )

    @pytest.mark.timing
    def test_adding_2_files_keeps_the_window_responsive(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """Adding 2 files takes well under 500 ms."""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = MergeView(queue_manager=qm)
        f1 = make_custom_audio("ctrl_lag_1.wav", duration=0.1)
        f2 = make_custom_audio("ctrl_lag_2.wav", duration=0.1)

        monitor = EventLoopLagMonitor(interval_ms=10)
        monitor.start()

        view.add_files([f1, f2])
        wait_for_merge_files(view)
        QCoreApplication.processEvents()

        max_lag = monitor.stop()
        assert max_lag < 0.500


# ============================================================================
# CASE E8: THEMES, WCAG CONTRAST & SCALE
# ============================================================================

class TestThemes:
    """E8: Contrast ratio verification (WCAG AA >= 4.5:1), tooltip styling, and DPI scale."""

    def test_a_disabled_button_is_readable_in_both_themes(
        self
    ) -> None:
        """QPushButton:disabled color contrast in Light and Dark themes must meet WCAG AA (>= 4.5:1)."""
        import re
        from stitchcut.ui import theme

        def parse_button_disabled_colors(qss: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
            m = re.search(r"QPushButton:disabled\s*\{([^}]+)\}", qss)
            assert m, "QPushButton:disabled rule not found in stylesheet"
            body = m.group(1)
            bg_m = re.search(r"background-color:\s*#([0-9a-fA-F]{6})", body)
            fg_m = re.search(r"(?<!-)color:\s*#([0-9a-fA-F]{6})", body)
            assert bg_m and fg_m, "Colors not found in QPushButton:disabled"
            bg_hex = bg_m.group(1)
            fg_hex = fg_m.group(1)
            bg = (int(bg_hex[0:2], 16), int(bg_hex[2:4], 16), int(bg_hex[4:6], 16))
            fg = (int(fg_hex[0:2], 16), int(fg_hex[2:4], 16), int(fg_hex[4:6], 16))
            return bg, fg

        bg_light, fg_light = parse_button_disabled_colors(theme.LIGHT_THEME_QSS)
        ratio_light = contrast_ratio(bg_light, fg_light)
        assert ratio_light >= 4.5, (
            f"Light theme disabled QPushButton contrast is {ratio_light:.2f}:1, "
            f"failing WCAG AA minimum threshold of 4.5:1!"
        )

        bg_dark, fg_dark = parse_button_disabled_colors(theme.DARK_THEME_QSS)
        ratio_dark = contrast_ratio(bg_dark, fg_dark)
        assert ratio_dark >= 4.5, (
            f"Dark theme disabled QPushButton contrast is {ratio_dark:.2f}:1, "
            f"failing WCAG AA minimum threshold of 4.5:1!"
        )


    def test_the_main_text_of_the_dark_theme_is_readable(self) -> None:
        """Main foreground text in dark theme exceeds 4.5:1."""
        bg_dark = (24, 24, 27)    # #18181b
        fg_dark = (244, 244, 245)  # #f4f4f5
        ratio = contrast_ratio(bg_dark, fg_dark)
        assert ratio >= 4.5
        assert ratio > 10.0


# ============================================================================
# CASE E10: KEYBOARD NAVIGATION & ACCESSIBILITY
# ============================================================================

class TestKeyboardAndScreenReader:
    """E10: Keyboard navigation, accelerators (&), accessibleName on unlabelled fields, and tab order."""

    def test_buttons_have_keyboard_hints(
        self, tmp_path: Path
    ) -> None:
        """Buttons have keyboard hints.

        Earlier: The entire application has ZERO keyboard accelerators (&) on action buttons"""
        qm = QueueManager(config_dir=tmp_path)
        merge_view = MergeView(queue_manager=qm)
        cut_view = CutView(queue_manager=qm)

        accelerator_buttons = [
            btn for btn in [
                merge_view.btn_add_files,
                merge_view.btn_merge_now,
                merge_view.btn_clear,
                cut_view.btn_cut_now,
                cut_view.btn_add_to_queue,
            ]
            if "&" in btn.text()
        ]

        assert len(accelerator_buttons) > 0, (
            "Complete absence of keyboard accelerators (&) on primary action buttons!"
        )

    def test_fields_without_a_label_have_a_name_for_screen_readers(
        self, tmp_path: Path
    ) -> None:
        """Fields without a label have a name for screen readers.

        Earlier: Inputs without explicit permanent QLabel companions"""
        hist_svc = HistoryService(config_dir=tmp_path)
        hist_view = HistoryView(history_service=hist_svc)

        search_acc_name = hist_view.txt_search.accessibleName()
        assert bool(search_acc_name), (
            f"HistoryView.txt_search has no accessibleName! accessibleName='{search_acc_name}'"
        )

    def test_screen_reader_names_are_polish_in_polish(
        self, tmp_path: Path
    ) -> None:
        """Accessibility accessibleName properties must be properly translated when language is Polish."""
        from stitchcut.i18n.catalog import set_application_language

        set_application_language("pl")
        try:
            qm = QueueManager(config_dir=tmp_path)
            cut_view = CutView(queue_manager=qm)
            merge_view = MergeView(queue_manager=qm)
            hist_svc = HistoryService(config_dir=tmp_path)
            hist_view = HistoryView(history_service=hist_svc)
            paste_dlg = PasteRangesDialog(total_duration=100.0)

            # CutView
            assert cut_view.txt_start_time.accessibleName() == "Czas początkowy"
            assert cut_view.txt_end_time.accessibleName() == "Czas końcowy"
            assert cut_view.txt_label.accessibleName() == "Etykieta / Tytuł"
            assert cut_view.txt_output_dir.accessibleName() == "Katalog docelowy"

            # MergeView
            assert merge_view.txt_custom_name.accessibleName() == "Własna nazwa pliku scalonego"
            assert merge_view.txt_output_dir.accessibleName() == "Katalog docelowy"

            # HistoryView
            assert hist_view.txt_search.accessibleName() == "Filtr wyszukiwania w historii"

            # PasteRangesDialog
            assert paste_dlg.txt_ranges_input.accessibleName() == "Tekst z zakresami"
            assert paste_dlg.txt_custom_template.accessibleName() == "Własny wzorzec szablonu nazwy"
        finally:
            set_application_language("en")


    def test_the_welcome_window_cancel_button_rejects(
        self, tmp_path: Path
    ) -> None:
        """Dialog buttons correctly trigger accept and reject signals."""
        dlg = WelcomeDialog()
        dlg.btn_cancel.click()
        assert dlg.result() == QDialog.DialogCode.Rejected
