"""The 255 limit of a name is counted the way Windows counts it: in UTF-16 units.

Redteam 3, B-04: an emoji (or a rare CJK character outside the basic plane) is one character in
Python but two units for the system.  A label of 120 emoji passed the check of the name and the
work started, only to end with "FFmpeg could not process the files"; and a name of 105-110
emoji, which the system does take, failed as well, because the working copy (.tmp_<id>_ in
front) was shortened by Python characters and came out longer than 255 units.  Real cuts with
real FFmpeg through the Cut tab.
"""

from __future__ import annotations

import os
import shutil

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.error_text import system_name_length
from stitchcut.core.filename_utils import name_with_affixes, temporary_output_name
from stitchcut.core.models import TaskStatus
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")

NOTE = "\U0001F3B5"  # 🎵, two UTF-16 units
OLD_CJK = "\U00020000"  # 𠀀, two UTF-16 units


@pytest.mark.parametrize("text, units", [("abc", 3), ("Żółć", 4), (NOTE, 2), (NOTE * 3 + "a", 7), (OLD_CJK, 2)])
def test_the_length_the_system_sees(text, units):
    assert system_name_length(text) == units


@pytest.mark.parametrize("stem", [NOTE * 125, "a" + NOTE * 124, OLD_CJK * 127, "x" * 251])
def test_a_working_copy_name_fits_and_no_character_is_cut_in_half(stem):
    name = temporary_output_name(stem + ".wav", "85b3ded0")
    assert system_name_length(name) <= 255
    assert name.startswith(".tmp_85b3ded0_") and name.endswith(".wav")
    name.encode("utf-16-le")  # a lone half of a pair would raise here
    assert stem.startswith(name[len(".tmp_85b3ded0_"):-len(".wav")])


def test_the_tag_is_kept_too():
    name = name_with_affixes("BLAD_WALIDACJI_", NOTE * 125 + ".flac", "_abcdef")
    assert name.startswith("BLAD_WALIDACJI_") and name.endswith("_abcdef.flac")
    assert system_name_length(name) <= 255


def test_the_systems_refusal_of_such_a_name_is_said_as_too_long(tmp_path):
    from stitchcut.core.error_text import describe_os_error

    finished = write_wav(tmp_path / "done.wav", seconds=0.1)
    with pytest.raises(OSError) as raised:
        os.replace(finished, tmp_path / (NOTE * 130 + ".wav"))  # 130 characters, 264 units
    assert "too long" in describe_os_error(raised.value, tmp_path, language="en")


def _cut(tmp_path, monkeypatch, label: str):
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(write_wav(tmp_path / "src.wav", seconds=2.0))
    wait_for_cut_source(view)
    out = tmp_path / "out"
    view.txt_output_dir.setText(str(out))
    view.txt_start_time.setText("0.5")
    view.txt_end_time.setText("1.5")
    view.combo_cut_template.setCurrentIndex(view.combo_cut_template.findData("{label}_{start}-{end}"))
    view.txt_label.setText(label)
    view.btn_cut_now.click()
    return qm, view, out


@pytest.mark.parametrize("count", [105, 110])
def test_a_name_the_system_takes_is_cut(tmp_path, monkeypatch, count):
    qm, _, out = _cut(tmp_path, monkeypatch, NOTE * count)
    [task] = qm.get_tasks()
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.has_live_process, 60)
    assert task.status is TaskStatus.COMPLETED, task.error_message
    [result] = list(out.iterdir())
    assert result.name.startswith(NOTE * count) and system_name_length(result.name) <= 255


@pytest.mark.parametrize("label", [NOTE * 120, OLD_CJK * 130])
def test_a_name_the_system_refuses_is_refused_at_once(tmp_path, monkeypatch, label):
    qm, view, out = _cut(tmp_path, monkeypatch, label)
    assert qm.get_tasks() == []
    assert "too long" in view.lbl_status.text() or "za długa" in view.lbl_status.text(), view.lbl_status.text()
    assert not out.exists() or not any(out.iterdir())
