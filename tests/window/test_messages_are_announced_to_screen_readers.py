"""An error under the buttons and the success banner are announced to a screen reader.

Stage 9: the messages were only shown.  The focus stays on the button that was pressed, so a
screen reader (Narrator, NVDA) said nothing about them.  Now each is sent as an accessibility
announcement, which Windows passes on as a UI Automation notification: an error at once
(assertive), a success after what the reader is saying (polite).
"""

from __future__ import annotations

import shutil

import pytest
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent

from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.history.test_history_keeps_the_plan_and_survives_a_lock import _lock_against_reading, _unlock
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")

ASSERTIVE = QAccessible.AnnouncementPoliteness.Assertive
POLITE = QAccessible.AnnouncementPoliteness.Polite


@pytest.fixture
def heard(monkeypatch) -> list[tuple[str, object]]:
    """The announcements, as (message, politeness)."""
    got: list[tuple[str, object]] = []
    original = QAccessible.updateAccessibility

    def record(event):
        if isinstance(event, QAccessibleAnnouncementEvent):
            got.append((event.message(), event.politeness()))
        return original(event)

    monkeypatch.setattr(QAccessible, "updateAccessibility", staticmethod(record))
    return got


@pytest.fixture(params=["pl", "en"])
def language(request):
    set_application_language(request.param)
    yield request.param
    set_application_language("en")


def _merge(tmp_path) -> tuple[MergeView, QueueManager]:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = MergeView(queue_manager=qm)
    view.show()
    view.add_files([write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)])
    wait_for_merge_files(view)
    return view, qm


def _cut(tmp_path, seconds=2.0) -> tuple[CutView, QueueManager]:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.show()
    view.set_source(write_wav(tmp_path / "src.wav", seconds=seconds))
    wait_for_cut_source(view)
    view.chk_to_end.setChecked(True)
    return view, qm


def test_a_merge_error_is_announced_at_once(tmp_path, heard, language):
    view, _ = _merge(tmp_path)
    view.txt_output_dir.setText("abc")
    view.btn_merge_now.click()
    assert heard == [(view.lbl_status.text(), ASSERTIVE)]
    assert view.lbl_status.text()


def test_a_finished_merge_is_announced(tmp_path, heard, language):
    view, qm = _merge(tmp_path)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.btn_merge_now.click()
    task = qm.get_tasks()[-1]
    assert pump_until(lambda: task.status is TaskStatus.COMPLETED and view.widget_success.isVisibleTo(view), 30)
    assert heard[-1] == (view.lbl_success_message.text(), POLITE)
    assert task.output_path.name in heard[-1][0]


def test_a_cut_error_about_the_folder_is_announced(tmp_path, heard, language):
    view, _ = _cut(tmp_path)
    view.txt_output_dir.setText("abc")
    view.btn_cut_now.click()
    assert heard == [(view.lbl_status.text(), ASSERTIVE)]


def test_a_too_long_cut_name_is_announced(tmp_path, heard, language):
    view, _ = _cut(tmp_path)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.combo_cut_template.setCurrentIndex(view.combo_cut_template.findData("{index}_{label}_{start}-{end}"))
    view.txt_label.setText("x" * 300)
    view.btn_cut_now.click()
    assert heard == [(view.lbl_status.text(), ASSERTIVE)]


def test_a_failed_cut_is_announced(tmp_path, heard, language):
    view, qm = _cut(tmp_path)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    handle = _lock_against_reading(tmp_path / "src.wav")
    try:
        view.btn_cut_now.click()
        assert pump_until(lambda: not qm.is_running and not view._batch_active(), 60)
    finally:
        _unlock(handle)
    # Once, with every file of the batch: the error of the task alone came right before it.
    assert heard == [(view.lbl_status.text(), ASSERTIVE)]


def test_a_finished_cut_is_announced(tmp_path, heard, language):
    view, qm = _cut(tmp_path)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and view.widget_success.isVisibleTo(view), 60)
    assert heard[-1] == (view.lbl_success_message.text(), POLITE)


def test_a_failed_merge_is_announced_once(tmp_path, heard, language):
    view, qm = _merge(tmp_path)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    handle = _lock_against_reading(tmp_path / "b.wav")
    try:
        view.btn_merge_now.click()
        task = qm.get_tasks()[-1]
        assert pump_until(lambda: task.status is TaskStatus.FAILED and not qm.has_live_process, 60)
    finally:
        _unlock(handle)
    assert heard == [(view.lbl_status.text(), ASSERTIVE)]


def test_the_same_error_after_a_new_click_is_announced_again(tmp_path, heard, language):
    view, _ = _merge(tmp_path)
    view.txt_output_dir.setText("abc")
    view.btn_merge_now.click()
    view.btn_merge_now.click()
    assert len(heard) == 2 and heard[0] == heard[1]
