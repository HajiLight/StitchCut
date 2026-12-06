"""A job of the thread pool that ends while the program is closing.

The object that deletes finished jobs is a Qt object; when the program closes it may already be
gone while a job (for example a read of a file on a network drive that does not answer) is still
running.  The end of that job must then pass quietly: no exception and nothing written to stderr.
"""

from __future__ import annotations

from PySide6.QtCore import QThreadPool
from shiboken6 import Shiboken

from stitchcut.core import process_utils
from stitchcut.core.process_utils import AsyncJob


def _cleanup_object_gone(monkeypatch) -> None:
    remover = process_utils._JobRemover()
    monkeypatch.setattr(process_utils, "_REMOVER", remover)
    Shiboken.delete(remover)
    assert not Shiboken.isValid(remover)


def test_the_end_of_a_job_after_the_cleanup_object_is_gone_raises_nothing(monkeypatch, capfd):
    _cleanup_object_gone(monkeypatch)
    results: list[int] = []
    job = AsyncJob(lambda: 42)
    job.finished.connect(results.append)

    process_utils._PoolJob(job).run()  # the end of the job, here on this thread

    assert results == [42], "the result is still delivered"
    assert job.is_finished
    out, err = capfd.readouterr()
    assert err == ""


def test_the_end_of_a_job_on_a_pool_thread_after_the_cleanup_object_is_gone_writes_nothing(monkeypatch, capfd):
    _cleanup_object_gone(monkeypatch)
    job = AsyncJob(lambda: 7)
    pool = QThreadPool()  # only this job: waiting for it does not depend on other tests
    runnable = process_utils._PoolJob(job)

    pool.start(runnable)
    pool.waitForDone()

    assert job.is_finished and job.outcome == 7
    out, err = capfd.readouterr()
    assert err == "", "Qt writes an exception of a pool thread to stderr"
