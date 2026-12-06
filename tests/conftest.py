"""Pytest configuration and synthetic media generation fixtures."""

import gc
import os
from pathlib import Path
import subprocess
import platformdirs
import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication

from tests.registry_snapshot import QT_SHARED_KEY, STITCHCUT_KEY, registry_tree

# Media files with markers, fake FFmpeg and independent checks (formerly tests/audit/conftest.py).
pytest_plugins = ["tests.media_fixtures"]


def _get_reg_stitchcut() -> str | None:
    res = subprocess.run(
        ["reg", "query", r"HKCU\Software\StitchCut"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode == 0:
        return res.stdout.strip()
    return None


@pytest.fixture(scope="session", autouse=True)
def isolate_session_environment(tmp_path_factory) -> None:
    """A temporary data folder for the whole run, and the registry left as it was."""
    reg_before = _get_reg_stitchcut()
    session_tmp = tmp_path_factory.mktemp("stitchcut_session")

    # a) The program's data folder (get_app_data_dir asks platformdirs each time)
    orig_user_data_dir = platformdirs.user_data_dir
    platformdirs.user_data_dir = lambda *args, **kwargs: str(session_tmp)

    # b) The conversion plan window answers "Continue" at once: without a screen a modal window
    #    would wait forever.  Tests of the window itself replace exec() again.
    from PySide6.QtWidgets import QDialog
    from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
    orig_plan_exec = ConversionPlanDialog.exec
    ConversionPlanDialog.exec = lambda self: QDialog.DialogCode.Accepted

    yield

    # Cleanup
    ConversionPlanDialog.exec = orig_plan_exec
    platformdirs.user_data_dir = orig_user_data_dir

    # c) Assert registry was not created or modified
    reg_after = _get_reg_stitchcut()
    assert reg_after == reg_before, (
        f"Registry HKCU\\Software\\StitchCut was created or modified during tests!\n"
        f"Before: {reg_before}\nAfter: {reg_after}"
    )


@pytest.fixture(scope="session", autouse=True)
def _ensure_qapplication(isolate_session_environment) -> QApplication:
    """Session-scoped QApplication initialized in offscreen mode for all Qt tests."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance()
    if app is None:
        app = QApplication(["stitchcut", "-platform", "offscreen"])
    return app


@pytest.fixture(scope="session", autouse=True)
def _collect_garbage_on_main_thread_only(_ensure_qapplication):
    """Keeps Python's garbage collector off the Qt worker threads during tests.

    The automatic collector runs on whichever thread happens to allocate, also on a Qt
    pool thread running a probe or a validation.  Tests leave abandoned windows and
    queues behind, and collecting Qt objects there crashed the test process at random
    (heap corruption or abort).  Here it runs only from a timer on the main thread, with
    Python's own thresholds.
    """
    thresholds = gc.get_threshold()

    def collect_if_due() -> None:
        gen0, gen1, gen2 = gc.get_count()
        if gen0 > thresholds[0]:
            gc.collect(0)
            if gen1 > thresholds[1]:
                gc.collect(1)
                if gen2 > thresholds[2]:
                    gc.collect(2)

    gc.disable()
    timer = QTimer()
    timer.timeout.connect(collect_if_due)
    timer.start(20)

    yield

    timer.stop()
    gc.enable()


@pytest.fixture(autouse=True)
def registry_is_left_as_it_was():
    """No test may change the real registry: StitchCut's key, and Qt's key shared by all Qt programs.

    Compared with everything under both keys, before and after each test.  Qt's file window writes
    the last folder to the shared key when it closes, so a test must not open a real one.
    """
    keys = (STITCHCUT_KEY, QT_SHARED_KEY)
    before = {key: registry_tree(key) for key in keys}
    yield
    after = {key: registry_tree(key) for key in keys}
    changed = {key: (before[key], after[key]) for key in keys if after[key] != before[key]}
    assert not changed, (
        f"The test changed the registry (before, after): {changed}; if no test opened a file window, "
        f"another Qt program may have changed the shared key during the run"
    )


@pytest.fixture(autouse=True)
def isolate_qt_application_language():
    """Keeps the process-global Qt translator state from leaking between tests.

    ``set_application_language()`` installs a translator on the shared QApplication, so
    a test that switches the UI to English leaves every later test running in English.
    Tests that assert the default (Polish) validator messages then fail purely because
    of execution order -- not because of a product defect.  This fixture snapshots the
    exact translator state before the test and restores it afterwards; it changes no
    assertion and no expected string.
    """
    from stitchcut.i18n import catalog

    previous_translator = catalog._active_translator
    previous_language = previous_translator.language if previous_translator is not None else None

    yield

    current_translator = catalog._active_translator
    if current_translator is previous_translator:
        return

    app = QCoreApplication.instance()
    if app is not None and current_translator is not None:
        app.removeTranslator(current_translator)
    catalog._active_translator = None
    if previous_language:
        catalog.set_application_language(previous_language)


@pytest.fixture(autouse=True)
def isolate_program_wide_settings():
    """Gives every test the program-wide settings it started with: the ffprobe path and the theme.

    A MainWindow passes its settings to the whole process (one window per process in the
    program).  A test whose window had a missing ffprobe path left it for the next test, whose
    own CutView then reported that FFmpeg was missing.
    """
    from stitchcut.core import audio_metadata
    from stitchcut.ui import theme

    ffprobe_path = audio_metadata._configured_ffprobe_path
    active_theme = theme._active_theme

    yield

    audio_metadata.set_configured_ffprobe_path(ffprobe_path)
    theme._active_theme = active_theme



@pytest.fixture(autouse=True)
def protect_windows_gui_processes_and_clean_handles(request, monkeypatch):
    """Protects Windows desktop heap / USER handles and prevents real explorer.exe launches during tests."""
    from unittest.mock import MagicMock
    import stitchcut.core.process_utils
    import stitchcut.services.os_utils

    # 1. Block real os.startfile and launch_gui globally (safe no-op), unless tested in test_opening_files_and_folders.py
    if "test_opening_files_and_folders.py" not in str(request.node.fspath):
        if hasattr(os, "startfile"):
            monkeypatch.setattr(os, "startfile", lambda *args, **kwargs: None)
        monkeypatch.setattr(stitchcut.core.process_utils, "launch_gui", lambda *args, **kwargs: MagicMock())
        # os_utils imported the name, so it keeps the real function unless patched there too.
        monkeypatch.setattr(stitchcut.services.os_utils, "launch_gui", lambda *args, **kwargs: MagicMock())

    app = QApplication.instance()
    windows_before = _top_level_widgets(app)

    yield

    # 2. Close the windows of the test and delete them, so they do not pile up (before: 269
    #    main windows and 93 617 widgets alive at the end of a full run).
    if app is not None:
        app.closeAllWindows()
        app.processEvents()
        for pointer, widget in _top_level_widgets(app).items():
            if pointer not in windows_before:
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


def _top_level_widgets(app) -> dict:
    """Top-level widgets by their C++ address (Python wrappers of the same widget differ)."""
    if app is None:
        return {}
    return {shiboken6.getCppPointer(widget)[0]: widget for widget in app.topLevelWidgets()}


def run_ffmpeg_generate(cmd: list[str]) -> None:
    """Helper to run ffmpeg command for generating test fixtures."""
    res = subprocess.run(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed to generate synthetic media fixture: {res.stderr}")


@pytest.fixture
def make_synthetic_audio(tmp_path: Path):
    """Factory fixture generating valid media files with sine wave audio."""
    def _create(
        filename: str,
        duration_sec: float = 5.0,
        sample_rate: int = 44100,
        channels: int = 2,
        frequency: int = 440,
    ) -> Path:
        out_file = tmp_path / filename
        suffix = out_file.suffix.lower()

        # Build ffmpeg command
        cmd = [
            "ffmpeg",
            "-y",
            "-f", "lavfi",
            "-i", f"sine=frequency={frequency}:sample_rate={sample_rate}:duration={duration_sec}",
            "-ac", str(channels),
        ]

        if suffix == ".wav":
            cmd.extend(["-c:a", "pcm_s16le", str(out_file)])
        elif suffix == ".flac":
            cmd.extend(["-c:a", "flac", str(out_file)])
        elif suffix == ".mp3":
            cmd.extend(["-c:a", "libmp3lame", "-b:a", "192k", str(out_file)])
        elif suffix == ".m4a":
            cmd.extend(["-c:a", "aac", "-b:a", "192k", str(out_file)])
        elif suffix == ".mp4":
            # Add synthetic test video pattern
            cmd = [
                "ffmpeg",
                "-y",
                "-f", "lavfi",
                "-i", f"testsrc=size=320x240:rate=25:duration={duration_sec}",
                "-f", "lavfi",
                "-i", f"sine=frequency={frequency}:sample_rate={sample_rate}:duration={duration_sec}",
                "-c:v", "libx264",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-shortest",
                str(out_file),
            ]
        else:
            cmd.extend([str(out_file)])

        run_ffmpeg_generate(cmd)
        return out_file

    return _create
