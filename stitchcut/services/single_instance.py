"""One running copy of the program per data folder.

Two copies would share queue_state.json: the second marks the task of the first as interrupted and
the last save wins.  A second start therefore shows the window of the first and ends.

The lock is tied to the data folder, not to the machine: a test or a portable copy with its own
folder never touches the lock of the program the user has open.  QLockFile recognises a lock left
behind by a killed process (its process is gone), so the program starts again after a hard kill.
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
from pathlib import Path
import sys

from PySide6.QtCore import QLockFile, QObject, Qt, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QWidget

logger = logging.getLogger(__name__)

LOCK_FILE_NAME = "stitchcut.lock"
_CONNECT_TIMEOUT_MS = 3000


def server_name_for(data_dir: Path) -> str:
    return "StitchCut-" + hashlib.sha256(str(data_dir).casefold().encode("utf-8")).hexdigest()[:24]


class SingleInstance(QObject):
    """Holds the lock of a data folder and hears about later starts of the program."""

    show_requested = Signal()

    def __init__(self, data_dir: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._data_dir = Path(data_dir)
        self._lock: QLockFile | None = None
        self._server: QLocalServer | None = None

    def acquire(self) -> bool:
        """True when this is the only copy; False when another one is running.

        A folder where no lock can be made must not stop the program: the protection is then
        lost, which is said in the log, but the user can work.
        """
        try:
            self._data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.warning("No single-instance lock, the data folder cannot be created: %s", e)
            return True
        lock = QLockFile(str(self._data_dir / LOCK_FILE_NAME))
        lock.setStaleLockTime(0)  # only a lock whose process is gone counts as stale, never by age
        if not lock.tryLock(0):
            if lock.error() == QLockFile.LockError.LockFailedError:
                return False
            logger.warning("No single-instance lock in %s: %s", self._data_dir, lock.error())
            return True
        self._lock = lock
        self._listen()
        return True

    def _listen(self) -> None:
        name = server_name_for(self._data_dir)
        QLocalServer.removeServer(name)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        if not self._server.listen(name):
            logger.warning("A later start of the program cannot reach this one: %s", self._server.errorString())

    def _on_new_connection(self) -> None:
        while self._server is not None and self._server.hasPendingConnections():
            connection = self._server.nextPendingConnection()
            connection.disconnected.connect(connection.deleteLater)
            connection.disconnectFromServer()
            logger.info("Another start of the program asked to show this window")
            self.show_requested.emit()

    def ask_running_copy_to_show(self) -> bool:
        """Called by the second copy.  True when the first one was reached."""
        _allow_owner_of_lock_to_come_forward(self._data_dir)
        socket = QLocalSocket()
        socket.connectToServer(server_name_for(self._data_dir))
        reached = socket.waitForConnected(_CONNECT_TIMEOUT_MS)
        if reached:
            socket.disconnectFromServer()
            if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
                socket.waitForDisconnected(_CONNECT_TIMEOUT_MS)
        return reached

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None


def _allow_owner_of_lock_to_come_forward(data_dir: Path) -> None:
    """Windows lets a program take the foreground only with the permission of the one that has it."""
    if sys.platform != "win32":
        return
    pid, _host, _app = QLockFile(str(data_dir / LOCK_FILE_NAME)).getLockInfo()
    if pid > 0 and not ctypes.windll.user32.AllowSetForegroundWindow(pid):
        logger.debug("Windows did not allow process %d to come forward", pid)


def bring_to_front(window: QWidget) -> None:
    """Shows a window that may be minimized or behind others, as the user left it otherwise."""
    window.show()
    window.setWindowState((window.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
    window.raise_()
    window.activateWindow()
