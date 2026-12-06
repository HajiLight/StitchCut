"""The conversion plan hidden with "do not show" can be turned on again in the Settings tab.

Both places read and write the same setting in workspace.json: the box in Settings is ticked
when the plan is shown for lossless conversions.  Real windows of the program.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QDialog

from stitchcut.core.models import TaskStatus
from stitchcut.services.conversion_plan import ConversionPlan
from stitchcut.services.workspace import WorkspaceService
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_merge_files

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                  reason="ffmpeg/ffprobe not available")


def _open(config: Path) -> MainWindow:
    window = MainWindow(config_dir=config)
    window.show()
    QCoreApplication.processEvents()
    return window


def _close(window: MainWindow) -> None:
    window.close()
    QCoreApplication.processEvents()


def _lossless_plan() -> ConversionPlan:
    return ConversionPlan(target_format="wav", target_codec="pcm_s24le", target_sample_rate=8000, target_channels=1,
                          target_bit_depth=24, is_stream_copy=False, is_lossy=False, has_lossy_operations=False)


def _answer_the_plan(monkeypatch, shown: list[bool], tick_do_not_show: bool) -> None:
    """The plan window answers "Continue"; ``shown`` gets one entry each time it is shown."""
    def exec_(dialog):
        shown.append(dialog.chk_do_not_show is not None)
        if tick_do_not_show and dialog.chk_do_not_show is not None:
            dialog.chk_do_not_show.setChecked(True)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ConversionPlanDialog, "exec", exec_)


def test_the_box_in_settings_shows_the_saved_choice_after_a_restart(tmp_path):
    config = tmp_path / "cfg"

    first = _open(config)
    box = first.settings_view.chk_show_lossless_plan
    assert box.isChecked(), "by default the plan is shown"
    box.setChecked(False)
    assert first.workspace_state.settings.suppress_lossless_plan_dialog is True
    _close(first)
    assert WorkspaceService(config_dir=config).load().settings.suppress_lossless_plan_dialog is True

    second = _open(config)
    assert not second.settings_view.chk_show_lossless_plan.isChecked()
    second.settings_view.chk_show_lossless_plan.setChecked(True)
    _close(second)

    third = _open(config)
    assert third.settings_view.chk_show_lossless_plan.isChecked()
    assert third.workspace_state.settings.suppress_lossless_plan_dialog is False
    _close(third)


def test_do_not_show_in_the_plan_window_clears_the_box_in_settings_at_once(tmp_path, monkeypatch):
    window = _open(tmp_path / "cfg")
    box = window.settings_view.chk_show_lossless_plan
    assert box.isChecked()
    shown: list[bool] = []
    _answer_the_plan(monkeypatch, shown, tick_do_not_show=True)

    assert window.merge_view._confirm_conversion_plan(_lossless_plan()) is True

    assert shown == [True], "the plan window is shown once, with the box"
    assert not box.isChecked()
    assert window.workspace_state.settings.suppress_lossless_plan_dialog is True
    _close(window)


def _merge_once(window: MainWindow, inputs: list[Path], out: Path) -> None:
    merge = window.merge_view
    merge.set_files(inputs)
    wait_for_merge_files(merge)
    merge.combo_target_format.setCurrentIndex(merge.combo_target_format.findData("wav"))
    merge.txt_output_dir.setText(str(out))
    qm = window.queue_manager
    count = len(qm.get_tasks())
    merge.btn_merge_now.click()
    assert pump_until(lambda: len(qm.get_tasks()) > count, 30)
    task = qm.get_tasks()[-1]
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.has_live_process, 60)
    assert task.status == TaskStatus.COMPLETED


@needs_ffmpeg
def test_ticking_the_box_in_settings_shows_the_plan_at_the_next_lossless_merge(tmp_path, monkeypatch):
    inputs = [write_wav(tmp_path / "a.wav", seconds=0.5), tmp_path / "b.wav"]
    # 24-bit next to 16-bit: the merge converts, and nothing is lost, so "do not show" is offered.
    subprocess.run([shutil.which("ffmpeg"), "-y", "-v", "error", "-i", str(inputs[0]), "-c:a", "pcm_s24le",
                    str(inputs[1])], check=True, timeout=60)
    out = tmp_path / "wyniki"
    window = _open(tmp_path / "cfg")
    box = window.settings_view.chk_show_lossless_plan
    shown: list[bool] = []

    _answer_the_plan(monkeypatch, shown, tick_do_not_show=True)
    _merge_once(window, inputs, out)
    assert shown == [True]
    assert not box.isChecked()

    _merge_once(window, inputs, out)
    assert shown == [True], "hidden after do not show"

    box.setChecked(True)
    _answer_the_plan(monkeypatch, shown, tick_do_not_show=False)
    _merge_once(window, inputs, out)
    assert shown == [True, True], "shown again after the box in Settings was ticked"
    assert box.isChecked()
    assert window.workspace_state.settings.suppress_lossless_plan_dialog is False
    _close(window)
