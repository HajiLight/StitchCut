"""Very long pasted range lists keep the window responsive and the preview right.

Every key used to parse all lines, compare every pair of ranges, and look through all the names
already planned for every range: 5000 lines took about 8 s per key, and 2000 overlapping ranges
gave almost 2 million warnings.  Short lists still update at every key.
"""

from __future__ import annotations

import time

import pytest

from stitchcut.core.models import TimeRange
from stitchcut.core.time_utils import MAX_OVERLAP_WARNINGS, detect_range_overlaps, overlapping_range_numbers
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source

REBUILD_LIMIT_SEC = 3.0


def clock(seconds: int) -> str:
    return f"{seconds // 3600:02d}:{(seconds // 60) % 60:02d}:{seconds % 60:02d}"


def separate_ranges(count: int) -> str:
    return "\n".join(f"{clock(i)} - {clock(i + 1)} etykieta {i}" for i in range(count))


def overlapping_ranges(count: int) -> str:
    return "\n".join(f"00:00:{i % 60:02d}.{i % 1000:03d} - 10:00:00" for i in range(count))


@pytest.fixture
def dialog(tmp_path):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_source(write_wav(tmp_path / "a.wav", seconds=2.0))
    wait_for_cut_source(view)
    return PasteRangesDialog(
        source_path=tmp_path / "a.wav", target_ext="wav", plan_output_names=view._planned_output_names
    )


def wait_for_preview(dialog: PasteRangesDialog, rows: int) -> None:
    assert pump_until(lambda: dialog.table_preview.rowCount() == rows, 30), dialog.table_preview.rowCount()


@pytest.mark.parametrize(("text", "rows"), [(separate_ranges(5000), 5000), (overlapping_ranges(2000), 2000)], ids=["5000", "2000_overlapping"])
def test_a_key_in_a_long_list_returns_at_once_and_the_preview_follows(dialog, text, rows):
    """A key does not rebuild a long preview at once: it waits for a pause in typing, then follows."""
    dialog.txt_ranges_input.setPlainText(text)
    wait_for_preview(dialog, rows)

    dialog.txt_ranges_input.moveCursor(dialog.txt_ranges_input.textCursor().MoveOperation.End)
    dialog.txt_ranges_input.insertPlainText("\n23:00:00 - 23:00:01 nowy")
    # Without a clock: the key has returned and the preview is not rebuilt yet, a timer will do it.
    assert dialog.table_preview.rowCount() == rows
    assert dialog._preview_timer.isActive()
    wait_for_preview(dialog, rows + 1)


@pytest.mark.timing
@pytest.mark.parametrize(("text", "rows"), [(separate_ranges(5000), 5000), (overlapping_ranges(2000), 2000)], ids=["5000", "2000_overlapping"])
def test_a_long_list_is_shown_within_seconds(dialog, text, rows):
    """5000 lines once took about 8 s per key; the whole preview now takes well under REBUILD_LIMIT_SEC."""
    start = time.perf_counter()
    dialog.txt_ranges_input.setPlainText(text)
    wait_for_preview(dialog, rows)
    assert time.perf_counter() - start < REBUILD_LIMIT_SEC


def test_a_button_clicked_before_the_preview_caught_up_uses_the_current_text(dialog):
    dialog.txt_ranges_input.setPlainText(separate_ranges(500))
    wait_for_preview(dialog, 500)
    dialog.txt_ranges_input.moveCursor(dialog.txt_ranges_input.textCursor().MoveOperation.End)
    dialog.txt_ranges_input.insertPlainText("\n23:00:00 - 23:00:01 nowy")
    dialog.btn_add_to_queue.click()
    assert len(dialog.parsed_ranges) == 501
    assert dialog.run_now is False


def test_a_button_is_refused_when_the_current_text_has_no_range(dialog):
    dialog.txt_ranges_input.setPlainText(separate_ranges(300))
    wait_for_preview(dialog, 300)
    dialog.txt_ranges_input.setPlainText("zwykly tekst\n" * 300)
    accepted: list[int] = []
    dialog.accepted.connect(lambda: accepted.append(1))
    dialog.btn_cut_now.click()
    assert accepted == []


def test_a_short_list_still_updates_at_every_key(dialog):
    dialog.txt_ranges_input.setPlainText(separate_ranges(10))
    assert dialog.table_preview.rowCount() == 10
    dialog.txt_ranges_input.moveCursor(dialog.txt_ranges_input.textCursor().MoveOperation.End)
    dialog.txt_ranges_input.insertPlainText("\n23:00:00 - 23:00:01")
    assert dialog.table_preview.rowCount() == 11


def test_the_preview_marks_every_overlapping_range_of_a_long_list(dialog):
    dialog.txt_ranges_input.setPlainText(overlapping_ranges(2000))
    wait_for_preview(dialog, 2000)
    assert "2000" in dialog.lbl_status_summary.text()


def test_names_of_a_long_list_stay_unique(dialog):
    dialog.txt_ranges_input.setPlainText("\n".join("00:00:00 - 00:00:01" for _ in range(1000)))
    wait_for_preview(dialog, 1000)
    names = [dialog.table_preview.item(row, 5).text() for row in range(1000)]
    assert len({name.casefold() for name in names}) == 1000


@pytest.mark.parametrize(
    ("ranges", "expected"),
    [
        ([(0, 10), (10, 20)], set()),
        ([(0, 10), (5, 20)], {1, 2}),
        ([(0, 100), (10, 20), (30, 40)], {1, 2, 3}),
        ([(30, 40), (10, 20), (0, 100)], {1, 2, 3}),
        ([(0, 10), (20, 30), (25, None)], {2, 3}),
        ([(1, 2), (1, 2)], {1, 2}),
    ],
)
def test_overlapping_numbers_agree_with_comparing_every_pair(ranges, expected):
    items = [TimeRange(s, e, is_to_end=e is None) for s, e in ranges]
    assert overlapping_range_numbers(items) == expected
    pairs = {n for w in detect_range_overlaps(items) for n in (w.params["item_a"], w.params["item_b"])}
    assert pairs == expected


@pytest.mark.timing
def test_the_list_of_pairs_has_a_limit_and_the_numbers_do_not():
    items = [TimeRange(i / 1000, 36000.0) for i in range(2000)]
    start = time.perf_counter()
    warnings = detect_range_overlaps(items)
    numbers = overlapping_range_numbers(items)
    assert time.perf_counter() - start < 1.0
    assert len(warnings) == MAX_OVERLAP_WARNINGS
    assert len(numbers) == 2000
