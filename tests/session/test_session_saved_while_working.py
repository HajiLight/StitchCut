"""The session is saved soon after it changes, not only when the window closes.

Redteam 3, C-05: workspace.json was written only by closeEvent, so a kill, a crash of the process
or a power cut lost the Merge list and the Cut fields: 20 files and a name in the Merge tab, a
kill 3 s later, and the next start had none of them.  Now a change is saved once it has stayed
the same for a moment (about 1-2 s), with the same atomic write as at closing.
"""

from __future__ import annotations

import json
import shutil
import sys
import time

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


def pump(seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)


def saved(config) -> dict:
    try:
        return json.loads((config / "workspace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def count_saves(window: MainWindow, monkeypatch) -> list[int]:
    saves: list[int] = []
    real = window.workspace_service.save
    monkeypatch.setattr(window.workspace_service, "save", lambda state: (saves.append(1), real(state))[1])
    return saves


def test_the_merge_list_and_cut_fields_are_on_disk_without_closing(tmp_path):
    config = tmp_path / "cfg"
    files = [write_wav(tmp_path / f"{i}.wav", seconds=0.2) for i in range(3)]
    window = MainWindow(config_dir=config)
    window.show()
    window.merge_view.add_files(files)
    wait_for_merge_files(window.merge_view)
    window.merge_view.txt_custom_name.setText("praca_2h")
    window.cut_view.txt_start_time.setText("00:01:02")
    window.cut_view.txt_end_time.setText("00:02:00")

    def on_disk() -> bool:
        state = saved(config)
        return (
            len(state.get("merge_view", {}).get("file_paths", [])) == 3
            and state["merge_view"]["custom_name"] == "praca_2h"
            and state["cut_view"]["ranges_text"] == "00:01:02 - 00:02:00"
        )

    assert pump_until(on_disk, 5), saved(config)
    # The program "dies" here: the window is never closed.  The next start has all of it.
    again = MainWindow(config_dir=config)
    assert len(again.merge_view.get_files()) == 3
    assert again.merge_view.txt_custom_name.text() == "praca_2h"
    assert (again.cut_view.txt_start_time.text(), again.cut_view.txt_end_time.text()) == ("00:01:02", "00:02:00")
    again.close()
    window.close()


def test_nothing_is_written_while_nothing_changes(tmp_path, monkeypatch):
    window = MainWindow(config_dir=tmp_path)
    window.show()
    saves = count_saves(window, monkeypatch)
    pump(3)
    assert saves == []
    assert not (tmp_path / "workspace.json").exists()
    window.close()
    assert saves == [1], "closing saves as before"


def test_not_written_on_every_key_but_once_the_typing_stops(tmp_path, monkeypatch):
    window = MainWindow(config_dir=tmp_path)
    window.show()
    saves = count_saves(window, monkeypatch)
    for i in range(10):  # a key every 0.3 s for 3 s
        window.merge_view.txt_custom_name.setText("nazwa"[: i % 5 + 1] + str(i))
        pump(0.3)
    assert saves == [], "saved while the user was still typing"
    assert pump_until(lambda: len(saves) == 1, 4)
    pump(2.5)
    assert len(saves) == 1, "the same session is not written again"
    assert saved(tmp_path)["merge_view"]["custom_name"] == "nazwa9"
    window.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing semantics")
def test_settings_that_could_not_be_read_are_not_replaced_by_the_autosave(tmp_path, monkeypatch):
    from tests.history.test_history_keeps_the_plan_and_survives_a_lock import _lock_against_reading, _unlock

    (tmp_path / "workspace.json").write_text(json.dumps({"settings": {"language": "pl"}}), encoding="utf-8")
    before = (tmp_path / "workspace.json").read_bytes()
    handle = _lock_against_reading(tmp_path / "workspace.json")
    try:
        window = MainWindow(config_dir=tmp_path)
    finally:
        _unlock(handle)
    window.show()
    saves = count_saves(window, monkeypatch)
    window.merge_view.txt_custom_name.setText("nowa")
    pump(3)
    assert saves == []
    assert (tmp_path / "workspace.json").read_bytes() == before
    window.close()
