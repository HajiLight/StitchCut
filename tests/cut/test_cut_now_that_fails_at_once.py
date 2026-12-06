"""Cut Now that fails at once says so and unlocks the tab."""

from __future__ import annotations

import stitchcut.services.queue_manager as queue_manager_module
from stitchcut.core.models import (
    TaskStatus,
)
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import wait_for_command_built, wait_for_cut_source
from tests.queue.test_paused_queue_and_ffmpeg_end_off_the_window_thread import (
    write_pcm_wav,
)


def test_cut_now_that_fails_at_once_says_so_and_unlocks_the_tab(tmp_path, monkeypatch):
    """Cut Now must surface a start failure and re-enable the controls."""
    src = write_pcm_wav(tmp_path / "source.wav", seconds=1.0)

    qm = QueueManager(config_dir=tmp_path)
    view = CutView(queue_manager=qm)
    view.set_source(src)
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:00.500")

    def boom(*args, **kwargs):
        raise RuntimeError("simulated cut start-up failure")

    monkeypatch.setattr(queue_manager_module, "build_cut_command", boom)

    assert view.btn_cut_now.isEnabled(), "precondition: Cut Now must start enabled"
    view._on_cut_now_clicked()
    wait_for_command_built(qm)  # the command is built off the GUI thread

    assert view._active_task_ids, "view did not record any active task id"
    statuses = [qm.get_task(tid).status for tid in view._active_task_ids if qm.get_task(tid)]
    assert statuses and all(s is TaskStatus.FAILED for s in statuses), statuses

    breaches: list[str] = []
    if "simulated" not in view.lbl_status.text():
        breaches.append("the start-up error was swallowed (never shown to the user)")
    if not view.btn_cut_now.isEnabled():
        breaches.append("Cut Now stayed disabled forever although nothing is running")
    assert not breaches, "GUI state machine breached after an immediate failure: " + "; ".join(breaches)
