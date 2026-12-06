"""'Show command' for a task that has not started builds its command away from the window's thread.

Building it reads every input with ffprobe: 51 processes for a list of 50 files, or 21 s for
each server that does not answer, all with the window frozen.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
import threading

import pytest
from PySide6.QtWidgets import QDialog, QTextEdit

from stitchcut.core import audio_metadata
from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskType
from stitchcut.services import ffmpeg_builder
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.queue_view import QueueView

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")


@pytest.fixture
def started_on_gui_thread(monkeypatch):
    seen: list[str] = []
    # Every module of the program that starts processes imports run_process from process_utils.
    modules = [m for name, m in sorted(sys.modules.items()) if name.startswith("stitchcut.") and hasattr(m, "run_process")]
    assert audio_metadata in modules
    for module in modules:
        original = module.run_process

        def recording(cmd, *args, _original=original, **kwargs):
            if threading.current_thread() is threading.main_thread():
                seen.append(Path(str(cmd[0])).name)
            return _original(cmd, *args, **kwargs)

        monkeypatch.setattr(module, "run_process", recording)
    audio_metadata.clear_probe_cache()
    yield seen
    audio_metadata.clear_probe_cache()


@pytest.fixture
def shown_texts(monkeypatch):
    """The real dialog waits for a click: its text is read instead."""
    texts: list[list[str]] = []

    def read_dialog(dialog: QDialog) -> int:
        texts.append([edit.toPlainText() for edit in dialog.findChildren(QTextEdit)])
        return 0

    monkeypatch.setattr(QDialog, "exec", read_dialog)
    return texts


def mp3(path: Path) -> Path:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=440:d=0.3", str(path)], check=True, timeout=60)
    return path


def view_with_waiting_task(tmp_path: Path, inputs: tuple[Path, ...]) -> tuple[QueueView, QueueManager]:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    qm.add_task(
        TaskItem(
            "t1", TaskType.MERGE, "[2]", "wynik.mp3",
            merge_config=MergeTaskConfig(input_paths=inputs, output_path=tmp_path / "wynik.mp3"),
        )
    )
    view = QueueView(queue_manager=qm)
    view.table_queue.selectRow(0)
    return view, qm


def test_no_helper_process_starts_on_the_gui_thread_and_the_command_is_shown(tmp_path, started_on_gui_thread, shown_texts):
    view, _ = view_with_waiting_task(tmp_path, (mp3(tmp_path / "a.mp3"), mp3(tmp_path / "b.mp3")))
    view._on_show_command_clicked()
    assert started_on_gui_thread == []
    assert len(shown_texts) == 1
    assert "ffmpeg" in shown_texts[0][0] and "wynik.mp3" in shown_texts[0][0]
    assert not list((tmp_path / "cfg").glob("concat_*")), "a preview leaves no list file"


def test_a_file_that_cannot_be_read_gives_an_empty_command_not_an_error(tmp_path, started_on_gui_thread, shown_texts):
    bad = tmp_path / "zly.mp3"
    bad.write_bytes(b"to nie jest dzwiek" * 20)
    view, _ = view_with_waiting_task(tmp_path, (bad, mp3(tmp_path / "b.mp3")))
    view._on_show_command_clicked()
    assert started_on_gui_thread == []
    assert shown_texts[0][0] == "-"


def test_a_second_click_during_the_build_does_nothing(tmp_path, shown_texts, monkeypatch):
    view, _ = view_with_waiting_task(tmp_path, (mp3(tmp_path / "a.mp3"), mp3(tmp_path / "b.mp3")))
    original = ffmpeg_builder.build_merge_command
    clicked: list[bool] = []

    def click_again_meanwhile(*args, **kwargs):
        clicked.append(view.btn_show_command.isEnabled())
        return original(*args, **kwargs)

    monkeypatch.setattr("stitchcut.ui.queue_view.build_merge_command", click_again_meanwhile)
    view._on_show_command_clicked()
    assert clicked == [False]
    assert view.btn_show_command.isEnabled()
    assert len(shown_texts) == 1
