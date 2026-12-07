"""Scrolling a tab with the pointer above a drop-down list changed the list.

The author's cuts came out as "01_04h11m24s-..." instead of "<source>_04h11m24s-...": one turn
of the wheel had moved the naming template to the next one, and the session kept it.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox

from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog


def turn_wheel(widget, delta: int) -> None:
    at = QPoint(5, 5)
    event = QWheelEvent(QPointF(at), QPointF(widget.mapToGlobal(at)), QPoint(), QPoint(0, delta),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


def test_the_wheel_changes_no_list_anywhere(tmp_path):
    window = MainWindow(config_dir=tmp_path)
    dialog = PasteRangesDialog(parent=window)
    try:
        lists = [c for c in window.findChildren(QComboBox) if c.count() > 1]
        assert dialog.combo_template in lists and window.cut_view.combo_cut_template in lists
        assert len(lists) >= 13
        for combo in lists:
            combo.setEnabled(True)
            combo.setFocus()
            before = combo.currentIndex()
            for delta in (-120, 120, 120):
                turn_wheel(combo, delta)
                assert combo.currentIndex() == before, combo.itemText(before)
    finally:
        dialog.deleteLater()
        window.close()


def test_the_tab_scrolls_and_the_keyboard_still_works(tmp_path):
    window = MainWindow(config_dir=tmp_path)
    try:
        window.resize(900, 480)
        window.tabs.setCurrentWidget(window.cut_view)
        window.show()
        QApplication.processEvents()
        bar = window.cut_view.scroll_area.verticalScrollBar()
        assert bar.maximum() > 0
        combo = window.cut_view.combo_cut_template
        window.cut_view.scroll_area.ensureWidgetVisible(combo)
        QApplication.processEvents()
        before = bar.value()
        # Through the window, as from a real mouse: an event sent to the list itself stays there.
        at = QPointF(combo.mapTo(window, QPoint(5, 5)))
        delta = 120 if before else -120
        QTest.wheelEvent(window.windowHandle(), at, QPoint(0, delta))
        QApplication.processEvents()
        assert (bar.value() - before) * delta < 0
        assert combo.currentData() == "{source}_{start}-{end}"
        QTest.keyClick(combo, Qt.Key.Key_Down)
        assert combo.currentIndex() == 1
    finally:
        window.close()


def test_the_naming_template_is_kept_for_the_next_start(tmp_path):
    for chosen in ("{label}_{start}-{end}", "{source}_{start}-{end}"):
        window = MainWindow(config_dir=tmp_path)
        combo = window.cut_view.combo_cut_template
        combo.setCurrentIndex(combo.findData(chosen))
        window.close()
        again = MainWindow(config_dir=tmp_path)
        assert again.cut_view.combo_cut_template.currentData() == chosen
        again.close()
