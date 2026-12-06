"""Windows that are open while the language changes show the new language at once.

Before the test windows were deleted after each test, these lines were run only by windows left
over from earlier tests; here a window is opened on purpose.
"""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.error_display import ErrorDetailsDialog
from stitchcut.ui.welcome_dialog import WelcomeDialog


def test_the_open_error_details_window_follows_the_language_and_copies_the_details():
    set_application_language("en")
    dialog = ErrorDetailsDialog("FFmpeg process failed with exit code 1.\nDetails: Unknown encoder 'libmp3lame'")
    dialog.show()
    assert dialog.btn_copy.text() == "Copy to Clipboard"

    set_application_language("pl")
    QApplication.processEvents()
    assert dialog.windowTitle() == "Szczegóły błędu"
    assert dialog.btn_copy.text() == "Kopiuj do schowka"
    assert dialog.btn_close.text() == "Zamknij"

    dialog.btn_copy.click()
    assert QApplication.clipboard().text() == dialog.txt_details.toPlainText()


def test_the_open_welcome_window_follows_the_language():
    set_application_language("en")
    dialog = WelcomeDialog()
    dialog.show()
    assert dialog.lbl_title.text() == "Welcome to StitchCut"

    set_application_language("pl")
    QApplication.processEvents()
    assert dialog.lbl_title.text() == "Witaj w StitchCut"
    assert dialog.btn_continue.text() == "Kontynuuj"
