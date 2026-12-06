"""A queue saved by an earlier version keeps its cut tasks, also with a cut mode that no longer exists.

Earlier versions knew a mode "video_exact" (never offered in the window).  A saved queue that
names it, or a damaged value, must load with the task in the original mode, not be thrown away.
"""

from __future__ import annotations

import json

import pytest

from stitchcut.core.models import CutMode, CutTaskConfig, TaskItem, TaskType, TimeRange
from stitchcut.services.queue_manager import QueueManager


@pytest.mark.parametrize("saved", ["video_exact", "nonsense", None, "audio_extract"])
def test_a_saved_cut_task_loads_with_any_cut_mode(tmp_path, saved):
    queue = QueueManager(config_dir=tmp_path)
    queue.add_task(TaskItem(
        task_id="cut-1",
        task_type=TaskType.CUT,
        source_description="a.wav [1-2s]",
        target_description="a_cut.wav",
        cut_config=CutTaskConfig(source_path=tmp_path / "a.wav", time_range=TimeRange(1.0, 2.0),
                                 output_path=tmp_path / "a_cut.wav"),
    ))
    assert queue.save_everything_now()
    state = json.loads(queue.queue_file.read_text(encoding="utf-8"))
    state[0]["cut_config"]["cut_mode"] = saved
    queue.queue_file.write_text(json.dumps(state), encoding="utf-8")

    loaded = QueueManager(config_dir=tmp_path).get_tasks()

    assert [t.task_id for t in loaded] == ["cut-1"]
    expected = CutMode.AUDIO_EXTRACT if saved == "audio_extract" else CutMode.ORIGINAL
    assert loaded[0].cut_config.cut_mode == expected
