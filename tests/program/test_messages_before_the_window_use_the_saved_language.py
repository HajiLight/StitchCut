"""What is shown before the window exists is in the language of the settings.

Redteam 3, D-08: with another copy holding the lock without answering, the second start said
"StitchCut już działa, ale nie odpowiada..." also to a user with English settings (and with no
settings at all, where the program starts in English).  The language is set by the window, and
before it the catalog answered with its own default, Polish.  Now the saved language is read
(only read) at the start of main().

Real separate process: the lock is held here, the second start runs the real main().
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtCore import QLockFile

from stitchcut.services.single_instance import LOCK_FILE_NAME
from stitchcut.services.workspace import read_saved_language

REPO_ROOT = Path(__file__).resolve().parents[2]
TIMEOUT = 60

_SECOND_START = """
import sys
from PySide6.QtWidgets import QMessageBox
QMessageBox.warning = staticmethod(lambda parent, title, text, *a, **k: print("MESSAGE:", text, flush=True))
import stitchcut.main as m
print("RETURNED", m.main(["stitchcut"]), flush=True)
"""


def _env(base: Path) -> dict[str, str]:
    return dict(os.environ, QT_QPA_PLATFORM="offscreen", WIN_PD_OVERRIDE_LOCAL_APPDATA=str(base), PYTHONPATH=str(REPO_ROOT))


def _data_dir(base: Path) -> Path:
    found = subprocess.run(
        [sys.executable, "-c", "from stitchcut.core.paths import get_app_data_dir; print(get_app_data_dir())"],
        env=_env(base), capture_output=True, text=True, check=True, timeout=TIMEOUT,
    ).stdout.strip()
    return Path(found)


@pytest.mark.parametrize(
    "saved, expected",
    [
        (None, "StitchCut is already running but does not respond."),
        ("en", "StitchCut is already running but does not respond."),
        ("pl", "StitchCut już działa, ale nie odpowiada."),
    ],
)
def test_the_other_copy_does_not_answer_in_the_saved_language(tmp_path, saved, expected):
    data = _data_dir(tmp_path)
    data.mkdir(parents=True, exist_ok=True)
    if saved:
        (data / "workspace.json").write_text(json.dumps({"settings": {"language": saved}}), encoding="utf-8")
    lock = QLockFile(str(data / LOCK_FILE_NAME))
    assert lock.tryLock(0), "a copy that holds the lock and does not answer"
    try:
        result = subprocess.run(
            [sys.executable, "-c", _SECOND_START], env=_env(tmp_path), cwd=tmp_path,
            capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT,
        )
    finally:
        lock.unlock()
    assert "RETURNED 0" in result.stdout, result.stderr[-2000:]
    messages = [line for line in result.stdout.splitlines() if line.startswith("MESSAGE:")]
    assert len(messages) == 1 and expected in messages[0], messages


@pytest.mark.parametrize(
    "content, language",
    [
        ('{"settings": {"language": "pl"}}', "pl"),
        ('{"settings": {"language": "en"}}', "en"),
        ('{"settings": {"language": "de"}}', "en"),
        ('{"settings": {"language": 5}}', "en"),
        ('{"settings": 5}', "en"),
        ("[1, 2", "en"),
        ("", "en"),
    ],
)
def test_reading_the_language_only_reads(tmp_path, content, language):
    (tmp_path / "workspace.json").write_text(content, encoding="utf-8")
    (tmp_path / ".tmp_12345678_workspace.json").write_text("of the copy that is running", encoding="utf-8")
    assert read_saved_language(tmp_path) == language
    assert sorted(p.name for p in tmp_path.iterdir()) == [".tmp_12345678_workspace.json", "workspace.json"]


def test_no_data_folder_yet_means_english(tmp_path):
    assert read_saved_language(tmp_path / "not_there") == "en"
