"""An unknown token in a custom naming pattern is found before anything is cut.

"{foo}" stayed in the file name as it was typed.  Now the paste window says which token is
unknown and which ones exist, and does not let the ranges be queued.  Real dialog, real queue.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")


def _paste(tmp_path: Path, pattern: str, monkeypatch) -> tuple[dict, QueueManager]:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(write_wav(tmp_path / "src.wav", seconds=4.0))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    seen: dict = {}

    def in_dialog() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, PasteRangesDialog)
        dialog.combo_template.setCurrentIndex(dialog.combo_template.findData("custom"))
        dialog.txt_custom_template.setText(pattern)
        dialog.txt_ranges_input.setPlainText("00:00:01 - 00:00:02 Intro")
        dialog._bring_preview_up_to_date()
        QCoreApplication.processEvents()
        seen["enabled"] = dialog.btn_add_to_queue.isEnabled() or dialog.btn_cut_now.isEnabled()
        seen["status"] = dialog.lbl_status_summary.text()
        if seen["enabled"]:
            dialog.btn_cut_now.click()
        else:
            dialog.reject()

    QTimer.singleShot(0, in_dialog)
    view.btn_paste_ranges.click()
    pump_until(lambda: not qm.is_running and all(t.status != TaskStatus.PENDING for t in qm.get_tasks()), 60)
    return seen, qm


@pytest.mark.parametrize(("language", "words"), [("pl", ("{foo}", "Nieznany")), ("en", ("{foo}", "Unknown"))])
def test_an_unknown_token_is_named_and_nothing_is_cut(tmp_path, monkeypatch, language, words):
    set_application_language(language)
    seen, qm = _paste(tmp_path, "{index}_{foo}_{start}", monkeypatch)
    assert not seen["enabled"]
    assert all(w in seen["status"] for w in words), seen["status"]
    assert "{label}" in seen["status"]  # the tokens that exist are listed
    assert qm.get_tasks() == []
    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())


@pytest.mark.parametrize("pattern", ["{index}_{label}_{start}-{end}", "{source}_{idx}", "{label}"])
def test_known_tokens_still_work(tmp_path, monkeypatch, pattern):
    seen, qm = _paste(tmp_path, pattern, monkeypatch)
    assert seen["enabled"], seen["status"]
    task = qm.get_tasks()[-1]
    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert "{" not in task.output_path.name and "}" not in task.output_path.name


def test_several_unknown_tokens_are_all_named(tmp_path, monkeypatch):
    seen, _ = _paste(tmp_path, "{foo}-{Source}-{bar}", monkeypatch)
    assert not seen["enabled"]
    assert all(t in seen["status"] for t in ("{foo}", "{Source}", "{bar}")), seen["status"]
