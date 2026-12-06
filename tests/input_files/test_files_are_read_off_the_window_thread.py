"""Files are read off the window thread."""

from __future__ import annotations

import threading

import stitchcut.ui.merge_view as merge_view_module
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import pump_until


def test_adding_files_returns_before_they_are_read(tmp_path, monkeypatch):
    """Adding files must not block the event loop, not merely use another thread.

    Moving the ffprobe calls onto a worker thread is only half the guarantee: if the
    GUI thread then blocks on a semaphore waiting for that worker, the event loop is
    frozen exactly as before. The caller must return promptly and deliver results
    asynchronously.
    """
    observed: dict[str, object] = {}
    release = threading.Event()

    def slow_batch_worker(paths, ffprobe_bin=None):
        observed["thread"] = threading.get_ident()
        observed["count"] = len(paths)
        observed["released"] = release.wait(20)  # False: nobody let it go (add_files waited for it)
        return {p: None for p in paths}

    monkeypatch.setattr(merge_view_module, "probe_media_files_batch_worker", slow_batch_worker)

    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)

    targets = [tmp_path / f"x{i}.flac" for i in range(3)]
    view.add_files(targets)
    # add_files() has returned while the reading is still held: it did not wait for it.
    returned_before_the_reading_ended = "released" not in observed
    release.set()

    assert returned_before_the_reading_ended, "add_files() waited for the files to be read"
    assert pump_until(lambda: "released" in observed, 30)
    assert observed["released"] is True
    assert observed.get("count") == 3
    assert observed.get("thread") != threading.main_thread().ident, (
        "probing still runs on the Qt GUI thread"
    )
    assert pump_until(lambda: not view.is_probing, 30)
