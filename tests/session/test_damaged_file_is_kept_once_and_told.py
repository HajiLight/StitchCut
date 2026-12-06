"""A damaged history, queue or settings file: one copy of it, and the window says so.

Redteam 3, C-06: the damaged file stays as it is until the program writes it again (the history
only after a task ends), so it was found damaged at every start and every start made another
full copy: five starts with a damaged 20 MB history gave five 20 MB copies.  Nothing in the
window said that the history had started again or where the old one was.
"""

from __future__ import annotations

import json

import pytest

from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import WorkspaceService
from stitchcut.ui.main_window import MainWindow

DAMAGED_HISTORY = json.dumps([{"id": f"e{i}", "task_type": "merge", "stderr_log": "x" * 5000} for i in range(50)])[:-9]
DAMAGED_QUEUE = '[{"task_id": "a", "task_t'
DAMAGED_SETTINGS = '{"settings": {"language": "pl"'


def copies(folder, name: str) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.startswith(f"{name}.corrupted"))


@pytest.mark.parametrize(
    "name, content, start",
    [
        ("history.json", DAMAGED_HISTORY, lambda d: HistoryService(config_dir=d)),
        ("queue_state.json", DAMAGED_QUEUE, lambda d: QueueManager(config_dir=d)),
        ("workspace.json", DAMAGED_SETTINGS, lambda d: WorkspaceService(config_dir=d).load()),
    ],
    ids=["history", "queue", "settings"],
)
def test_the_same_damage_is_copied_once(tmp_path, name, content, start):
    (tmp_path / name).write_text(content, encoding="utf-8")
    for _ in range(4):
        start(tmp_path)
    assert copies(tmp_path, name) == [f"{name}.corrupted"]
    assert (tmp_path / f"{name}.corrupted").read_text(encoding="utf-8") == content


def test_other_damage_gets_its_own_copy_and_the_first_stays(tmp_path):
    (tmp_path / "history.json").write_text("[1, ", encoding="utf-8")
    HistoryService(config_dir=tmp_path)
    (tmp_path / "history.json").write_text("[2, ", encoding="utf-8")
    HistoryService(config_dir=tmp_path)
    HistoryService(config_dir=tmp_path)
    assert copies(tmp_path, "history.json") == ["history.json.corrupted", "history.json.corrupted.2"]
    assert (tmp_path / "history.json.corrupted").read_text(encoding="utf-8") == "[1, "
    assert (tmp_path / "history.json.corrupted.2").read_text(encoding="utf-8") == "[2, "


@pytest.fixture(params=["en", "pl"])
def language(request):
    yield request.param
    set_application_language("en")


def test_the_window_says_what_started_again_and_where_the_copy_is(tmp_path, language):
    (tmp_path / "history.json").write_text(DAMAGED_HISTORY, encoding="utf-8")
    (tmp_path / "queue_state.json").write_text(DAMAGED_QUEUE, encoding="utf-8")
    # The settings file names the language, so it is checked on its own below.
    for _ in range(2):  # the second start finds the same damage: the same copy, the same words
        window = MainWindow(config_dir=tmp_path)
        window._on_language_changed(language)
        window.show()
        text = window.lbl_state_files.text()
        assert window.banner_state_files.isVisible()
        assert str(tmp_path / "history.json.corrupted") in text
        assert str(tmp_path / "queue_state.json.corrupted") in text
        assert ("uszkodzony" if language == "pl" else "damaged") in text, text
        window.close()
    assert copies(tmp_path, "history.json") == ["history.json.corrupted"]
    assert copies(tmp_path, "queue_state.json") == ["queue_state.json.corrupted"]


def test_damaged_settings_are_named_too_and_a_clean_start_says_nothing(tmp_path):
    (tmp_path / "workspace.json").write_text(DAMAGED_SETTINGS, encoding="utf-8")
    window = MainWindow(config_dir=tmp_path)
    window.show()
    assert str(tmp_path / "workspace.json.corrupted") in window.lbl_state_files.text()
    window.close()  # writes good settings: the next start has nothing to say

    window = MainWindow(config_dir=tmp_path)
    window.show()
    assert not window.banner_state_files.isVisible()
    assert window.lbl_state_files.text() == ""
    window.close()
