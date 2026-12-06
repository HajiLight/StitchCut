"""Labels for file names and paths that never make the window wider (wrapped or shortened in the middle)."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

# A name without spaces cannot wrap at a word: QLabel then asks for its whole width.
_WRAP = Qt.TextFlag.TextWrapAnywhere
_MIN_CHARACTERS = 12


class WrapAnywhereLabel(QLabel):
    """Plain text that wraps at any character; the whole text stays readable, nothing is cut."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def _margins(self) -> QSize:
        m = self.contentsMargins()
        return QSize(m.left() + m.right() + 2 * self.margin(), m.top() + m.bottom() + 2 * self.margin())

    def minimumSizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        extra = self._margins()
        return QSize(metrics.averageCharWidth() * _MIN_CHARACTERS + extra.width(), metrics.height() + extra.height())

    def sizeHint(self) -> QSize:
        width = self.fontMetrics().horizontalAdvance(self.text()) + self._margins().width()
        return QSize(width, self.heightForWidth(width))

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        extra = self._margins()
        room = max(1, width - extra.width())
        text = self.text() or " "
        bounds = self.fontMetrics().boundingRect(QRect(0, 0, room, 1_000_000), int(self.alignment()) | int(_WRAP), text)
        return bounds.height() + extra.height()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt name
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        rect = self.contentsRect().adjusted(self.margin(), self.margin(), -self.margin(), -self.margin())
        painter.drawText(rect, int(self.alignment()) | int(_WRAP), self.text())
        painter.end()


class MiddleElidedLabel(QLabel):
    """One line of plain text for a file name: never broken inside the name.

    When the room is too small, the middle of the text is replaced by "…" so its start and its
    extension stay visible; text() keeps the whole text and the tooltip shows it (or what
    setToolTip gave, such as the whole path).  Like WrapAnywhereLabel, a long name never makes
    the window wider.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        super().setToolTip(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt name
        super().setText(text)
        super().setToolTip(text)
        self.updateGeometry()

    def _margins(self) -> QSize:
        m = self.contentsMargins()
        return QSize(m.left() + m.right() + 2 * self.margin(), m.top() + m.bottom() + 2 * self.margin())

    def _slack(self) -> int:
        # Painting at a scaled DPI can need a little more than the measured advance.
        return self.fontMetrics().averageCharWidth()

    def minimumSizeHint(self) -> QSize:
        metrics, extra = self.fontMetrics(), self._margins()
        return QSize(metrics.averageCharWidth() * _MIN_CHARACTERS + extra.width(), metrics.height() + extra.height())

    def sizeHint(self) -> QSize:
        metrics, extra = self.fontMetrics(), self._margins()
        return QSize(metrics.horizontalAdvance(self.text()) + self._slack() + extra.width(), metrics.height() + extra.height())

    def hasHeightForWidth(self) -> bool:  # noqa: N802 - Qt name
        # Tells FlowLayout that the label can be narrower than its text (it then shortens it).
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - Qt name
        return self.fontMetrics().height() + self._margins().height()

    def shown_text(self) -> str:
        """What is painted: the whole text, or the text shortened in the middle to fit."""
        room = self.contentsRect().width() - 2 * self.margin()
        if self.fontMetrics().horizontalAdvance(self.text()) + self._slack() <= room:
            return self.text()
        return self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, max(0, room - self._slack()))

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt name
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        rect = self.contentsRect().adjusted(self.margin(), self.margin(), -self.margin(), -self.margin())
        painter.drawText(rect, int(self.alignment() | Qt.AlignmentFlag.AlignVCenter) | int(Qt.TextFlag.TextSingleLine),
                         self.shown_text())
        painter.end()
