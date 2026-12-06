"""The Cut tab while a cut runs."""

from __future__ import annotations

from pathlib import Path

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import wait_for_cut_source


def test_changing_the_source_during_a_cut_does_not_unlock_cutting(tmp_path: Path, make_custom_audio):
    """Changing the source during a cut does not unlock cutting.

    Earlier: Changing active source in CutView while cutting is in progress re-enables 'Cut Now'."""
    src1 = make_custom_audio("b5_s1.wav", duration=5.0)
    src2 = make_custom_audio("b5_s2.wav", duration=5.0)

    qm = QueueManager(config_dir=tmp_path)
    cut_view = CutView(queue_manager=qm)
    cut_view.set_source(src1)
    wait_for_cut_source(cut_view)
    cut_view.txt_end_time.setText("00:00:03")

    # Click Cut Now
    cut_view._on_cut_now_clicked()
    assert not cut_view.btn_cut_now.isEnabled(), "Button should be disabled during cutting"
    assert qm.is_running, "Queue should be actively running"

    # Now simulate user selecting a new source file in the GUI
    cut_view.set_source(src2)
    wait_for_cut_source(cut_view)

    # If button was re-enabled, user can launch concurrent cut and corrupt tracking state
    assert not cut_view.btn_cut_now.isEnabled(), (
        "Race condition: set_source() re-enabled 'Cut Now' button while task from previous source is still executing!"
    )
    qm.cancel_current_task()
