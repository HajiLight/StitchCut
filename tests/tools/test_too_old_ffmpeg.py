"""FFmpeg older than the program needs: the user is told the version and what to do.

StitchCut needs FFmpeg 7.0 or newer (``-/filter_complex <file>`` came in 7.0).  The FFmpeg at the
path of the Settings tab is a small wrapper: asked for ``-version`` it prints the banner of an
older release, anything else goes to the real FFmpeg, and every call is written to a log.  So a
task that is let through really runs, and a task that is stopped is seen not to reach FFmpeg.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.ffmpeg_version import MINIMUM_FFMPEG_VERSION, parse_ffmpeg_version
from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import pump_until, wait_for_cut_source

REAL_FFMPEG = shutil.which("ffmpeg")
REAL_FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(not (REAL_FFMPEG and REAL_FFPROBE), reason="needs ffmpeg and ffprobe")

OLD_BANNER = "ffmpeg version 6.1.1 Copyright (c) 2000-2023 the FFmpeg developers"
OLDEST_BANNER = "ffmpeg version 7.0 Copyright (c) 2000-2024 the FFmpeg developers"
GIT_BANNER = "ffmpeg version N-118000-g1234abcd Copyright (c) 2000-2026 the FFmpeg developers"

TOO_OLD = {
    "en": (
        "This FFmpeg is version 6.1.1, and StitchCut needs FFmpeg 7.0 or newer, so nothing was started. "
        "Install a newer FFmpeg ('winget install Gyan.FFmpeg --source winget') or set its path in Settings."
    ),
    "pl": (
        "Ten FFmpeg ma wersję 6.1.1, a StitchCut potrzebuje FFmpeg 7.0 lub nowszego, więc nic nie zostało uruchomione. "
        "Zainstaluj nowszy FFmpeg ('winget install Gyan.FFmpeg --source winget') albo wskaż jego plik w Ustawieniach."
    ),
}
SETTINGS_TOO_OLD = {
    "en": (
        "Test failed: this FFmpeg is version 6.1.1, and StitchCut needs FFmpeg 7.0 or newer. "
        "Install a newer FFmpeg as described below or set the path to a newer copy above."
    ),
    "pl": (
        "Test nie powiódł się: ten FFmpeg ma wersję 6.1.1, a StitchCut potrzebuje FFmpeg 7.0 lub nowszego. "
        "Zainstaluj nowszy FFmpeg zgodnie z opisem poniżej albo wskaż powyżej ścieżkę do nowszej kopii."
    ),
}


def _ffmpeg_saying(tmp_path: Path, banner: str) -> tuple[Path, Path]:
    """A .bat named like FFmpeg: ``-version`` prints ``banner``, the rest runs the real FFmpeg."""
    folder = tmp_path / f"ffmpeg_{abs(hash(banner))}"
    folder.mkdir()
    log = folder / "calls.txt"
    bat = folder / "ffmpeg.bat"
    bat.write_text(
        "@echo off\r\n"
        f'echo %* >> "{log}"\r\n'
        'if "%~1"=="-version" goto version\r\n'
        f'"{REAL_FFMPEG}" %*\r\n'
        "exit /b %ERRORLEVEL%\r\n"
        ":version\r\n"
        f"echo {banner}\r\n"
        "exit /b 0\r\n",
        encoding="utf-8",
    )
    return bat, log


def _wav(path: Path, seconds: float = 2.0) -> Path:
    subprocess.run(
        [REAL_FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-ac", "2", str(path)],
        check=True, timeout=60,
    )
    return path


def _window(tmp_path: Path, language: str, ffmpeg: Path) -> MainWindow:
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    window.settings_view.txt_ffmpeg_path.setText(str(ffmpeg))
    window.settings_view.txt_ffprobe_path.setText(REAL_FFPROBE)
    window.show()
    QCoreApplication.processEvents()
    return window


def _cut_now(tmp_path: Path, window: MainWindow):
    """The Cut tab, as the user does it: a WAV, one range, "Cut Now"."""
    view = window.cut_view
    window.tabs.setCurrentWidget(view)
    view.set_source(_wav(tmp_path / "nagranie.wav"))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:01")
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()
    view.btn_cut_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running, 60)
    return view, window.queue_manager.get_tasks()[-1]


def _task_calls(log: Path) -> list[str]:
    """The calls of the wrapper other than ``-version`` (the file analysis and the task itself)."""
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.exists() else []
    return [line for line in lines if line.strip() != "-version"]


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_cut_with_a_too_old_ffmpeg_stops_with_one_sentence(tmp_path, language):
    ffmpeg, log = _ffmpeg_saying(tmp_path, OLD_BANNER)
    window = _window(tmp_path, language, ffmpeg)
    view, task = _cut_now(tmp_path, window)
    calls_before_task = [c for c in _task_calls(log) if "-progress" in c]

    assert task.status is TaskStatus.FAILED
    assert task.error_message == TOO_OLD[language]
    assert TOO_OLD[language] in view.lbl_status.text(), view.lbl_status.text()
    assert not calls_before_task, f"the too old FFmpeg was still asked to cut: {calls_before_task}"
    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_settings_check_names_a_too_old_version(tmp_path, language):
    ffmpeg, _ = _ffmpeg_saying(tmp_path, OLD_BANNER)
    window = _window(tmp_path, language, ffmpeg)
    window.tabs.setCurrentWidget(window.settings_view)
    window.settings_view.btn_test_tools.click()

    status = window.settings_view.lbl_tools_status
    assert status.text() == SETTINGS_TOO_OLD[language]
    assert status.property("tone") == "error"


def test_ffmpeg_7_0_is_enough(tmp_path):
    ffmpeg, log = _ffmpeg_saying(tmp_path, OLDEST_BANNER)
    window = _window(tmp_path, "en", ffmpeg)
    _, task = _cut_now(tmp_path, window)

    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert any("-progress" in call for call in _task_calls(log))

    window.settings_view.btn_test_tools.click()
    status = window.settings_view.lbl_tools_status
    assert status.property("tone") == "success", status.text()
    assert "properly installed" in status.text() and "7.0" in status.text()


def test_a_version_that_cannot_be_read_is_let_through_with_a_warning(tmp_path, caplog):
    ffmpeg, log = _ffmpeg_saying(tmp_path, GIT_BANNER)
    window = _window(tmp_path, "en", ffmpeg)
    with caplog.at_level(logging.WARNING, logger="stitchcut.core.ffmpeg_version"):
        _, task = _cut_now(tmp_path, window)

    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert any("-progress" in call for call in _task_calls(log))
    assert any("could not be read" in r.getMessage() and "7.0" in r.getMessage() for r in caplog.records)

    window.settings_view.btn_test_tools.click()
    status = window.settings_view.lbl_tools_status
    assert status.property("tone") == "warning", status.text()
    assert "N-118000-g1234abcd" in status.text()
    assert "The FFmpeg version could not be read. StitchCut needs FFmpeg 7.0 or newer" in status.text()


@pytest.mark.parametrize(("banner", "version"), [
    ("ffmpeg version 9.0.2-full_build-www.gyan.dev Copyright (c) 2000-2026 the FFmpeg developers", (9, 0, 2)),
    ("ffmpeg version n7.1.1-12-gabcdef-20250101 Copyright (c) 2000-2025 the FFmpeg developers", (7, 1, 1)),
    ("ffmpeg version 4.4.2-0ubuntu0.22.04.1 Copyright (c) 2000-2021 the FFmpeg developers", (4, 4, 2)),
    ("ffmpeg version 7.0 Copyright (c) 2000-2024 the FFmpeg developers", (7, 0)),
    (GIT_BANNER, None),
    ("ffmpeg version 2024-05-20-git-1234abcd-full_build-www.gyan.dev Copyright", None),
    ("not ffmpeg", None),
    ("", None),
])
def test_version_lines(banner, version):
    assert parse_ffmpeg_version(banner + "\nbuilt with gcc\n") == version


def test_the_installed_ffmpeg_is_new_enough():
    """The FFmpeg the tests run with is read and passes; otherwise every task above would mean little."""
    out = subprocess.run([REAL_FFMPEG, "-version"], capture_output=True, text=True, timeout=30).stdout
    version = parse_ffmpeg_version(out)
    assert version is not None and version[:2] >= MINIMUM_FFMPEG_VERSION, out.splitlines()[:1]
