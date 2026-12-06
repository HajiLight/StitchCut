"""The Cut buttons are on screen without scrolling, at the default and the smallest size.

At 1280x800 "Cut Now" was below the edge of the window, inside the scrolled area, and nothing
suggested scrolling.  Measured on the real window in Polish and English.
"""

from __future__ import annotations


import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect

from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source


def _visible_rect(widget) -> QRect:
    """The part of ``widget`` the user sees: clipped by every parent, the scrolled area too."""
    rect = QRect(widget.mapTo(widget.window(), QPoint(0, 0)), widget.size())
    parent = widget.parentWidget()
    while parent is not None:
        rect = rect.intersected(QRect(parent.mapTo(widget.window(), QPoint(0, 0)), parent.size()))
        parent = parent.parentWidget()
    return rect


@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize("size", [(1280, 800), (850, 580)])
def test_the_cut_buttons_are_fully_visible(tmp_path, language, size):
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    window.resize(*size)
    window.show()
    view = window.cut_view
    view.set_source(write_wav(tmp_path / "a.wav", seconds=2.0))
    wait_for_cut_source(view)
    window.tabs.setCurrentWidget(view)
    view.scroll_area.verticalScrollBar().setValue(0)
    QCoreApplication.processEvents()

    for button in (view.btn_cut_now, view.btn_add_to_queue):
        assert button.isVisible()
        whole = QRect(button.mapTo(window, QPoint(0, 0)), button.size())
        assert _visible_rect(button) == whole, (button.text(), whole, _visible_rect(button))
    window.close()
