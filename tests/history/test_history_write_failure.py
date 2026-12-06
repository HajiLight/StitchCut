"""History that cannot be written must not turn a finished task into a failed one.

history.json held open by another program is the real condition: Windows refuses to replace it.
The result file exists and passed validation, so the task is complete; a retry would only make a
duplicate.  The entry stays in memory and reaches the file as soon as it is free.
"""

from __future__ import annotations

import json
import shutil

import pytest

from stitchcut.core.models import TaskStatus
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


@pytest.fixture
def window(tmp_path):
    win = MainWindow(config_dir=tmp_path / "cfg")
    win.resize(1280, 800)
    win.show()
    yield win
    win.close()


def merge(window, tmp_path):
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "x.wav", seconds=0.2), write_wav(tmp_path / "y.wav", seconds=0.2)])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.btn_merge_now.click()
    task = window.queue_manager.get_tasks()[-1]
    finished = (TaskStatus.COMPLETED, TaskStatus.FAILED)
    assert pump_until(lambda: task.status in finished and not window.queue_manager.has_live_process, 30)
    return task


def test_the_finished_file_is_a_completed_task_and_the_user_hears_about_the_history(window, tmp_path):
    history_file = window.history_service.history_file
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("[]", encoding="utf-8")

    with open(history_file, "rb"):
        task = merge(window, tmp_path)

        assert task.output_path.exists()
        assert task.status is TaskStatus.COMPLETED, task.error_message
        assert window.merge_view.widget_success.isVisibleTo(window.merge_view)
        assert "history" in window.status_bar.currentMessage().lower()

    # The entry is not lost: it is in the History tab and reaches the file with the next save.
    assert task.task_id in [e.id for e in window.history_service.get_entries()]
    assert pump_until(lambda: task.task_id in [e["id"] for e in json.loads(history_file.read_text(encoding="utf-8"))], 10)


def test_a_retry_is_not_offered_for_a_finished_file(window, tmp_path):
    window.history_service.history_file.parent.mkdir(parents=True, exist_ok=True)
    window.history_service.history_file.write_text("[]", encoding="utf-8")
    with open(window.history_service.history_file, "rb"):
        task = merge(window, tmp_path)
    assert window.queue_manager.retry_task(task.task_id) is False
