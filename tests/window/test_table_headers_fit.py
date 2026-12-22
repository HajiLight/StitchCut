"""Table headers and short cell texts are not cut off, in Polish and English.

At the default size the Polish headers read "zas trwani", "łębia bitow", and the queue showed
"Wycina..." and "Niepowodz...".  A column may make the table scroll sideways, but its header
and the words it always shows (type, status) fit in it.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QTableWidget

from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow

CELL_PADDING = 23  # the item margins as the tables count them (sizeHintForColumn)


def _cut_headers(table: QTableWidget) -> list[str]:
    header = table.horizontalHeader()
    cut = []
    for column in range(table.columnCount()):
        if header.isSectionHidden(column) or column == table.columnCount() - 1 and header.stretchLastSection():
            continue
        needed = header.sectionSizeFromContents(column).width()
        if header.sectionSize(column) < needed:
            cut.append(f"{table.horizontalHeaderItem(column).text()}: {header.sectionSize(column)} < {needed}")
    return cut


def _too_narrow_for(table: QTableWidget, column: int, words: list[str]) -> list[str]:
    metrics = table.fontMetrics()
    width = table.horizontalHeader().sectionSize(column)
    return [w for w in words if metrics.horizontalAdvance(w) + CELL_PADDING > width]


@pytest.fixture(params=["pl", "en"])
def window(request, tmp_path):
    win = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(request.param)
    win.retranslate_ui()
    win.resize(1280, 800)
    win.show()
    QCoreApplication.processEvents()
    yield win
    win.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_no_header_is_cut_off(window, theme):
    window._on_theme_changed(theme)
    QCoreApplication.processEvents()
    tables = {
        "merge": window.merge_view.table_files,
        "queue": window.queue_view.table_queue,
        "history": window.history_view.table_history,
    }
    cut = {name: _cut_headers(table) for name, table in tables.items()}
    assert not any(cut.values()), cut


def test_the_queue_shows_every_type_and_status_in_full(window):
    view = window.queue_view
    statuses = [view._format_status(s) for s in TaskStatus]
    types = [view.tr("Merge"), view.tr("Cut")]
    assert not _too_narrow_for(view.table_queue, 5, statuses)
    assert not _too_narrow_for(view.table_queue, 1, types)


def test_the_history_shows_every_type_and_status_in_full(window):
    view = window.history_view
    shown = (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.INTERRUPTED)
    assert not _too_narrow_for(view.table_history, 6, [view._format_status(s) for s in shown])
    assert not _too_narrow_for(view.table_history, 2, [view.tr("Merge"), view.tr("Cut")])

