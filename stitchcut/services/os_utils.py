"""Operating system integration utilities for cross-platform file management.

Supports:
- Windows (SHOpenFolderAndSelectItems, os.startfile)
- Linux (DBus org.freedesktop.FileManager1, xdg-open)
- Paths are handled as pathlib.Path and converted for the system only when launched.
"""

from __future__ import annotations

import ctypes
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys

from stitchcut.core.process_utils import launch_gui, run_process

logger = logging.getLogger(__name__)


def _select_in_explorer(path: str) -> None:
    """Opens the folder of ``path`` in Explorer with the item selected; OSError when Windows refuses.

    "explorer /select,<path>" only starts a process: when Explorer cannot use the path it shows
    "This PC" or nothing at all, and the program never hears about it.
    """
    ole32, shell32 = ctypes.OleDLL("ole32"), ctypes.OleDLL("shell32")  # a failed HRESULT raises OSError
    shell32.SHParseDisplayName.argtypes = (
        ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_ulong, ctypes.c_void_p,
    )
    shell32.SHOpenFolderAndSelectItems.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_ulong)
    ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
    ole32.CoTaskMemFree.restype = None
    ole32.CoUninitialize.restype = None

    ole32.CoInitialize(None)  # the window's thread has COM already (Qt); then this only counts up
    try:
        item = ctypes.c_void_p()
        shell32.SHParseDisplayName(path, None, ctypes.byref(item), 0, None)
        try:
            shell32.SHOpenFolderAndSelectItems(item, 0, None, 0)
        finally:
            ole32.CoTaskMemFree(item)
    finally:
        ole32.CoUninitialize()


def show_in_file_manager(target: Path | str) -> None:
    """Opens the operating system file manager and highlights/selects the target item.

    If target is a directory, opens the directory.
    If target is a file, reveals the file within its parent directory.

    Raises:
        FileNotFoundError: If the target path does not exist.
        RuntimeError: If launching the system file manager fails.
    """
    path_obj = Path(target).resolve()
    if not path_obj.exists():
        logger.error("[os_utils] show_in_file_manager: Path does not exist: %s", path_obj)
        raise FileNotFoundError(f"Path does not exist: {path_obj}")

    if sys.platform == "win32":
        normpath = os.path.normpath(str(path_obj))
        try:
            if path_obj.is_file():
                logger.info("[os_utils] show_in_file_manager (Windows file selection): target=%s", normpath)
                try:
                    _select_in_explorer(normpath)
                except OSError as e:
                    # The folder without the selection is better than a message alone.
                    logger.warning("[os_utils] Explorer did not select %s (%s); opening its folder", normpath, e)
                    os.startfile(os.path.dirname(normpath))
            else:
                logger.info("[os_utils] show_in_file_manager (Windows directory): API=os.startfile, target=%s", normpath)
                os.startfile(normpath)
                logger.info("[os_utils] os.startfile executed successfully for directory: %s", normpath)
        except OSError as e:
            logger.error("[os_utils] Failed to launch Windows Explorer for %s: %s", normpath, e)
            raise RuntimeError(f"Failed to reveal in Explorer: {e}") from e

    elif sys.platform.startswith("linux"):
        # Attempt DBus ShowItems first if dbus-send is present
        dbus_send = shutil.which("dbus-send")
        if dbus_send and path_obj.is_file():
            uri = path_obj.as_uri()
            cmd = [
                dbus_send,
                "--session",
                "--dest=org.freedesktop.FileManager1",
                "--type=method_call",
                "/org/freedesktop/FileManager1",
                "org.freedesktop.FileManager1.ShowItems",
                f"array:string:{uri}",
                'string:""',
            ]
            try:
                logger.info("[os_utils] show_in_file_manager (Linux DBus): cmd=%s", cmd)
                res = run_process(cmd, capture_output=True, timeout=3)
                if res.returncode == 0:
                    logger.info("[os_utils] DBus FileManager1 call succeeded")
                    return
            except (subprocess.TimeoutExpired, OSError) as e:
                logger.debug("DBus FileManager1 call failed, falling back to xdg-open: %s", e)

        # Fallback to xdg-open with the parent directory or target
        xdg_open = shutil.which("xdg-open")
        if not xdg_open:
            raise RuntimeError("xdg-open not found on Linux system")

        target_dir = path_obj if path_obj.is_dir() else path_obj.parent
        try:
            logger.info("[os_utils] show_in_file_manager (Linux xdg-open): cmd=['%s', '%s']", xdg_open, target_dir)
            launch_gui([xdg_open, str(target_dir)])
            logger.info("[os_utils] xdg-open launched successfully for: %s", target_dir)
        except OSError as e:
            logger.error("Failed to launch xdg-open for %s: %s", target_dir, e)
            raise RuntimeError(f"Failed to open file manager: {e}") from e

    else:
        # macOS / Darwin fallback
        open_bin = shutil.which("open")
        if open_bin:
            try:
                cmd = [open_bin, "-R", str(path_obj)] if path_obj.is_file() else [open_bin, str(path_obj)]
                logger.info("[os_utils] show_in_file_manager (macOS open): cmd=%s", cmd)
                launch_gui(cmd)
                logger.info("[os_utils] macOS open launched successfully")
            except OSError as e:
                logger.error("Failed to launch open on macOS for %s: %s", path_obj, e)
                raise RuntimeError(f"Failed to reveal in Finder: {e}") from e
        else:
            raise NotImplementedError(f"Unsupported operating system: {sys.platform}")


