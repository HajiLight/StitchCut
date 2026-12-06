"""Layout that puts its widgets in a row and wraps to the next row when they do not fit."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QLayoutItem, QWidget


def labeled_field(label: QLabel, field: QWidget, spacing: int = 6) -> QWidget:
    """A label with its field as one piece, so a FlowLayout never separates them."""
    box = QWidget()
    box.setObjectName("labeledField")
    box.setStyleSheet("#labeledField, #labeledField > QLabel { background: transparent; }")
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    layout.addWidget(label)
    layout.addWidget(field)
    return box


class FlowLayout(QLayout):
    """Every widget keeps the width it asks for, whatever the language or the window size."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)
        self._items: list[QLayoutItem] = []

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        """The widest widget, except that text which can wrap only needs its own minimum."""
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize() if item.hasHeightForWidth() else item.sizeHint())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _arrange(self, rect: QRect, apply: bool) -> int:
        """Places the widgets (or only measures them) and returns the height they take."""
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = area.x()
        y = area.y()
        row_height = 0
        row: list[tuple[QLayoutItem, int, int, int]] = []  # item, x, width, height

        def finish_row() -> None:
            if apply:
                for item, item_x, item_width, item_height in row:
                    item.setGeometry(QRect(item_x, y + (row_height - item_height) // 2, item_width, item_height))
            row.clear()

        for item in self._items:
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            width = min(hint.width(), area.width())  # text longer than the row wraps inside it
            height = item.heightForWidth(width) if item.hasHeightForWidth() else hint.height()
            if x > area.x() and x + width > area.right() + 1:
                finish_row()
                x = area.x()
                y += row_height + self.spacing()
                row_height = 0
            row.append((item, x, width, height))
            x += width + self.spacing()
            row_height = max(row_height, height)
        finish_row()
        return y + row_height - rect.y() + margins.bottom()
