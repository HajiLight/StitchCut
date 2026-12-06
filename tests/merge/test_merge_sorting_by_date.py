"""Sorting the merge list by the date in the file names."""

from __future__ import annotations

from pathlib import Path

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView


def test_sorting_by_date_uses_the_time_of_day_too(tmp_path: Path):
    """Sorting by date uses the time of day too.

    Earlier: MergeView 'Date in Filename (Chronological)' ignores time of day for same-date files."""
    f_evening = Path("REC_20261028_180000.wav")
    f_morning = Path("REC_20261028_090000.wav")
    
    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)
    view.set_files([f_evening, f_morning])
    
    # Change sort to 'Date in Filename (Chronological)'
    idx = view.combo_sort.findData("date")
    view.combo_sort.setCurrentIndex(idx)
    
    sorted_files = view.get_files()
    assert sorted_files == [f_morning, f_evening], (
        f"Expected morning file before evening file, but got: {[p.name for p in sorted_files]} "
        f"(time of day was completely ignored in chronological sorting)"
    )


def test_sorting_by_date_orders_different_days(tmp_path: Path):
    """Files on different dates correctly sort chronologically."""
    f1 = Path("REC_20261027_180000.wav")
    f2 = Path("REC_20261028_090000.wav")
    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)
    view.set_files([f2, f1])
    idx = view.combo_sort.findData("date")
    view.combo_sort.setCurrentIndex(idx)
    assert view.get_files() == [f1, f2]
