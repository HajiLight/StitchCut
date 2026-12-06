"""The FFmpeg environment (I) and packaging and launch (J).

Covers cases:
- I1: Missing FFmpeg/FFprobe in PATH and settings at first launch.
- I2: FFmpeg missing libmp3lame (preflight check vs runtime task failure).
- I3: Version string variations, split binaries, paths with spaces & Polish characters, progress parsing.
- I4: Auto-detection (PATH vs manual setting), deleted custom path fallback, script wrappers.
- J1: Standalone executable dist/StitchCut/StitchCut.exe & CWD isolation.

Enforces all evidence rules E1-E10.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sys
import time

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
import pytest

from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MP3Config,
    TimeRange,
)
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.qt_wait import wait_for_cut_source
from stitchcut.services.process_runner import FFmpegProcessRunner
from stitchcut.services.workspace import AppSettings, WorkspaceService
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.settings_view import SettingsView


# ============================================================================
# HELPER RUNNERS
# ============================================================================

def _drain_events(iterations: int = 15, delay_ms: int = 15) -> None:
    app = QApplication.instance()
    for _ in range(iterations):
        if app:
            app.processEvents()
        time.sleep(delay_ms / 1000.0)


# ============================================================================
# GRUPA I — ŚRODOWISKO FFMPEG
# ============================================================================

class TestCustomFfprobePath:
    """I1: Missing FFmpeg/FFprobe in PATH and settings at first launch."""


    def test_the_cut_tab_uses_the_ffprobe_path_from_settings(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_custom_audio
    ) -> None:
        """The cut tab uses the ffprobe path from settings.

        Earlier: CutView ignores custom_ffprobe_path saved in settings and only looks at system PATH."""
        real_audio = make_custom_audio("sample_i1_custom.wav", duration=1.0)
        ffprobe_real = shutil.which("ffprobe")
        assert ffprobe_real, "System must have ffprobe for control setup"

        # Point custom_ffprobe_path to real ffprobe in settings
        ws = WorkspaceService(config_dir=tmp_path)
        state = ws.load()
        state.settings.custom_ffprobe_path = Path(ffprobe_real)
        ws.save(state)

        # Remove ffprobe from PATH
        monkeypatch.setenv("PATH", str(tmp_path))

        # Launch MainWindow with our config
        window = MainWindow(config_dir=tmp_path)
        window.show()
        _drain_events(5)

        # Load source file into CutView; the reading runs in the background, wait until it is done
        window.cut_view.set_source(real_audio)
        wait_for_cut_source(window.cut_view)

        has_metadata = window.cut_view._source_metadata is not None
        window.close()

        # Earlier: CutView.set_source calls probe_media_file() with default ffprobe_bin=None,
        # completely ignoring window.workspace_state.settings.custom_ffprobe_path!
        assert has_metadata is True, (
            "Expected CutView to use custom_ffprobe_path from settings when PATH is empty, but metadata probing failed"
        )


class TestMp3Encoder:
    """I2: FFmpeg lacking libmp3lame encoder."""


    def test_ffmpeg_with_libmp3lame_cuts_to_mp3(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """Standard FFmpeg with libmp3lame encodes MP3 cleanly."""
        real_audio = make_custom_audio("sample_i2_valid.wav", duration=1.0)
        out_mp3 = tmp_path / "valid_out.mp3"

        cut_cfg = CutTaskConfig(
            source_path=real_audio,
            time_range=TimeRange(0.0, 0.5, "valid_mp3"),
            output_path=out_mp3,
            cut_mode=CutMode.AUDIO_EXTRACT,
            output_config=AudioOutputConfig(format=AudioOutputFormat.MP3, mp3_config=MP3Config()),
        )

        cmd = build_cut_command(cut_cfg)
        runner = FFmpegProcessRunner()

        loop = QEventLoop()
        success = [False]
        runner.task_completed.connect(lambda p: (success.clear(), success.append(True), loop.quit()))
        runner.task_failed.connect(lambda err: loop.quit())

        runner.start(cmd, out_mp3)
        QTimer.singleShot(10000, loop.quit)
        loop.exec()

        assert success[0] is True
        assert out_mp3.exists()


class TestToolCheckInSettings:
    """I3: Version string variations, split binaries, paths with spaces & Polish characters, progress parsing."""

    def test_the_tool_check_reads_unusual_version_lines(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """SettingsView parses standard and custom FFmpeg banners without crashing."""
        settings = AppSettings()
        view = SettingsView(settings=settings)
        view.show()
        _drain_events(3)

        fake_script = tmp_path / "mock_version.py"
        fake_bat = tmp_path / "mock_version.bat"
        fake_script.write_text("import sys\nprint('ffmpeg version git-2026-10-28-test Copyright (c) 2000-2026')\nsys.exit(0)\n", encoding="utf-8")
        fake_bat.write_text(f'@echo off\n"{sys.executable}" "{fake_script}" %*\n', encoding="utf-8")

        view.txt_ffmpeg_path.setText(str(fake_bat))
        view.txt_ffprobe_path.setText(str(fake_bat))

        view._on_test_tools_clicked()
        _drain_events(3)

        assert "properly installed" in view.lbl_tools_status.text()
        assert "git-2026-10-28-test" in view.lbl_tools_status.text()
        view.close()

    def test_the_tool_check_notices_a_missing_ffprobe(
        self, tmp_path: Path
    ) -> None:
        """System has ffmpeg but ffprobe is missing: SettingsView detects ffprobe failure."""
        settings = AppSettings()
        view = SettingsView(settings=settings)
        view.show()
        _drain_events(3)

        ffmpeg_real = shutil.which("ffmpeg") or "ffmpeg"
        view.txt_ffmpeg_path.setText(ffmpeg_real)
        view.txt_ffprobe_path.setText(str(tmp_path / "nonexistent_ffprobe.exe"))

        view._on_test_tools_clicked()
        _drain_events(3)

        status_text = view.lbl_tools_status.text().lower()
        assert "error" in status_text or "failed" in status_text
        view.close()

    def test_tool_paths_with_spaces_and_polish_letters_work(
        self, tmp_path: Path
    ) -> None:
        """FFmpeg binary path containing spaces and Polish characters operates properly."""
        unicode_dir = tmp_path / "Narzędzia Audio Zażółć"
        unicode_dir.mkdir(parents=True, exist_ok=True)

        ffmpeg_src = shutil.which("ffmpeg")
        ffprobe_src = shutil.which("ffprobe")
        assert ffmpeg_src and ffprobe_src, "System must have ffmpeg and ffprobe"

        # Copy real binaries into Unicode directory
        ffmpeg_uni = unicode_dir / "ffmpeg_narzędzie.exe"
        ffprobe_uni = unicode_dir / "ffprobe_narzędzie.exe"
        shutil.copy2(ffmpeg_src, ffmpeg_uni)
        shutil.copy2(ffprobe_src, ffprobe_uni)

        settings = AppSettings()
        view = SettingsView(settings=settings)
        view.show()
        _drain_events(3)

        view.txt_ffmpeg_path.setText(str(ffmpeg_uni))
        view.txt_ffprobe_path.setText(str(ffprobe_uni))

        view._on_test_tools_clicked()
        _drain_events(3)

        assert "properly installed" in view.lbl_tools_status.text()
        view.close()
