"""The drop-down list of every tab and dialog."""

from __future__ import annotations

from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QComboBox


class DropDownList(QComboBox):
    """A drop-down list that changes only when it is opened or used with the keyboard.

    Qt also changes it when the mouse wheel turns above it.  Scrolling a tab then picked
    another file name template or bitrate without a word, and the session kept it.
    """

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 (Qt name)
        event.ignore()  # the tab below scrolls instead
