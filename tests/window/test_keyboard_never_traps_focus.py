"""Tab and Shift+Tab leave every control, in every tab and dialog: the keyboard is never trapped.

Found with the built program used by keyboard only (Stage 9): once the Merge list had files, Tab
moved from cell to cell and wrapped around inside the table, Shift+Tab too, and Ctrl+Tab did
nothing there.  The output folder, the name and "Merge Now" could not be reached any more.  The
same held for the tables of the queue, the history and the pasted ranges, and an editable text
box (the pasted range list) took Tab as a character.  Arrows still move inside a table.
"""

from __future__ import annotations

import shutil

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from stitchcut.ui.error_display import ErrorDetailsDialog
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


def focus_stops(root: QWidget) -> list[QWidget]:
    """Every control of ``root`` that Tab can reach now."""
    return [
        w for w in root.findChildren(QWidget)
        if w.isVisibleTo(root) and w.isEnabled() and w.focusPolicy() & Qt.FocusPolicy.TabFocus and w.focusProxy() is None
    ]


def trapped(root: QWidget) -> list[str]:
    """The controls that Tab or Shift+Tab does not leave."""
    found = []
    for widget in focus_stops(root):
        for key, modifier, name in ((Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "Tab"),
                                    (Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier, "Shift+Tab")):
            widget.setFocus(Qt.FocusReason.TabFocusReason)
            QApplication.processEvents()
            if QApplication.focusWidget() is not widget:
                continue
            for _ in range(3):  # three presses: a table that went round its cells never let go
                QTest.keyClick(widget, key, modifier)
                if modifier != Qt.KeyboardModifier.NoModifier:
                    # A click carries Shift without releasing it: Qt would keep "Shift is down" for later tests.
                    QTest.keyRelease(widget, Qt.Key.Key_Shift, Qt.KeyboardModifier.NoModifier)
                QApplication.processEvents()
                if QApplication.focusWidget() is not widget:
                    break
            else:
                found.append(f"{name} stays in {type(widget).__name__} '{widget.accessibleName() or widget.objectName()}'")
    return found


@pytest.fixture
def window_with_everything(tmp_path):
    """Files in Merge, a source in Cut, a finished task in the queue and in the history."""
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.show()
    window.activateWindow()
    merge = window.merge_view
    files = [write_wav(tmp_path / f"{n}.wav", seconds=0.2) for n in "abc"]
    merge.add_files(files)
    wait_for_merge_files(merge)
    merge.txt_output_dir.setText(str(tmp_path / "out"))
    merge.btn_merge_now.click()
    task = window.queue_manager.get_tasks()[-1]
    assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not window.queue_manager.has_live_process, 30), task.error_message
    merge.add_files(files)
    wait_for_merge_files(merge)
    window.cut_view.set_source(files[0])
    pump_until(lambda: not window.cut_view.is_probing_source, 30)
    yield window
    window.close()


def test_no_tab_of_the_window_traps_the_keyboard(window_with_everything):
    window = window_with_everything
    assert window.merge_view.table_files.rowCount() >= 3
    assert window.queue_view.table_queue.rowCount() >= 1
    assert window.history_view.table_history.rowCount() >= 1
    problems = []
    for index in range(window.tabs.count()):
        window.tabs.setCurrentIndex(index)
        QApplication.processEvents()
        problems += [f"{window.tabs.tabText(index)}: {p}" for p in trapped(window)]
    assert problems == []


def test_arrows_still_move_inside_the_merge_list(window_with_everything):
    table = window_with_everything.merge_view.table_files
    table.setFocus()
    table.setCurrentCell(0, 1)
    QTest.keyClick(table, Qt.Key.Key_Down)
    assert table.currentRow() == 1


def _checked_dialogs(monkeypatch) -> list[str]:
    """Replaces exec() of dialogs: each one is checked for traps instead of waiting for a person."""
    problems: list[str] = []

    def check(self):
        self.show()
        QApplication.processEvents()
        problems.extend(f"{type(self).__name__} '{self.windowTitle()}': {p}" for p in trapped(self))
        self.close()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", check)
    monkeypatch.setattr(ConversionPlanDialog, "exec", check)  # tests/conftest.py replaces it for the whole run
    return problems


