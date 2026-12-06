"""Choosing formats in Cut: every task has its own file and no work is done twice."""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest

from stitchcut.core.models import TaskStatus
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import pump_until, wait_for_cut_source

requires_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe"
)


def _view(tmp_path: Path, source: Path) -> tuple[CutView, QueueManager]:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(source)
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:00.100")
    return view, qm


def _make_with_ffmpeg(path: Path) -> Path:
    import subprocess

    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.5", str(path)],
        check=True, timeout=60,
    )
    return path


@requires_ffmpeg
@pytest.mark.parametrize(("name", "checkbox"), [("a.wav", "chk_fmt_wav"), ("a.flac", "chk_fmt_flac")])
def test_lossless_format_identical_to_original_cannot_be_chosen_twice(tmp_path, name, checkbox):
    view, _ = _view(tmp_path, _make_with_ffmpeg(tmp_path / name))
    box = getattr(view, checkbox)

    assert view.chk_fmt_original.isChecked()
    assert not box.isEnabled(), "the same file would be made twice"
    assert box.toolTip()

    view.chk_fmt_original.setChecked(False)
    assert box.isEnabled()
    box.setChecked(True)

    view.chk_fmt_original.setChecked(True)
    assert not box.isChecked()
    assert not box.isEnabled()


@requires_ffmpeg
def test_other_formats_of_a_wav_source_stay_available(tmp_path):
    view, _ = _view(tmp_path, _make_with_ffmpeg(tmp_path / "a.wav"))
    assert view.chk_fmt_flac.isEnabled()
    assert view.chk_fmt_mp3.isEnabled()


@requires_ffmpeg
def test_copy_and_encode_of_an_mp3_are_two_files_with_two_names(tmp_path):
    source = _make_with_ffmpeg(tmp_path / "a.mp3")
    view, qm = _view(tmp_path, source)
    view.chk_fmt_mp3.setChecked(True)
    assert view.chk_fmt_mp3.isEnabled()

    view.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and not view._batch_active(), 60)

    tasks = qm.get_tasks()
    assert [t.status for t in tasks] == [TaskStatus.COMPLETED, TaskStatus.COMPLETED], [t.error_message for t in tasks]
    outputs = [t.output_path for t in tasks]
    assert len(set(outputs)) == 2
    assert all(p.exists() for p in outputs)
    planned = [t.cut_config.output_path for t in tasks]
    assert planned == outputs, "the file has the name the queue showed from the start"


@requires_ffmpeg
def test_same_name_from_two_ranges_gets_two_paths(tmp_path):
    source = _make_with_ffmpeg(tmp_path / "a.wav")
    view, qm = _view(tmp_path, source)
    from stitchcut.core.models import TimeRange

    ranges = [TimeRange(0.0, 0.1, label="x"), TimeRange(0.1, 0.2, label="x")]
    template = "{label}"
    reserved: set[Path] = set()
    first = view._create_cut_task_items(ranges[0], index=1, template=template, reserved_paths=reserved)
    second = view._create_cut_task_items(ranges[1], index=2, template=template, reserved_paths=reserved)
    assert first[0].cut_config.output_path != second[0].cut_config.output_path