def open_file_with_default_app(target: Path | str) -> None:
    """Launches the target file with the default associated application.

    Raises:
        FileNotFoundError: If the target file does not exist.
        RuntimeError: If launching the application fails.
    """
    path_obj = Path(target).resolve()
    if not path_obj.exists():
        logger.error("[os_utils] open_file_with_default_app: File does not exist: %s", path_obj)
        raise FileNotFoundError(f"File does not exist: {path_obj}")

    if sys.platform == "win32":
        normpath = os.path.normpath(str(path_obj))
        try:
            logger.info("[os_utils] open_file_with_default_app (Windows): API=os.startfile, target=%s", normpath)
            os.startfile(normpath)  # type: ignore[attr-defined]
            logger.info("[os_utils] os.startfile executed successfully for: %s", normpath)
        except OSError as e:
            logger.error("Failed to open file with default app on Windows: %s", e)
            raise RuntimeError(f"Failed to open '{path_obj.name}': {e}") from e

    elif sys.platform.startswith("linux"):
        xdg_open = shutil.which("xdg-open")
        if not xdg_open:
            raise RuntimeError("xdg-open not found on system PATH")
        try:
            logger.info("[os_utils] open_file_with_default_app (Linux): cmd=['%s', '%s']", xdg_open, path_obj)
            launch_gui([xdg_open, str(path_obj)])
            logger.info("[os_utils] xdg-open launched successfully for: %s", path_obj)
        except OSError as e:
            logger.error("Failed to execute xdg-open on %s: %s", path_obj, e)
            raise RuntimeError(f"Failed to open '{path_obj.name}': {e}") from e

    else:
        open_bin = shutil.which("open")
        if open_bin:
            try:
                logger.info("[os_utils] open_file_with_default_app (macOS): cmd=['%s', '%s']", open_bin, path_obj)
                launch_gui([open_bin, str(path_obj)])
                logger.info("[os_utils] macOS open launched successfully for: %s", path_obj)
            except OSError as e:
                logger.error("Failed to execute open on %s: %s", path_obj, e)
                raise RuntimeError(f"Failed to open '{path_obj.name}': {e}") from e
        else:
            raise NotImplementedError(f"Unsupported operating system: {sys.platform}")
