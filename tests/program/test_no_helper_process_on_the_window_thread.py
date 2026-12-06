"""The ffprobe / ffmpeg helper processes never run on the GUI thread.

``run_process`` is wrapped only to record the calling thread; the real ffprobe runs.
Real CutView / MergeView / QueueManager, real Qt event loop.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from stitchcut.core import audio_metadata
from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import run_now


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(["stitchcut_test", "-platform", "offscreen"])


def _pump_until(predicate, timeout_s: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


@pytest.fixture
def gui_thread_processes(monkeypatch):
    """Records every helper process started on the GUI (main) thread."""
    on_gui: list[str] = []
    # Every module of the program that starts processes imports run_process from process_utils.
    modules = [m for name, m in sorted(sys.modules.items()) if name.startswith("stitchcut.") and hasattr(m, "run_process")]
    assert audio_metadata in modules
    for module in modules:
        original = module.run_process

        def recording(cmd, *args, _original=original, **kwargs):
            if threading.current_thread() is threading.main_thread():
                on_gui.append(Path(str(cmd[0])).name)
            return _original(cmd, *args, **kwargs)

        monkeypatch.setattr(module, "run_process", recording)
    audio_metadata.clear_probe_cache()
    yield on_gui
    audio_metadata.clear_probe_cache()


def _mp3(path: Path, freq: int = 440) -> Path:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=1",
                    "-c:a", "libmp3lame", str(path)], check=True)
    return path


def test_cut_view_set_source_probes_off_gui_thread(tmp_path, qapp, gui_thread_processes):
    src = _mp3(tmp_path / "a.mp3")
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    try:
        view.set_source(src)
        assert _pump_until(lambda: view._source_metadata is not None, 30)
        assert gui_thread_processes == [], f"ran on GUI thread: {gui_thread_processes}"
    finally:
        view.deleteLater()


def test_merge_view_set_files_probes_off_gui_thread(tmp_path, qapp, gui_thread_processes):
    files = [_mp3(tmp_path / f"m{i}.mp3", 300 + 100 * i) for i in range(2)]
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    try:
        view.set_files(files)
        set_files_returned_with_metadata = all(view._metadata_cache.get(p) is not None for p in files)
        assert _pump_until(lambda: all(view._metadata_cache.get(p) is not None for p in files), 30)
        assert gui_thread_processes == [], f"ran on GUI thread: {gui_thread_processes}"
        # set_files must return before probing ends (no nested event loop waiting for it)
        assert not set_files_returned_with_metadata, "set_files waited for ffprobe"
    finally:
        view.deleteLater()


def test_queue_builds_command_off_gui_thread(tmp_path, qapp, gui_thread_processes):
    files = [_mp3(tmp_path / f"q{i}.mp3", 300 + 100 * i) for i in range(2)]
    out = tmp_path / "merged.mp3"
    qm = QueueManager(config_dir=tmp_path / "cfg")
    task_id = run_now(qm, TaskItem(
        task_id="", task_type=TaskType.MERGE, source_description="2", target_description=out.name,
        output_path=out, merge_config=MergeTaskConfig(input_paths=tuple(files), output_path=out, target_format="mp3"),
    ))
    assert _pump_until(lambda: qm.get_task(task_id).status not in (TaskStatus.PENDING, TaskStatus.RUNNING), 60)
    assert qm.get_task(task_id).status == TaskStatus.COMPLETED, qm.get_task(task_id).error_message
    assert gui_thread_processes == [], f"ran on GUI thread: {gui_thread_processes}"
