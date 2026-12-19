"""Every pasted line has its own row and status."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.i18n.catalog import format_range_count, set_application_language
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog


def _rows(dialog: PasteRangesDialog) -> list[list[str]]:
    table = dialog.table_preview
    return [
        [table.item(r, c).text() if table.item(r, c) else "" for c in range(table.columnCount())]
        for r in range(table.rowCount())
    ]


def _dialog(text: str, duration: float = 600.0) -> PasteRangesDialog:
    dialog = PasteRangesDialog(
        source_path=Path("src.wav"), total_duration=duration, template="auto", target_ext="wav"
    )
    dialog.txt_ranges_input.setPlainText(text)
    QCoreApplication.processEvents()
    return dialog


def test_bad_line_has_its_own_row_and_the_good_lines_keep_a_clean_status():
    set_application_language("en")
    dialog = _dialog("this line is garbage\n00:00:10 - 00:00:20 Good\n\n# comment\n00:00:30 - 00:00:20 Inverted")

    rows = _rows(dialog)
    assert len(rows) == 3
    assert rows[0][5] == "this line is garbage"
    assert rows[0][6] == "Invalid format"
    assert rows[1][1] == "00:00:10"
    assert rows[1][6] == "Range is valid"
    assert rows[1][0] == "01", "numbers count the ranges that will be cut"
    assert "after start" in rows[2][6]
    assert len(dialog.parsed_ranges) == 1
    assert dialog.btn_add_to_queue.isEnabled(), "the good line can still be cut"


def test_summary_is_a_readable_sentence_in_both_languages():
    set_application_language("en")
    dialog = _dialog("garbage\n00:00:10 - 00:00:30 A\n00:00:20 - 00:00:40 B")
    assert dialog.lbl_status_summary.text() == (
        "2 ranges to cut, lines with errors will be skipped and left here to correct (1), overlapping ranges (2)"
    )
    set_application_language("pl")
    dialog = _dialog("garbage\n00:00:10 - 00:00:30 A\n00:00:20 - 00:00:40 B")
    assert dialog.lbl_status_summary.text() == (
        "2 zakresy do wycięcia, linie z błędami zostaną pominięte i poczekają tu na poprawkę (1), nakładające się zakresy (2)"
    )


def test_overlap_marks_exactly_the_overlapping_rows():
    set_application_language("en")
    dialog = _dialog("00:00:10 - 00:00:30 A\n00:00:40 - 00:00:50 Apart\n00:00:20 - 00:00:35 B\ngarbage")
    rows = _rows(dialog)
    assert "Overlap" in rows[0][6]
    assert rows[1][6] == "Range is valid"
    assert "Overlap" in rows[2][6]
    assert "Overlap" not in rows[3][6]


def test_range_past_the_end_blocks_cutting_and_names_the_range():
    set_application_language("en")
    dialog = _dialog("garbage\n00:00:10 - 00:00:20 A\n00:00:30 - 00:02:00 B", duration=60.0)
    assert not dialog.btn_cut_now.isEnabled()
    assert "beyond" in _rows(dialog)[2][6]
    assert dialog.lbl_status_summary.text().endswith(": 02")


@pytest.mark.parametrize(
    ("count", "expected"),
    [(0, "0 zakresów"), (1, "1 zakres"), (2, "2 zakresy"), (5, "5 zakresów"), (12, "12 zakresów"), (22, "22 zakresy")],
)
def test_polish_plural_of_ranges(count, expected):
    assert format_range_count(count, lambda s: "Scalanie") == expected
