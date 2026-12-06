"""Correct JSON with a value of the wrong type in history.json or queue_state.json.

Redteam 3, C-04: 11 of 693 such files stopped the program at every start (the error window and
a crash.log entry, until the user found and deleted the file): a label that is a number, true
or NaN in the history, a progress of NaN or 1e308 and cut times of NaN in the queue.  The
program never writes such values, but a file edited by hand, damaged, or written by another
version can hold them.  A harmless value is now replaced by its default; a cut time that is
not a number makes the queue file count as damaged, like any other damage (a copy is kept).
"""

from __future__ import annotations

import json
import math

import pytest

from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import pump_until

HISTORY_ENTRY = {
    "id": "a1", "timestamp": "2026-11-01T10:00:00", "task_type": "merge", "input_paths": ["C:/x.wav", "C:/z.wav"],
    "output_path": "C:/y.wav", "output_format": "wav", "status": "completed", "execution_time_sec": 1.0,
    "command": ["ffmpeg"], "time_range": None, "label": "L", "validation_details": {"is_valid": True},
    "stderr_log": "log", "error_message": None, "conversion_plan_text": "plan", "verification_level": "exact",
}
CUT_TASK = {
    "task_id": "q1", "task_type": "cut", "source_description": "s", "target_description": "t", "status": "failed",
    "cut_config": {
        "source_path": "C:/x.wav", "output_path": "C:/y.wav", "cut_mode": "original",
        "time_range": {"start_seconds": 1.0, "end_seconds": 2.0, "is_to_end": False, "label": "L"},
        "output_config": {"format": "original", "mp3_config": {"bitrate_kbps": 192, "vbr": False, "channels": "original", "sample_rate": None},
                          "aac_config": {"bitrate_kbps": 192}},
    },
    "merge_config": None, "progress": 0.5, "error_message": "err", "output_path": "C:/y.wav",
    "created_at": "2026-11-01T10:00:00", "completed_at": "2026-11-01T10:00:05", "ffmpeg_command": ["ffmpeg"],
    "stderr_log": "log", "conversion_plan_text": "plan", "verification_level": "exact", "temp_files": [],
}
NOT_TEXT = [5, True, -1, math.nan, 1e308, [], {}]


def start_and_show_every_tab(config_dir) -> MainWindow:
    window = MainWindow(config_dir=config_dir)
    window.show()
    for i in range(window.tabs.count()):
        window.tabs.setCurrentIndex(i)
    return window


@pytest.mark.parametrize("field", ["label", "error_message", "conversion_plan_text", "verification_level"])
@pytest.mark.parametrize("value", NOT_TEXT, ids=repr)
def test_a_history_text_that_is_not_text_is_dropped_and_the_entry_kept(tmp_path, field, value):
    (tmp_path / "history.json").write_text(json.dumps([dict(HISTORY_ENTRY, **{field: value})]), encoding="utf-8")
    window = start_and_show_every_tab(tmp_path)
    [entry] = window.history_service.get_entries()
    assert getattr(entry, field) is None
    assert window.history_view.table_history.rowCount() == 1
    window.close()


@pytest.mark.parametrize("value", [math.nan, math.inf, "1", None, [], True], ids=repr)
def test_a_history_time_that_is_not_a_number_is_shown_as_none(tmp_path, value):
    entry = dict(HISTORY_ENTRY, task_type="cut", execution_time_sec=value,
                 time_range={"start_seconds": value, "end_seconds": value, "is_to_end": False, "label": value})
    (tmp_path / "history.json").write_text(json.dumps([entry]), encoding="utf-8")
    window = start_and_show_every_tab(tmp_path)
    [entry] = window.history_service.get_entries()
    assert entry.execution_time_sec == 0.0
    assert entry.time_range.start_seconds == 0.0 and entry.time_range.end_seconds is None
    assert window.history_view.table_history.rowCount() == 1
    window.close()


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, 1e308, -1, 7, None, "x", [], True], ids=repr)
def test_a_queue_progress_that_makes_no_sense_starts_from_zero_or_is_capped(tmp_path, value):
    (tmp_path / "queue_state.json").write_text(json.dumps([dict(CUT_TASK, progress=value)]), encoding="utf-8")
    window = start_and_show_every_tab(tmp_path)
    [task] = window.queue_manager.get_tasks()
    assert 0.0 <= task.progress <= 1.0
    assert window.queue_view.table_queue.rowCount() == 1
    window.close()


@pytest.mark.parametrize("key", ["start_seconds", "end_seconds"])
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf], ids=repr)
def test_a_cut_time_that_is_not_a_number_counts_as_damage(tmp_path, key, value):
    task = json.loads(json.dumps(CUT_TASK))
    task["cut_config"]["time_range"][key] = value
    content = json.dumps([task])
    (tmp_path / "queue_state.json").write_text(content, encoding="utf-8")
    window = start_and_show_every_tab(tmp_path)
    assert window.queue_manager.get_tasks() == []
    assert (tmp_path / "queue_state.json.corrupted").read_text(encoding="utf-8") == content
    window.close()


@pytest.mark.parametrize("value", [5, True, [], {}], ids=repr)
def test_a_queue_text_that_is_not_text_is_dropped(tmp_path, value):
    task = json.loads(json.dumps(CUT_TASK))
    task["cut_config"]["time_range"]["label"] = value
    task.update(error_message=value, conversion_plan_text=value, verification_level=value)
    (tmp_path / "queue_state.json").write_text(json.dumps([task]), encoding="utf-8")
    window = start_and_show_every_tab(tmp_path)
    [task] = window.queue_manager.get_tasks()
    assert task.cut_config.time_range.label is None and task.error_message is None
    assert task.conversion_plan_text is None and task.verification_level is None
    assert pump_until(lambda: window.queue_view.table_queue.rowCount() == 1, 2)
    window.close()
