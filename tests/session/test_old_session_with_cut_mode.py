"""Session files saved with the removed "Cut mode" list still load.

The Cut tab had a list "Cut mode" with one entry; it is gone.  Files written by earlier versions
keep the field (also with the old "video_exact" value or a damaged one): the program must start,
show the Cut tab as saved, and write the only mode back.
"""

from __future__ import annotations

import json
import shutil

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.services.workspace import WorkspaceService
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")


@pytest.mark.parametrize("saved_mode", ["original", "video_exact", "audio_extract", "nonsense", None])
def test_a_session_with_a_saved_cut_mode_loads(tmp_path, saved_mode):
    config = tmp_path / "cfg"
    source = write_wav(tmp_path / "rec.wav", seconds=5.0)
    service = WorkspaceService(config_dir=config)
    state = service.load()
    state.settings.startup_mode = "restore_session"
    state.cut_view.source_path = source
    state.cut_view.ranges_text = "00:00:01 - 00:00:02 Intro"
    service.save(state)
    files = [p for p in config.rglob("*.json") if "cut_view" in p.read_text(encoding="utf-8")]
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    data["cut_view"]["cut_mode"] = saved_mode
    files[0].write_text(json.dumps(data), encoding="utf-8")

    window = MainWindow(config_dir=config)
    window.show()
    wait_for_cut_source(window.cut_view)
    QCoreApplication.processEvents()
    view = window.cut_view
    assert view.get_source() == source
    assert view.txt_start_time.text() == "00:00:01" and view.txt_label.text() == "Intro"
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()
    window.close()
    assert json.loads(files[0].read_text(encoding="utf-8"))["cut_view"]["cut_mode"] == "original"
