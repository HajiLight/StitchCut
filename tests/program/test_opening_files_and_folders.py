"""Unit tests for operating system utilities."""

from pathlib import Path
import sys
from unittest.mock import patch
import pytest

from stitchcut.services.os_utils import open_file_with_default_app, show_in_file_manager


def test_show_in_file_manager_missing_file_raises(tmp_path: Path):
    missing = tmp_path / "ghost.wav"
    with pytest.raises(FileNotFoundError):
        show_in_file_manager(missing)


def test_open_file_missing_file_raises(tmp_path: Path):
    missing = tmp_path / "ghost.wav"
    with pytest.raises(FileNotFoundError):
        open_file_with_default_app(missing)


class _Windows:
    """Stands in for ole32 and shell32: keeps the calls, can refuse to select."""

    def __init__(self, refuse: bool) -> None:
        self.refuse, self.calls = refuse, []
        self.functions = {}

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name, args))
            if name == "SHOpenFolderAndSelectItems" and self.refuse:
                raise OSError("Server execution failed")

        return self.functions.setdefault(name, call)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("refuse", [False, True], ids=["selected", "refused"])
def test_a_file_is_shown_selected_or_at_least_its_folder_opens(tmp_path: Path, refuse: bool):
    """"explorer /select" showed "This PC" on the author's computer and the program said nothing."""
    target = tmp_path / "wynik, część 1.wav"
    target.touch()
    windows = _Windows(refuse)
    with patch("stitchcut.services.os_utils.ctypes.OleDLL", lambda name: windows), patch("os.startfile") as startfile:
        show_in_file_manager(target)

    names = [name for name, _ in windows.calls]
    assert names == ["CoInitialize", "SHParseDisplayName", "SHOpenFolderAndSelectItems", "CoTaskMemFree", "CoUninitialize"]
    assert windows.calls[1][1][0] == str(target.resolve())
    assert [call.args[0] for call in startfile.call_args_list] == ([str(tmp_path.resolve())] if refuse else [])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_program_hears_when_neither_the_file_nor_the_folder_opens(tmp_path: Path):
    target = tmp_path / "a.wav"
    target.touch()
    with patch("stitchcut.services.os_utils.ctypes.OleDLL", lambda name: _Windows(True)), patch("os.startfile", side_effect=OSError("refused")):
        with pytest.raises(RuntimeError):
            show_in_file_manager(target)


def test_show_in_file_manager_windows_folder_invokes_startfile(tmp_path: Path):
    folder = tmp_path / "subfolder"
    folder.mkdir()

    with patch("sys.platform", "win32"), patch("os.startfile", create=True) as mock_startfile:
        show_in_file_manager(folder)
        mock_startfile.assert_called_once()
        called_path = mock_startfile.call_args[0][0]
        assert called_path == str(folder.resolve()).replace("/", "\\")
        assert "/" not in called_path


def test_open_file_with_default_app_windows_startfile(tmp_path: Path):
    target = tmp_path / "song.mp3"
    target.touch()

    with patch("sys.platform", "win32"), patch("os.startfile", create=True) as mock_startfile:
        open_file_with_default_app(target)
        mock_startfile.assert_called_once()
        called_path = mock_startfile.call_args[0][0]
        assert called_path == str(target.resolve()).replace("/", "\\")
        assert "/" not in called_path


def test_launch_gui_has_no_hidden_flags():
    """Verifies that launch_gui does not inject CREATE_NO_WINDOW or SW_HIDE."""
    from stitchcut.core.process_utils import launch_gui

    with patch("subprocess.Popen") as mock_popen:
        launch_gui(["explorer", "/select,", r"C:\test\sample.flac"])
        mock_popen.assert_called_once()
        kwargs = mock_popen.call_args[1]
        assert "creationflags" not in kwargs
        assert "startupinfo" not in kwargs
