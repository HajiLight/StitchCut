"""Unit tests for operating system utilities."""

from pathlib import Path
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


def test_show_in_file_manager_windows_invokes_explorer(tmp_path: Path):
    target = tmp_path / "test.wav"
    target.touch()

    with patch("sys.platform", "win32"), patch("stitchcut.services.os_utils.launch_gui") as mock_launch:
        show_in_file_manager(target)
        mock_launch.assert_called_once()
        args = mock_launch.call_args[0][0]
        kwargs = mock_launch.call_args[1]
        assert args[0] == "explorer"
        assert args[1] == "/select,"
        assert str(target.resolve()).replace("/", "\\") in args[2]
        # Assert NO hidden flags are passed
        assert "creationflags" not in kwargs
        assert "startupinfo" not in kwargs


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
