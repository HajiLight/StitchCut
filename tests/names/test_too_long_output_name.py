"""A result name too long for the system is refused before any work, with the right sentence.

A 300-character name ran the whole merge or cut and ended with "the name has characters that
are not allowed" (Windows answers error 123 for such a name).  Real Qt and real file system.
"""

from __future__ import annotations

import os
import shutil

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.error_text import describe_os_error
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

WORDS = {"pl": "za długa", "en": "too long"}


def _no_message_boxes(monkeypatch) -> None:
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))


@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize("button", ["btn_merge_now", "btn_add_to_queue"])
def test_a_too_long_merge_name_is_refused_at_once(tmp_path, monkeypatch, language, button):
    set_application_language(language)
    _no_message_boxes(monkeypatch)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = MergeView(queue_manager=qm)
    view.set_files([write_wav(tmp_path / "a.wav"), write_wav(tmp_path / "b.wav")])
    wait_for_merge_files(view)
    out = tmp_path / "out"
    view.txt_output_dir.setText(str(out))
    view.combo_template.setCurrentIndex(view.combo_template.findData("custom"))
    view.txt_custom_name.setText("x" * 300)
    getattr(view, button).click()
    assert qm.get_tasks() == []
    assert WORDS[language] in view.lbl_status.text(), view.lbl_status.text()
    assert not out.exists() or not any(out.iterdir())


@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize("button", ["btn_cut_now", "btn_add_to_queue"])
def test_a_too_long_cut_name_is_refused_at_once(tmp_path, monkeypatch, language, button):
    set_application_language(language)
    _no_message_boxes(monkeypatch)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(write_wav(tmp_path / "src.wav", seconds=2.0))
    wait_for_cut_source(view)
    out = tmp_path / "out"
    view.txt_output_dir.setText(str(out))
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:01")
    view.combo_cut_template.setCurrentIndex(view.combo_cut_template.findData("{index}_{label}_{start}-{end}"))
    view.txt_label.setText("y" * 400)
    getattr(view, button).click()
    assert qm.get_tasks() == []
    assert WORDS[language] in view.lbl_status.text(), view.lbl_status.text()
    assert not out.exists() or not any(out.iterdir())


def test_a_name_at_the_limit_still_works(tmp_path, monkeypatch):
    _no_message_boxes(monkeypatch)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = MergeView(queue_manager=qm)
    view.set_files([write_wav(tmp_path / "a.wav"), write_wav(tmp_path / "b.wav")])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.combo_template.setCurrentIndex(view.combo_template.findData("custom"))
    view.txt_custom_name.setText("x" * (255 - len(".wav")))
    view.btn_add_to_queue.click()
    assert len(qm.get_tasks()) == 1


@pytest.mark.parametrize("language", ["pl", "en"])
def test_the_system_answer_for_a_too_long_name_is_described_as_too_long(tmp_path, language):
    """A task saved earlier still meets the system's error: its sentence must be the right one."""
    finished = tmp_path / ".tmp_12345678_wynik.wav"
    finished.write_bytes(b"")
    with pytest.raises(OSError) as raised:
        os.replace(finished, tmp_path / ("z" * 300 + ".wav"))  # how a finished result is saved
    text = describe_os_error(raised.value, tmp_path, language=language)
    assert WORDS[language] in text, text
