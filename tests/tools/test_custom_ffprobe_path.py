"""A custom ffprobe path from Settings is used everywhere, without a restart.

ffprobe is removed from PATH, so every probe that ignores the setting fails.
Real ffprobe, real SettingsView / MergeView / QueueManager, real Qt.
"""

from __future__ import annotations

import logging
import shutil
import subprocess

import pytest
from PySide6.QtWidgets import QApplication

from stitchcut.core import audio_metadata
from stitchcut.core.models import CutMode, CutTaskConfig, MergeTaskConfig, TimeRange
from stitchcut.services.audio_validator import validate_merged_file, validate_output_file
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import AppSettings
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.settings_view import SettingsView
from tests.qt_wait import wait_for_merge_files


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(["stitchcut_test", "-platform", "offscreen"])


@pytest.fixture
def ffprobe_only_in_settings(tmp_path, monkeypatch, qapp):
    """Creates two MP3s, hides ffprobe from PATH and sets it in a real SettingsView."""
    real_ffprobe = shutil.which("ffprobe")
    real_ffmpeg = shutil.which("ffmpeg")
    assert real_ffprobe and real_ffmpeg, "test needs FFmpeg/ffprobe installed"

    files = []
    for i in range(2):
        p = tmp_path / f"in_{i}.mp3"
        subprocess.run([real_ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=duration=1:frequency={440 + 100 * i}",
                        "-c:a", "libmp3lame", str(p)], check=True)
        files.append(p)
    out = tmp_path / "out.mp3"
    subprocess.run([real_ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2",
                    "-c:a", "libmp3lame", str(out)], check=True)

    empty = tmp_path / "empty_path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert shutil.which("ffprobe") is None
    audio_metadata.clear_probe_cache()

    view = SettingsView(AppSettings())
    view.txt_ffprobe_path.setText(real_ffprobe)  # the user's edit, no restart, no save
    yield {"files": files, "out": out, "ffmpeg": real_ffmpeg, "view": view, "tmp": tmp_path}

    view.txt_ffprobe_path.setText("")
    view.deleteLater()
    audio_metadata.clear_probe_cache()


def test_audio_validator_uses_custom_ffprobe(ffprobe_only_in_settings):
    env = ffprobe_only_in_settings
    res = validate_output_file(env["out"], expected_duration=None, language="en")
    assert res.is_valid, res.error_message
    merged = validate_merged_file(env["out"], env["files"], language="en")
    assert merged.error_message is None or "ffprobe" not in merged.error_message, merged.error_message


def test_ffmpeg_builder_uses_custom_ffprobe(ffprobe_only_in_settings, caplog):
    env = ffprobe_only_in_settings
    caplog.set_level(logging.DEBUG, logger="stitchcut.services.ffmpeg_builder")
    out = env["tmp"] / "merged.mp3"
    cfg = MergeTaskConfig(input_paths=tuple(env["files"]), output_path=out, target_format="mp3")
    build_merge_command(cfg, temp_dir=env["tmp"], ffmpeg_bin=env["ffmpeg"])
    cut = CutTaskConfig(
        source_path=env["files"][0],
        output_path=env["tmp"] / "cut.mp3",
        time_range=TimeRange(start_seconds=0.0, end_seconds=0.5),
        cut_mode=CutMode.ORIGINAL,
    )
    build_cut_command(cut, ffmpeg_bin=env["ffmpeg"])
    probe_failures = [r.getMessage() for r in caplog.records
                      if "Failed to probe" in r.getMessage() or "Could not probe" in r.getMessage()]
    assert not probe_failures, probe_failures


def test_merge_view_uses_custom_ffprobe(ffprobe_only_in_settings):
    env = ffprobe_only_in_settings
    qm = QueueManager(config_dir=env["tmp"] / "cfg")
    view = MergeView(queue_manager=qm)
    try:
        view.set_files(env["files"])
        wait_for_merge_files(view)
        for p in env["files"]:
            assert view._metadata_cache.get(p) is not None, f"{p.name} was not probed"
    finally:
        view.deleteLater()
