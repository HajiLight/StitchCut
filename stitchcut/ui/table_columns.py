"""Column widths that keep headers and short cell words whole, in every language."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from PySide6.QtWidgets import QTableWidget

# The item margins of the themes (8 px a side), the margins of the style and the grid line:
# 23 px measured in both themes (QTableWidget.sizeHintForColumn).
_CELL_PADDING = 24


def fit_columns(table: QTableWidget, words: Mapping[int, Iterable[str]] | None = None) -> None:
    """Widens every column whose header, or one of ``words`` shown in it, would be cut off.

    Columns are never made narrower than they are: the default widths and what the user
    dragged stay.  The stretched last column takes the rest of the table anyway.
    """
    table.ensurePolished()
    header = table.horizontalHeader()
    header.ensurePolished()
    metrics = table.fontMetrics()
    last = table.columnCount() - 1
    for column in range(table.columnCount()):
        if column == last and header.stretchLastSection():
            continue
        needed = header.sectionSizeFromContents(column).width()
        for word in (words or {}).get(column, ()):
            needed = max(needed, metrics.horizontalAdvance(word) + _CELL_PADDING)
        if header.sectionSize(column) < needed:
            header.resizeSection(column, needed)
