"""A range is two times with a dash; the only words in place of a time are "start" and "end".

Before, "od 12:30:00 do 13:15:00" was cut, but "od" became the label and got into the file name.
Now such a line is marked as wrong, with an example of the right one, and nothing is guessed.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import RangeWarningCode
from stitchcut.core.time_utils import parse_range_line
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog


@pytest.mark.parametrize(
    ("line", "start", "end", "label"),
    [
        ("start - 04:53:25", 0.0, 17605.0, None),
        ("START – 04:53:25 pierwsza część", 0.0, 17605.0, "pierwsza część"),
        ("początek - 04:53:25", 0.0, 17605.0, None),
        ("start - 90", 0.0, 90.0, None),
        ("1:05:35 - end", 3935.0, None, None),
        ("1:05:35 - End podsumowanie", 3935.0, None, "podsumowanie"),
        ("1:05:35\tkoniec", 3935.0, None, None),
        ("start - end całość", 0.0, None, "całość"),
        ("(start - 04:53:25) wywiad", 0.0, 17605.0, "wywiad"),
    ],
)
def test_start_and_end_stand_for_the_ends_of_the_recording(line, start, end, label):
    parsed, warning = parse_range_line(line)
    assert warning is None
    assert (parsed.start_seconds, parsed.end_seconds, parsed.is_to_end, parsed.label) == (start, end, end is None, label)


@pytest.mark.parametrize(
    "line",
    [
        "od 12:30:00 do 13:15:00",
        "od 12:30:00 - 13:15:00",
        "12:30:00 do 13:15:00",
        "rozmowa od 12:30:00 do 13:15:00",
        "from 12:30:00 to 13:15:00",
        "From: 12:30:00 - 13:15:00",
        "12:30:00 to 13:15:00",
        "12:30:00 do końca",
        "12:30:00 to end",
        "od start - 13:15:00",
        "restart - 13:15:00",
        "12:30:00 - endgame",
    ],
)
def test_other_words_are_refused_not_guessed(line):
    parsed, warning = parse_range_line(line)
    assert parsed is None
    assert warning.code == RangeWarningCode.UNPARSABLE_LINE


@pytest.mark.parametrize(
    ("line", "label"),
    [
        ("12:30:00 - 13:15:00 od", "od"),
        ("12:30:00 - 13:15:00 list od mamy do taty", "list od mamy do taty"),
        ("od mamy 12:30:00 - 13:15:00", "od mamy"),
        ("Kod 12:30:00 - 13:15:00", "Kod"),
        ("Start - 12:30:00 - 13:15:00", "Start"),
        ("12:30:00 - 13:15:00 end", "end"),
    ],
)
def test_the_same_words_in_a_title_stay(line, label):
    parsed, warning = parse_range_line(line)
    assert warning is None
    assert (parsed.start_seconds, parsed.end_seconds, parsed.label) == (45000.0, 47700.0, label)


def test_a_time_next_to_the_word_start_is_not_lost():
    parsed, warning = parse_range_line("start - 00:10:00 - 00:20:00 - 00:30:00")
    assert parsed is None
    assert warning.code == RangeWarningCode.AMBIGUOUS_LINE


@pytest.mark.parametrize(("language", "words"), [("en", "from and to"), ("pl", "od i do")])
def test_the_window_says_how_to_write_a_range_and_its_examples_work(language, words):
    set_application_language(language)
    dialog = PasteRangesDialog(source_path=Path("src.wav"), total_duration=36000.0, template="auto", target_ext="wav")
    explanation = dialog.lbl_help.text()
    assert words in explanation
    for text in ("\n".join(explanation.splitlines()[-3:]), dialog.txt_ranges_input.placeholderText()):
        dialog.txt_ranges_input.setPlainText(text)
        QCoreApplication.processEvents()
        assert [(r.start_seconds, r.end_seconds) for r in dialog.parsed_ranges] == [(60.0, 150.0), (0.0, 17605.0), (3935.0, None)]
        assert all(r.label for r in dialog.parsed_ranges)

    dialog.txt_ranges_input.setPlainText("od 00:01:00 do 00:02:00")
    QCoreApplication.processEvents()
    assert "00:10:00 - 00:20:00" in dialog.table_preview.item(0, 6).toolTip()
    assert not dialog.btn_cut_now.isEnabled()


def test_the_start_field_of_the_cut_tab_takes_start(tmp_path):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path))
    view.txt_start_time.setText("start")
    view.txt_end_time.setText("00:01:00")
    assert "Invalid" not in view.lbl_range_validation.text()
    current = view._get_current_time_range()
    assert (current.start_seconds, current.end_seconds) == (0.0, 60.0)
