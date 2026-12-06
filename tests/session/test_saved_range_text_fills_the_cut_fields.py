"""The saved cut range is restored when the app starts again."""

from __future__ import annotations

import subprocess

import pytest
from PySide6.QtWidgets import QApplication

from stitchcut.services.workspace import WorkspaceService
from stitchcut.ui.main_window import MainWindow


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(["stitchcut_test", "-platform", "offscreen"])


def test_saved_range_is_restored_into_cut_view(tmp_path, qapp):
    src = tmp_path / "rec.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=600",
                    "-c:a", "pcm_s16le", str(src)], check=True)

    ws = WorkspaceService(config_dir=tmp_path)
    state = ws.load()
    state.settings.startup_mode = "restore_session"
    state.cut_view.source_path = src
    state.cut_view.ranges_text = "00:01:05 - 00:02:30 Wywiad"
    ws.save(state)

    win = MainWindow(config_dir=tmp_path)
    try:
        assert win.cut_view.txt_start_time.text() == "00:01:05"
        assert win.cut_view.txt_end_time.text() == "00:02:30"
        assert win.cut_view.txt_label.text() == "Wywiad"
    finally:
        win.queue_manager.shutdown()
        win.deleteLater()
