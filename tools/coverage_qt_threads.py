"""pytest plugin for coverage measurement: also traces code that runs on Qt's thread pool.

coverage.py follows Python threads, but not threads started by Qt (``QThreadPool``), where the
program reads files and checks results.  This plugin turns tracing on in every pool job.
Without it, for example, ``process_utils`` measures 53 % instead of 75 %.

    python -m coverage run -m pytest -p tools.coverage_qt_threads
    python -m coverage combine
    python -m coverage report

The settings are in ``[tool.coverage.*]`` of pyproject.toml.
"""

from __future__ import annotations

import sys
import threading


def pytest_configure(config) -> None:
    from stitchcut.core import process_utils

    original = process_utils._PoolJob.run

    def run(self) -> None:
        hook = getattr(threading, "_trace_hook", None)  # set by coverage through threading.settrace
        if hook is not None and sys.gettrace() is None:
            sys.settrace(hook)
        return original(self)

    process_utils._PoolJob.run = run
