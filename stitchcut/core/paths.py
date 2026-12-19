"""The data folder of the program and path checks that never hold the window's thread for long."""

from __future__ import annotations

import ctypes
import functools
import os
from pathlib import Path, PureWindowsPath
import sys
import threading
import time

import platformdirs


def get_app_data_dir() -> Path:
    """The data folder: %LOCALAPPDATA%\\StitchCut\\StitchCut on Windows.

    Everything the program keeps (settings, session, queue, history, logs) is there.  The
    folder follows the WIN_PD_OVERRIDE_LOCAL_APPDATA variable of platformdirs when it is set.
    """
    return Path(platformdirs.user_data_dir(appname="StitchCut", appauthor="StitchCut")).resolve()


# On a network path a plain exists() or resolve() can wait about 21 s when the server does not
# answer.  The window's thread may only ask this briefly, and then not again for a while.
_NETWORK_ANSWER_SEC = 0.25
_DEAD_SERVER_MEMORY_SEC = 30.0
_DRIVE_REMOTE = 4
_silent_servers: dict[str, float] = {}


def _network_root(path: Path | str) -> str | None:
    """The server share of a network path (UNC or a mapped drive); None for a local path."""
    if sys.platform != "win32":
        return None
    drive = PureWindowsPath(path).drive
    if drive.startswith("\\\\"):
        return drive.casefold()
    if drive and ctypes.windll.kernel32.GetDriveTypeW(f"{drive}\\") == _DRIVE_REMOTE:
        return drive.casefold()
    return None


def is_network_path(path: Path | str) -> bool:
    return _network_root(path) is not None


def quick_exists(path: Path | str, if_unknown: bool) -> bool:
    """exists() that never holds the window's thread for long.

    ``if_unknown``: the answer when the server does not reply in time.  The caller chooses it
    because a wrong "missing" and a wrong "there" cost different things in different places.
    """
    root = _network_root(path)
    if root is None:
        return Path(path).exists()
    if time.monotonic() < _silent_servers.get(root, 0.0):
        return if_unknown
    answer: list[bool] = []

    def ask() -> None:
        try:
            answer.append(Path(path).exists())
        except OSError:
            answer.append(False)

    # A daemon thread: if the server never replies, it just ends with the program.
    worker = threading.Thread(target=ask, daemon=True)
    worker.start()
    worker.join(_NETWORK_ANSWER_SEC)
    if not answer:
        _silent_servers[root] = time.monotonic() + _DEAD_SERVER_MEMORY_SEC
        return if_unknown
    return answer[0]


def is_gone(path: Path | str) -> bool:
    """True when the disk or the server answers and the file is not there.

    An unplugged disk or a switched off server says nothing about the file: it will be back.
    """
    return not quick_exists(path, if_unknown=True) and quick_exists(Path(path).anchor or ".", if_unknown=False)


def quick_resolve(path: Path | str) -> Path:
    """resolve() for the window's thread: a network path is made absolute without asking its server."""
    if _network_root(path) is None:
        return Path(path).resolve()
    return Path(os.path.abspath(path))


def resolve_output_path(path: Path | str) -> Path:
    """The full path of a result: its folder resolved, its own name kept as it is.

    resolve() of the whole path follows a symbolic link that has the result's name, and the
    result was then written next to the link's target (beside the source, or in a folder the
    user never chose).  A folder that is a link or a junction is resolved: that is the folder
    the file really is in, and the path shown says so.
    """
    p = Path(path)
    return quick_resolve(p.parent) / p.name


def is_link(path: Path) -> bool:
    """A symbolic link, also one whose target is missing (exists() says False for it)."""
    if is_network_path(path):
        return False  # asking a server that does not answer would hold the window; links there are rare
    try:
        return path.is_symlink()
    except OSError:
        return False


# The longest full path Windows takes without long paths: MAX_PATH (260) with its closing zero.
MAX_PATH_WITHOUT_LONG_PATHS = 259


@functools.lru_cache(maxsize=None)
def long_paths_work() -> bool:
    """True when this program may use paths longer than 259 characters.

    Windows allows them only when long paths are turned on in the system (LongPathsEnabled) and
    the program declares it in its manifest (python.exe and StitchCut.exe do).  Without that the
    system answers "path not found" for such a path, even after FFmpeg (which handles long paths
    itself) has done all the work.  The setting is read when a program starts, so it is asked once.
    """
    if sys.platform != "win32":
        return True
    try:
        return bool(ctypes.windll.ntdll.RtlAreLongPathsEnabled())
    except AttributeError:  # Windows older than 10 version 1607 has no long paths at all
        return False


def path_length_limit() -> int | None:
    """The most characters a full path may have here; None when there is no such limit."""
    return None if long_paths_work() else MAX_PATH_WITHOUT_LONG_PATHS
