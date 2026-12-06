"""How a failed task is shown: one sentence in the view, the rest behind a button."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from PySide6.QtCore import QEvent
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from stitchcut.core.error_text import MAX_NAME_LENGTH, system_name_length
from stitchcut.core.filename_utils import folder_name_windows_shortens, paths_written_for, reserved_folder_name
from stitchcut.core.paths import path_length_limit

_MAX_SUMMARY_CHARS = 220

# What opening a file or folder can raise: the system's refusal (no program for this file type,
# a folder gone meanwhile) or no way of opening it on this system.
OPEN_ERRORS = (OSError, RuntimeError, NotImplementedError)


def announce(widget: QWidget, text: str, urgent: bool = False) -> None:
    """Tells a screen reader about a message that appeared while the focus stayed where it was.

    Windows passes it on as a UI Automation notification, which Narrator and NVDA read out.
    Before (Stage 9), an error under the buttons and the success banner were only shown.
    ``urgent``: an error interrupts what the reader is saying; a success waits for it.
    """
    if not text:
        return
    event = QAccessibleAnnouncementEvent(widget, text)
    event.setPoliteness(QAccessible.AnnouncementPoliteness.Assertive if urgent else QAccessible.AnnouncementPoliteness.Polite)
    QAccessible.updateAccessibility(event)


def output_folder_problem(text: str, tr) -> str | None:
    """The sentence about what is wrong with a typed output folder; None when it can be used.

    A relative path would land in the folder the program was started from, which the user
    cannot see.  ``tr``: the translate method of the view showing the sentence.
    """
    folder = text.strip()
    if not folder:
        return None
    if not Path(folder).is_absolute():
        return tr("The output folder must be a full path, for example C:/Music.")
    reserved = reserved_folder_name(folder)
    if reserved:
        return tr("Windows reserves the name '{0}', so it cannot be a folder. Choose another folder.").format(reserved)
    shortened = folder_name_windows_shortens(folder)
    if shortened:
        return tr("Windows removes the dot or the space at the end of the folder name '{0}', so the result would be saved in another folder. Remove it from the end of the name.").format(shortened)
    return None


def output_name_problem(name: str, tr) -> str | None:
    """The sentence when a result name is longer than file systems take; None when it fits.

    Checked before the work starts: otherwise everything is done and only saving the result fails.
    """
    # Counted as the system counts (UTF-16): an emoji is two, so 105 of them were let through
    # and then refused by the system.
    length = system_name_length(name)
    if length <= MAX_NAME_LENGTH:
        return None
    return tr("The name of the result is too long for the system: {0} characters, at most {1}. Shorten the name or the label.").format(
        length, MAX_NAME_LENGTH
    )


def path_length_problem(inputs: Iterable[Path], outputs: Iterable[Path], tr) -> str | None:
    """The sentence when a path is longer than Windows takes without long paths; None when all fit.

    Without long paths FFmpeg still does all the work (it handles long paths itself), and only
    the check and the saving of the result fail, with "path not found".  So it is said before.
    """
    limit = path_length_limit()
    if limit is None:
        return None
    for path in inputs:
        if len(str(path)) > limit:
            sentence = tr("The path of the file is too long for Windows without long paths: {0} characters, at most {1}. Move the file to a shorter folder or turn on long paths in Windows: {2}")
            return sentence.format(len(str(path)), limit, path)
    for output in outputs:
        longest = max(len(str(path)) for path in paths_written_for(output))
        if longest > limit:
            sentence = tr("The path of the result is too long for Windows without long paths: {0} characters, at most {1}. Choose a shorter folder or name, or turn on long paths in Windows.")
            return sentence.format(len(str(output)), limit - (longest - len(str(output))))
    return None


def warn_could_not_open(parent: QWidget, path: object, error: Exception, is_folder: bool = False) -> None:
    """The message after a failed "open": what could not be opened and the system's reason."""
    sentence = parent.tr("Could not open folder:") if is_folder else parent.tr("Could not open file:")
    QMessageBox.warning(parent, parent.tr("Warning"), f"{sentence}\n{path}\n\n{error}")


def error_summary(message: str) -> str:
    """The sentence for the user: the first line of an error message, never a whole log."""
    first_line = next((line.strip() for line in message.splitlines() if line.strip()), "")
    if len(first_line) > _MAX_SUMMARY_CHARS:
        return first_line[: _MAX_SUMMARY_CHARS - 1].rstrip() + "…"
    return first_line


def error_details(message: str, stderr_log: str | None) -> str:
    """Everything known about a failure, for the details window."""
    parts = [message.strip()]
    if stderr_log and stderr_log.strip():
        parts.append(f"FFmpeg:\n{stderr_log.strip()}")
    return "\n\n".join(parts)


class ErrorDetailsDialog(QDialog):
    """Read-only window with the technical details of a failure."""

    def __init__(self, details: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.resize(760, 460)

        layout = QVBoxLayout(self)
        self.txt_details = QPlainTextEdit()
        self.txt_details.setReadOnly(True)
        self.txt_details.setPlainText(details)
        layout.addWidget(self.txt_details)

        buttons = QHBoxLayout()
        self.btn_copy = QPushButton()
        self.btn_copy.clicked.connect(self._copy_details)
        self.btn_close = QPushButton()
        self.btn_close.clicked.connect(self.accept)
        buttons.addWidget(self.btn_copy)
        buttons.addStretch()
        buttons.addWidget(self.btn_close)
        layout.addLayout(buttons)

        self.retranslate_ui()

    def _copy_details(self) -> None:
        QApplication.clipboard().setText(self.txt_details.toPlainText())

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Error Details"))
        self.txt_details.setAccessibleName(self.tr("Error Details"))  # a screen reader read the text with no name
        self.btn_copy.setText(self.tr("Copy to Clipboard"))
        self.btn_close.setText(self.tr("Close"))


def show_error_details(details: str, parent: QWidget) -> None:
    """Shows the details window and removes it afterwards, so its parent does not keep it."""
    dialog = ErrorDetailsDialog(details, parent=parent)
    dialog.exec()
    dialog.deleteLater()
