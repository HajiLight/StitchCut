"""A pasted range list comes back when the paste window was closed without using it.

Before, Cancel, Esc and an output folder that cannot be used all threw the whole list away.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")

RANGES = "00:00:01 - 00:00:02 wstęp\n00:00:02 - 00:00:03"


@pytest.fixture
def view(tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    _load(view, write_wav(tmp_path / "a.wav", seconds=4.0))
    view.txt_output_dir.setText(str(tmp_path))
    return view


def _load(view: CutView, source: Path) -> None:
    view.set_source(source)
    wait_for_cut_source(view)


def _paste_window(view: CutView, action) -> str:
    """Opens the window with its button, runs ``action`` in it; returns the text it opened with."""
    seen: list[str] = []

    def in_dialog() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, PasteRangesDialog)
        seen.append(dialog.txt_ranges_input.toPlainText().removesuffix("\n"))  # the empty line for the next list
        action(dialog)

    QTimer.singleShot(0, in_dialog)
    view.btn_paste_ranges.click()
    return seen[0]


def _paste_and(button: str):
    def action(dialog: PasteRangesDialog) -> None:
        dialog.txt_ranges_input.setPlainText(RANGES)
        getattr(dialog, button).click()

    return action


def _cancel(dialog: PasteRangesDialog) -> None:
    dialog.btn_cancel.click()


def _press_esc(dialog: PasteRangesDialog) -> None:
    dialog.txt_ranges_input.setPlainText(RANGES)
    dialog.reject()


@pytest.mark.parametrize("leave", [_paste_and("btn_cancel"), _press_esc], ids=["cancel", "esc"])
def test_the_list_is_there_again_after_leaving_the_window(view, leave):
    assert _paste_window(view, leave) == ""

    def check(dialog: PasteRangesDialog) -> None:
        assert [dialog.table_preview.item(r, 4).text() for r in range(2)] == ["wstęp", ""]
        assert dialog.btn_add_to_queue.isEnabled()
        dialog.btn_cancel.click()

    assert _paste_window(view, check) == RANGES


def test_a_wrong_output_folder_does_not_cost_the_list(view, tmp_path):
    view.txt_output_dir.setText("wyniki")  # not a full path: refused after the window closed
    _paste_window(view, _paste_and("btn_add_to_queue"))
    assert view.queue_manager.get_tasks() == []

    view.txt_output_dir.setText(str(tmp_path))
    assert _paste_window(view, lambda dialog: dialog.btn_add_to_queue.click()) == RANGES
    assert len(view.queue_manager.get_tasks()) == 2


def test_a_used_list_is_gone_and_a_cleared_one_too(view):
    _paste_window(view, _paste_and("btn_add_to_queue"))
    assert len(view.queue_manager.get_tasks()) == 2
    assert _paste_window(view, _paste_and("btn_cancel")) == ""

    def clear(dialog: PasteRangesDialog) -> None:
        dialog.txt_ranges_input.clear()
        dialog.btn_cancel.click()

    assert _paste_window(view, clear) == RANGES
    assert _paste_window(view, _cancel) == ""


def test_lines_with_errors_wait_for_a_correction(view):
    """The good ranges are used; a refused line stays in the window, so it is corrected, not typed again."""
    wrong = "od 00:00:01 do 00:00:02 ważne"

    def add(dialog: PasteRangesDialog) -> None:
        dialog.txt_ranges_input.setPlainText(f"00:00:01 - 00:00:02 wstęp\n{wrong}\n# uwaga\n\n00:00:02 - 00:00:03")
        assert "(1)" in dialog.lbl_status_summary.text()
        dialog.btn_add_to_queue.click()

    _paste_window(view, add)
    assert len(view.queue_manager.get_tasks()) == 2
    assert _paste_window(view, _cancel) == wrong


def test_a_list_pasted_into_the_window_does_not_join_the_line_left_there(view):
    view._unused_range_lists[view.get_source()] = "Lista do wycięcia"

    def paste(dialog: PasteRangesDialog) -> None:
        dialog.txt_ranges_input.insertPlainText("00:00:01 - 00:00:02 wstęp")
        assert [r.label for r in dialog.parsed_ranges] == ["wstęp"]
        dialog.btn_cancel.click()

    _paste_window(view, paste)


def test_each_recording_has_its_own_list(view, tmp_path):
    first = view.get_source()
    _paste_window(view, _paste_and("btn_cancel"))
    _load(view, write_wav(tmp_path / "b.wav", seconds=4.0))
    assert _paste_window(view, _cancel) == ""
    _load(view, first)
    assert _paste_window(view, _cancel) == RANGES
