"""Keyboard use and the names screen readers read, on the real window, in Polish and English.

Found before: 9 lists and 2 tables had no accessible name (a screen reader said only "combo
box"), three lists in Settings were read as the title of their group, Tab jumped from the
output folder back to the format boxes, and the menu had no shortcut at all.  What a real
screen reader (NVDA, Narrator) says is checked by hand before a release.
"""

from __future__ import annotations

import shutil

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtGui import QAccessible, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QComboBox, QFileDialog, QGroupBox, QLineEdit, QTableWidget, QWidget,
)

from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")

CONTROLS = (QAbstractButton, QComboBox, QLineEdit, QTableWidget)


def accessible_name(widget: QWidget) -> str:
    interface = QAccessible.queryAccessibleInterface(widget)
    return (interface.text(QAccessible.Text.Name) if interface else "").strip()


@pytest.fixture(params=["pl", "en"])
def window(request, tmp_path):
    win = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(request.param)
    win.retranslate_ui()
    win.resize(1280, 800)
    win.show()
    win.merge_view.set_files([write_wav(tmp_path / "a.wav"), write_wav(tmp_path / "b.wav")])
    wait_for_merge_files(win.merge_view)
    win.merge_view.table_files.selectRow(0)
    win.cut_view.set_source(write_wav(tmp_path / "c.wav", seconds=2.0))
    wait_for_cut_source(win.cut_view)
    QCoreApplication.processEvents()
    yield win
    win.close()


def _visible_controls(page: QWidget) -> list[QWidget]:
    return [
        w for w in page.findChildren(QWidget)
        if isinstance(w, CONTROLS) and w.isVisibleTo(page) and not isinstance(w.parent(), QComboBox)
        and type(w).__name__ != "QAbstractButton" and "Corner" not in type(w).__name__
    ]


def test_every_control_has_its_own_name_for_a_screen_reader(window):
    unnamed: dict[str, list[str]] = {}
    for index in range(window.tabs.count()):
        window.tabs.setCurrentIndex(index)
        QCoreApplication.processEvents()
        page = window.tabs.widget(index)
        titles = {g.title().replace("&&", "&") for g in page.findChildren(QGroupBox)}
        for control in _visible_controls(page):
            name = accessible_name(control)
            if not name or name in titles:
                unnamed.setdefault(window.tabs.tabText(index), []).append(f"{type(control).__name__}: {name!r}")
    assert not unnamed, unnamed


def _tab_chain(page: QWidget, start: QWidget) -> list[QWidget]:
    chain, current = [], start
    for _ in range(300):
        if (
            isinstance(current, CONTROLS) and page.isAncestorOf(current) and current.isVisibleTo(page)
            and current.isEnabled() and current.focusPolicy() & Qt.FocusPolicy.TabFocus
        ):
            if current in chain:
                break
            chain.append(current)
        current = current.nextInFocusChain()
    return chain


def _reading_top(page: QWidget, widget: QWidget) -> int:
    """Where the widget is in reading order: the scrolled content first, then the bar under it."""
    content = getattr(page, "scroll_content", None)
    bar = getattr(page, "bottom_bar", None)
    if bar is not None and bar.isAncestorOf(widget):
        return content.height() + widget.mapTo(bar, QPoint(0, 0)).y()
    if content is not None and content.isAncestorOf(widget):
        return widget.mapTo(content, QPoint(0, 0)).y()
    return widget.mapTo(page, QPoint(0, 0)).y()


@pytest.mark.parametrize("tab", ["merge_view", "cut_view"])
def test_tab_goes_through_the_tab_from_top_to_bottom(window, tab):
    page = getattr(window, tab)
    window.tabs.setCurrentWidget(page)
    QCoreApplication.processEvents()
    focusable = [w for w in _visible_controls(page) if w.isEnabled() and w.focusPolicy() & Qt.FocusPolicy.TabFocus]
    first = min(focusable, key=lambda w: (_reading_top(page, w), w.mapTo(page, QPoint(0, 0)).x()))
    chain = _tab_chain(page, first)
    assert set(focusable) <= set(chain), [accessible_name(w) for w in focusable if w not in chain]
    tops = [_reading_top(page, w) for w in chain]
    jumps = [(accessible_name(a), accessible_name(b)) for a, b, ya, yb in zip(chain, chain[1:], tops, tops[1:]) if yb < ya - 12]
    assert not jumps, jumps


def test_the_menu_has_shortcuts(window):
    actions = {a.objectName(): a for a in window.findChildren(type(window.menuBar().actions()[0])) if a.objectName()}
    assert actions["action_exit"].shortcut() == QKeySequence("Ctrl+Q")
    assert actions["action_about"].shortcut() == QKeySequence("F1")


@pytest.mark.parametrize(("tab", "dialog_function"), [("merge_view", "getOpenFileNames"), ("cut_view", "getOpenFileName")])
def test_ctrl_o_opens_the_files_of_the_tab(window, monkeypatch, tab, dialog_function):
    asked = []
    monkeypatch.setattr(QFileDialog, dialog_function, staticmethod(lambda *a, **k: (asked.append(True), ([] if dialog_function.endswith("s") else "", ""))[1]))
    page = getattr(window, tab)
    window.tabs.setCurrentWidget(page)
    page.setFocus()
    QCoreApplication.processEvents()
    QTest.keyClick(QApplication.focusWidget() or page, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
    QCoreApplication.processEvents()
    assert asked == [True]


@pytest.mark.parametrize(("tab", "button"), [("merge_view", "btn_merge_now"), ("cut_view", "btn_cut_now")])
def test_ctrl_enter_runs_the_main_button(window, monkeypatch, tab, button):
    pressed = []
    page = getattr(window, tab)
    getattr(page, button).clicked.disconnect()
    getattr(page, button).clicked.connect(lambda: pressed.append(True))
    window.tabs.setCurrentWidget(page)
    page.setFocus()
    QCoreApplication.processEvents()
    assert getattr(page, button).isEnabled()
    QTest.keyClick(QApplication.focusWidget() or page, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    QCoreApplication.processEvents()
    assert pressed == [True]
    assert getattr(page, button).toolTip()  # the shortcut is written on the button's tooltip
