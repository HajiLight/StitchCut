"""A minus in front of a time is a negative time, not a label: tested through the window."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog


def _dialog(text: str) -> PasteRangesDialog:
    dialog = PasteRangesDialog(source_path=Path("src.wav"), total_duration=600.0, template="auto", target_ext="wav")
    dialog.txt_ranges_input.setPlainText(text)
    QCoreApplication.processEvents()
    return dialog


@pytest.mark.parametrize(
    "line",
    [
        "-5 - 10",
        "-00:05 - 00:10",
        "-00:05 to 00:10",
        "-00:05 do końca",
        "−5 - 10",
        "5 - -10",
        "00:05 - -00:10",
        "00:05 to -00:10",
        "Intro -00:05 - 00:10",
    ],
)
def test_negative_time_is_reported_and_gives_no_range(line):
    set_application_language("en")
    dialog = _dialog(line)
    assert dialog.parsed_ranges == []
    assert dialog.table_preview.rowCount() == 1
    assert dialog.table_preview.item(0, 6).text() == "Negative time"
    assert not dialog.btn_cut_now.isEnabled()


def test_negative_time_warning_in_polish():
    set_application_language("pl")
    assert _dialog("-5 - 10").table_preview.item(0, 6).text() == "Ujemny czas"


@pytest.mark.parametrize(
    ("line", "start", "end", "label"),
    [
        ("5-10", 5.0, 10.0, None),
        ("00:05-00:10", 5.0, 10.0, None),
        ("Intro - 00:05 - 00:10", 5.0, 10.0, "Intro"),
        ("- 00:05 - 00:10 Lista", 5.0, 10.0, "Lista"),
        ("Intro-00:05 - 00:10", 5.0, 10.0, "Intro"),
        ("00:05 - 00:10 -5 dB", 5.0, 10.0, "-5 dB"),
    ],
)
def test_ordinary_separators_and_labels_stay_as_they_were(line, start, end, label):
    dialog = _dialog(line)
    assert len(dialog.parsed_ranges) == 1, dialog.table_preview.item(0, 6).text()
    time_range = dialog.parsed_ranges[0]
    assert (time_range.start_seconds, time_range.end_seconds) == (start, end)
    if label == "-5 dB":
        assert "5 dB" in (time_range.label or "")
    else:
        assert time_range.label == label
