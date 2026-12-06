"""The Queue tab buttons must be whole at the default window size and at the allowed minimum."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect
from PySide6.QtWidgets import QPushButton

from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow


def _toolbar_buttons(window: MainWindow) -> list[QPushButton]:
    view = window.queue_view
    return [
        view.btn_start_queue, view.btn_pause_queue, view.btn_cancel_task, view.btn_retry_task,
        view.btn_move_up, view.btn_move_down, view.btn_remove_task, view.btn_clear_finished,
        view.btn_open_output_dir, view.btn_show_command,
    ]


def _rect_in_view(button: QPushButton, window: MainWindow) -> QRect:
    return QRect(button.mapTo(window.queue_view, QPoint(0, 0)), button.size())


@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize(
    "size",
    ["default", "minimum"],
)
def test_every_queue_button_is_whole_and_table_is_usable(tmp_path, language, size):
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    window.show()
    if size == "default":
        assert (window.width(), window.height()) == (1280, 800)
    else:
        window.resize(window.minimumSize())
    window.tabs.setCurrentWidget(window.queue_view)
    QCoreApplication.processEvents()
    window.queue_view.layout().activate()
    QCoreApplication.processEvents()

    view_rect = window.queue_view.rect()
    rects = {}
    for button in _toolbar_buttons(window):
        rect = _rect_in_view(button, window)
        assert button.isVisible(), button.text()
        assert button.width() >= button.sizeHint().width(), (
            f"'{button.text()}' is cut: {button.width()} px of {button.sizeHint().width()} px at {window.size()}"
        )
        assert view_rect.contains(rect), f"'{button.text()}' is outside the tab: {rect} in {view_rect}"
        rects[button.text()] = rect

    names = list(rects)
    for i, first in enumerate(names):
        for second in names[i + 1:]:
            assert not rects[first].intersects(rects[second]), f"'{first}' overlaps '{second}'"

    toolbar_bottom = max(r.bottom() for r in rects.values())
    table = window.queue_view.table_queue
    assert table.geometry().top() > toolbar_bottom, "the table covers the buttons"
    assert table.height() >= 120, "the buttons leave no room for the table"


def test_buttons_follow_a_later_change_of_window_size(tmp_path):
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language("pl")
    window.retranslate_ui()
    window.show()
    window.tabs.setCurrentWidget(window.queue_view)

    for width, height in ((850, 580), (1280, 800), (1000, 600), (850, 580)):
        window.resize(width, height)
        QCoreApplication.processEvents()
        window.queue_view.layout().activate()
        QCoreApplication.processEvents()
        for button in _toolbar_buttons(window):
            assert button.width() >= button.sizeHint().width(), f"{button.text()} at {width}x{height}"
            assert window.queue_view.rect().contains(_rect_in_view(button, window)), f"{button.text()} at {width}x{height}"
