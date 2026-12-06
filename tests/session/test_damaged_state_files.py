"""A damaged settings or queue file must never stop the program from starting.

Text in the window geometry and very deep JSON used to raise out of the start, so the program
would not open until the user found and deleted the file.  A copy of an unreadable file stays
next to it (.corrupted), as for every other kind of damage.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import WorkspaceService
from stitchcut.ui.main_window import MainWindow

REPO_ROOT = Path(__file__).resolve().parents[2]
DEEP_OBJECT = '{"a":' * 200_000 + "1" + "}" * 200_000
DEEP_LIST = "[" * 200_000 + "]" * 200_000


@pytest.mark.parametrize(
    "geometry",
    [
        "tekst",
        ["a", "b", "c", "d"],
        {"x": "a", "y": "b", "width": "c", "height": "d"},
        {"x": None, "y": None, "width": None, "height": None},
        {"x": 10**30, "y": 0, "width": 10**30, "height": 10**30},
        [10**30, 0, 10**30, 10**30],
        {"x": 1.5, "y": 2.5, "width": 800.5, "height": 600.5},
        {"x": True, "y": False, "width": True, "height": True},
        {"x": -5, "y": -5, "width": -800, "height": 0},
        {},
        [],
        7,
    ],
    ids=str,
)
def test_any_window_geometry_opens_a_usable_window(tmp_path, geometry):
    (tmp_path / "workspace.json").write_text(
        json.dumps({"settings": {"window_geometry": geometry, "startup_mode": "clean_start"}}), encoding="utf-8"
    )
    window = MainWindow(config_dir=tmp_path)
    assert window.width() >= window.minimumWidth() and window.height() >= window.minimumHeight()
    assert window.width() < 100_000 and window.height() < 100_000
    window.close()


def test_a_correct_geometry_is_still_restored(tmp_path):
    (tmp_path / "workspace.json").write_text(
        json.dumps({"settings": {"window_geometry": {"x": 40, "y": 50, "width": 900, "height": 650}, "startup_mode": "clean_start"}}),
        encoding="utf-8",
    )
    window = MainWindow(config_dir=tmp_path)
    assert (window.width(), window.height()) == (900, 650)
    window.close()


@pytest.mark.parametrize("content", [DEEP_OBJECT, DEEP_LIST], ids=["object", "list"])
def test_deep_json_in_workspace_gives_defaults_and_keeps_a_copy(tmp_path, content):
    (tmp_path / "workspace.json").write_text(content, encoding="utf-8")
    state = WorkspaceService(config_dir=tmp_path).load()
    assert state.merge_view.file_paths == []
    assert (tmp_path / "workspace.json.corrupted").read_text(encoding="utf-8") == content


@pytest.mark.parametrize("content", [DEEP_OBJECT, DEEP_LIST], ids=["object", "list"])
def test_deep_json_in_the_queue_gives_an_empty_queue_and_keeps_a_copy(tmp_path, content):
    (tmp_path / "queue_state.json").write_text(content, encoding="utf-8")
    assert QueueManager(config_dir=tmp_path).get_tasks() == []
    assert (tmp_path / "queue_state.json.corrupted").read_text(encoding="utf-8") == content


@pytest.mark.parametrize("content", [DEEP_OBJECT, DEEP_LIST], ids=["object", "list"])
def test_deep_json_in_the_history_gives_an_empty_history_and_keeps_a_copy(tmp_path, content):
    (tmp_path / "history.json").write_text(content, encoding="utf-8")
    assert HistoryService(config_dir=tmp_path).get_entries() == []
    assert (tmp_path / "history.json.corrupted").read_text(encoding="utf-8") == content


@pytest.mark.parametrize(
    "content",
    [
        DEEP_OBJECT,
        json.dumps({"settings": {"window_geometry": {"x": "a", "y": "b", "width": "c", "height": "d"}}}),
    ],
    ids=["deep_json", "text_in_geometry"],
)
def test_the_real_program_starts_with_such_a_file(tmp_path, content):
    """``python -m stitchcut``, the way a user starts it, in its own data folder."""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", WIN_PD_OVERRIDE_LOCAL_APPDATA=str(tmp_path), PYTHONPATH=str(REPO_ROOT))
    data_dir = Path(
        subprocess.run(
            [sys.executable, "-c", "from stitchcut.core.paths import get_app_data_dir; print(get_app_data_dir())"],
            env=env, capture_output=True, text=True, check=True, timeout=60,
        ).stdout.strip()
    )
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "workspace.json").write_text(content, encoding="utf-8")

    res = subprocess.run(
        [sys.executable, "-m", "stitchcut", "--smoke-test"],
        cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )

    assert res.returncode == 0, res.stderr[-1500:]
    log = next(tmp_path.rglob("stitchcut.log")).read_text(encoding="utf-8", errors="replace")
    assert "MainWindow initialized successfully" in log
    assert not list(tmp_path.rglob("crash.log"))
