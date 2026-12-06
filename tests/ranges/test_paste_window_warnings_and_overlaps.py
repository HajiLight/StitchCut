"""Warnings and overlapping ranges in the paste window."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from tests.queue.test_paused_queue_and_ffmpeg_end_off_the_window_thread import (
    _make_tone_wav,
)


def test_a_warning_stays_on_the_line_that_caused_it(tmp_path):
    """A warning caused by must never be displayed on the row of.

    PasteRangesDialog keys the warning map by source line number but indexes the table
    by parsed-range position; parse_range_list drops unparsable lines, so the two
    indices diverge. The garbage line disappears from the preview and its 'Invalid
    format' message is shown next to a perfectly valid range."""
    from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog

    source = _make_tone_wav(tmp_path / "src.wav", 1, 1.0, 440)
    dlg = PasteRangesDialog(source_path=source, total_duration=600.0,
                            template="auto", target_ext="wav")
    dlg.txt_ranges_input.setPlainText(
        "00:00:00 - 00:00:10 Intro\n"
        "this line is garbage\n"
        "00:00:20 - 00:00:30 Interview"
    )
    app = QApplication.instance()
    app.processEvents()

    warnings_by_start: dict[str, str] = {}
    for row in range(dlg.table_preview.rowCount()):
        start_item = dlg.table_preview.item(row, 1)
        warn_item = dlg.table_preview.item(row, 6)
        if start_item and warn_item:
            warnings_by_start[start_item.text()] = warn_item.text()

    interview = warnings_by_start.get("00:00:20", "")
    assert "Invalid format" not in interview, (
        f"the unparsable line's warning was displayed on the valid 00:00:20 row: {interview!r} "
        f"(rows={warnings_by_start})"
    )


def test_overlapping_ranges_are_marked(tmp_path):
    """Overlapping ranges duplicate audio in the output; the dialog must warn or block.

    detect_range_overlaps() produces OVERLAPPING_RANGE warnings, but they carry no
    line_number, so the dialog stores them under the key -1 and never reads them back.
    can_cut() only looks at ranges beyond the file duration, so the batch runs and the
    same 10 seconds are cut into two files.
    """
    from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog

    source = _make_tone_wav(tmp_path / "src.wav", 1, 1.0, 440)
    dlg = PasteRangesDialog(source_path=source, total_duration=60.0,
                            template="auto", target_ext="wav")
    dlg.txt_ranges_input.setPlainText(
        "00:00:10 - 00:00:30 A\n"
        "00:00:20 - 00:00:40 B"
    )
    app = QApplication.instance()
    app.processEvents()

    warns = [dlg.table_preview.item(r, 6).text() for r in range(dlg.table_preview.rowCount())
             if dlg.table_preview.item(r, 6)]
    blocked = not dlg.btn_cut_now.isEnabled()
    flagged = any("verlap" in w for w in warns)
    assert flagged or blocked, (
        f"overlapping ranges 10-30 s and 20-40 s are accepted silently (rows={warns}, "
        f"cut button enabled={dlg.btn_cut_now.isEnabled()})"
    )
