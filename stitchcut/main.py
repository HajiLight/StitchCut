"""Application entry points for GUI and CLI."""

from __future__ import annotations

import ctypes
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import sys

# On Windows noconsole mode, sys.stdout and sys.stderr are None.
# Writing to None would fail, so they go to os.devnull (the log file has the details).
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from stitchcut.core.paths import get_app_data_dir
from stitchcut.i18n.catalog import set_application_language
from stitchcut.resources import ICON_FILE
from stitchcut.services.workspace import read_saved_language
from stitchcut.services.single_instance import SingleInstance, bring_to_front
from stitchcut.ui.main_window import MainWindow

logger = logging.getLogger("stitchcut")

TASKBAR_ID = "HajiLight.StitchCut"

_active_log_file: Path | None = None
_in_excepthook: bool = False
_dialog_shown: bool = False


def setup_logging(log_dir: Path | None = None) -> Path:
    """Configures rotating file logging in user data directory and console logging."""
    global _active_log_file
    if log_dir is None:
        log_dir = get_app_data_dir() / "logs"
    log_dir = Path(log_dir).resolve()
    log_dir.mkdir(parents=True, exist_ok=True)
    _active_log_file = log_dir / "stitchcut.log"

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    # Rotating file handler (2MB max, 3 backups)
    already_attached = any(
        isinstance(h, RotatingFileHandler) and getattr(h, "baseFilename", None) == str(_active_log_file)
        for h in root_logger.handlers
    )
    if not already_attached:
        file_handler = RotatingFileHandler(
            _active_log_file,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)

    # Console stream handler if stderr exists
    if sys.stderr is not None and not any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler)
        for h in root_logger.handlers
    ):
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(logging.INFO)
        stream_handler.setFormatter(formatter)
        root_logger.addHandler(stream_handler)

    return _active_log_file


def handle_exception(exc_type, exc_value, exc_traceback) -> None:
    """Unhandled exception handler for GUI crash recovery and logging."""
    global _in_excepthook, _dialog_shown
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return

    # Guard against recursive exception handling
    if _in_excepthook:
        return
    _in_excepthook = True

    try:
        import datetime
        import traceback

        # Write traceback to crash.log in user data directory
        data_dir = get_app_data_dir()
        if _active_log_file is not None:
            data_dir = _active_log_file.parent.parent if _active_log_file.parent.name == "logs" else _active_log_file.parent
        data_dir.mkdir(parents=True, exist_ok=True)
        crash_log = data_dir / "crash.log"
        tb_str = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        with open(crash_log, "a", encoding="utf-8") as f:
            f.write(f"\n[{datetime.datetime.now().isoformat()}] Unhandled Exception:\n{tb_str}\n")

        logger.critical(
            "Unhandled exception captured by GUI excepthook",
            exc_info=(exc_type, exc_value, exc_traceback),
        )

        # One window only: errors that follow the first one go to the log alone.
        if not _dialog_shown:
            _dialog_shown = True
            if QApplication.instance() is not None:
                from PySide6.QtWidgets import QMessageBox

                title, msg = crash_dialog_texts(exc_type, exc_value, str(crash_log))
                QMessageBox.critical(None, title, msg)
    except Exception:  # noqa: BLE001 - the hook must not raise; Python's own hook reports the error
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
    finally:
        _in_excepthook = False


excepthook = handle_exception


def crash_dialog_texts(exc_type, exc_value, log_path: str) -> tuple[str, str]:
    """Title and text of the window shown after an unexpected error."""
    from stitchcut.i18n.catalog import get_application_language

    technical = f"{exc_type.__name__}: {exc_value}"
    if get_application_language() == "pl":
        return (
            "Błąd programu",
            f"Wystąpił nieoczekiwany błąd:\n\n{technical}\n\nSzczegółowy raport zapisano w pliku:\n{log_path}",
        )
    return (
        "Application Error",
        f"An unexpected error occurred:\n\n{technical}\n\nA detailed diagnostic report has been saved to:\n{log_path}",
    )


def _say_the_other_copy_does_not_answer() -> None:
    """StitchCut holds its lock but does not reply: it may be frozen, and it must not be doubled."""
    from PySide6.QtWidgets import QMessageBox

    from stitchcut.i18n.catalog import get_application_language

    if get_application_language() == "pl":
        text = "StitchCut już działa, ale nie odpowiada. Zamknij go w Menedżerze zadań albo poczekaj i spróbuj ponownie."
    else:
        text = "StitchCut is already running but does not respond. Close it in Task Manager, or wait and try again."
    QMessageBox.warning(None, "StitchCut", text)


def _use_the_window_icon_on_the_taskbar() -> None:
    """Gives the program its own identity on the taskbar; must run before the first window.

    Without it Windows groups the window under the path of the .exe and shows the picture it
    remembers for that path.  After the .exe was replaced by a new version that could be the
    empty default picture, although the window and the file had the right icon.
    """
    if sys.platform != "win32":
        return
    set_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
    set_id.argtypes = (ctypes.c_wchar_p,)
    set_id.restype = ctypes.c_long  # HRESULT; a failure only leaves the old picture
    set_id(TASKBAR_ID)


def main(argv: list[str] | None = None) -> int:
    """Desktop GUI launcher entry point."""
    sys.excepthook = handle_exception

    args = sys.argv if argv is None else argv
    _use_the_window_icon_on_the_taskbar()
    app = QApplication.instance()
    if app is None:
        app = QApplication(args)

    app.setApplicationName("StitchCut")
    app.setWindowIcon(QIcon(str(ICON_FILE)))  # every window and the taskbar
    app.setApplicationDisplayName("")
    app.setOrganizationName("StitchCut")
    # The messages shown before the window exists (another copy does not answer, an error at
    # start) are in the language of the settings, not in the catalog's own default.
    set_application_language(read_saved_language(get_app_data_dir()))

    # Before anything reads or writes the files of the data folder, the log included.
    instance = SingleInstance(get_app_data_dir())
    if not instance.acquire():
        if not instance.ask_running_copy_to_show():
            _say_the_other_copy_does_not_answer()
        return 0
    setup_logging()
    logger.info("Single-instance lock taken")

    # Ensure application font has a valid point size (> 0) to avoid Qt setPointSize warnings
    app_font = app.font()
    if app_font.pointSize() <= 0:
        app_font.setPointSize(10)
        app.setFont(app_font)

    window = MainWindow()
    instance.show_requested.connect(lambda: bring_to_front(window))
    window.show()

    if "--smoke-test" in args:
        logger.info("Smoke test: QApplication and MainWindow initialized successfully")
        QTimer.singleShot(250, app.quit)

    # Graceful SIGINT (Ctrl+C) handling without raw traceback
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    timer = QTimer()
    timer.timeout.connect(lambda: None)
    timer.start(500)

    try:
        return app.exec()
    except KeyboardInterrupt:
        logger.info("Application cleanly interrupted by user")
        return 0
    finally:
        instance.release()


if __name__ == "__main__":
    sys.exit(main())