def test_no_dialog_traps_the_keyboard(window_with_everything, monkeypatch):
    window = window_with_everything
    problems = _checked_dialogs(monkeypatch)
    window.queue_view.table_queue.selectRow(0)
    window.queue_view._on_show_command_clicked()
    window.history_view.table_history.selectRow(0)
    window.history_view._on_show_details_clicked()
    ranges = PasteRangesDialog(parent=window)
    ranges.txt_ranges_input.setPlainText("\n".join(["00:00:01 - 00:00:02 Wstep", "00:00:03 - 00:00:04"]))
    QApplication.processEvents()
    assert ranges.table_preview.rowCount() == 2
    for dialog in (
        ranges,
        ConversionPlanDialog(parent=window, plan=build_conversion_plan([probe_media_file(p) for p in window.merge_view._files[:2]], "flac")),
        ErrorDetailsDialog("Jedno zdanie.\nszczegoly", parent=window),
    ):
        dialog.exec()
    assert problems == []


@pytest.mark.parametrize("language", ["pl", "en"])
def test_every_tab_stop_reached_by_real_tab_presses_has_a_name(window_with_everything, language):
    """Before: the tab bar and the scrolled page of Merge, Cut and Settings were read with no name."""
    window = window_with_everything
    set_application_language(language)
    window.retranslate_ui()
    unnamed = []
    for index in range(window.tabs.count()):
        window.tabs.setCurrentIndex(index)
        window.tabs.setFocus(Qt.FocusReason.TabFocusReason)
        QApplication.processEvents()
        seen = []
        for _ in range(80):
            widget = QApplication.focusWidget()
            if widget in seen:
                break
            seen.append(widget)
            interface = QAccessible.queryAccessibleInterface(widget)
            if not (interface.text(QAccessible.Text.Name) if interface else "").strip():
                unnamed.append(f"{window.tabs.tabText(index)}: {type(widget).__name__}")
            QTest.keyClick(widget, Qt.Key.Key_Tab)
            QApplication.processEvents()
        assert len(seen) > 3, [type(w).__name__ for w in seen]
    assert unnamed == [], " | ".join(unnamed)


@pytest.mark.parametrize(("language", "name"), [("pl", "Zakładki programu"), ("en", "Tabs of the program")])
def test_the_tabs_have_a_name(window_with_everything, language, name):
    """UI Automation reported the tab widget itself as the focused group, with no name."""
    window = window_with_everything
    set_application_language(language)
    window.retranslate_ui()
    assert QAccessible.queryAccessibleInterface(window.tabs).text(QAccessible.Text.Name) == name


def test_every_tab_stop_of_every_dialog_has_a_name(window_with_everything, monkeypatch):
    """Found in Windows Sandbox (Stage 9): the plan window opens with the focus in its text, which had no name."""
    window = window_with_everything
    unnamed: list[str] = []

    def check(self):
        self.show()
        QApplication.processEvents()
        for widget in focus_stops(self):
            interface = QAccessible.queryAccessibleInterface(widget)
            if not (interface.text(QAccessible.Text.Name) if interface else "").strip():
                unnamed.append(f"{type(self).__name__} '{self.windowTitle()}': {type(widget).__name__}")
        self.close()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", check)
    monkeypatch.setattr(ConversionPlanDialog, "exec", check)  # tests/conftest.py replaces it for the whole run
    window.queue_view.table_queue.selectRow(0)
    window.queue_view._on_show_command_clicked()
    window.history_view.table_history.selectRow(0)
    window.history_view._on_show_details_clicked()
    for dialog in (
        PasteRangesDialog(parent=window),
        ConversionPlanDialog(parent=window, plan=build_conversion_plan([probe_media_file(p) for p in window.merge_view._files[:2]], "flac")),
        ErrorDetailsDialog("Jedno zdanie.\nszczegoly", parent=window),
    ):
        dialog.exec()
    window._show_about_dialog()
    assert unnamed == [], " | ".join(unnamed)
