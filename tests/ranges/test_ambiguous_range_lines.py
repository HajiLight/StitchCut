"""Range parser must never return a silently wrong range.

Numbers that belong to a label ("Odcinek 2", "Rok 2024 - 2025") must not be taken
as times, words that merely start with an end token ("endgame") must not mean
"to the end", and a line that can be read in more than one way must produce a
warning instead of a guess.
"""

from __future__ import annotations

import pytest

from stitchcut.core.models import RangeWarningCode
from stitchcut.core.time_utils import parse_range_line, parse_range_list


def test_episode_number_before_range_is_label():
    tr, warn = parse_range_line("Odcinek 2 - 00:05:10 - 00:08:20")
    assert warn is None, warn
    assert tr is not None
    assert (tr.start_seconds, tr.end_seconds) == (310.0, 500.0)
    assert tr.is_to_end is False
    assert tr.label == "Odcinek 2"


def test_word_starting_with_end_is_not_end_token():
    tr, warn = parse_range_line("00:00:10 - endgame intro")
    assert tr is None, f"silently parsed as {tr}"
    assert warn is not None


def test_year_range_in_label_is_not_time_range():
    tr, warn = parse_range_line("Rok 2024 - 2025 00:01:00 - 00:02:00")
    assert warn is None, warn
    assert tr is not None
    assert (tr.start_seconds, tr.end_seconds) == (60.0, 120.0)
    assert tr.label == "Rok 2024 - 2025"


@pytest.mark.parametrize(
    "line",
    [
        "00:01:00 - 00:02:00 - 00:03:00",       # which two times?
        "00:01:00 - 00:02:00 00:03:00 - 00:04:00",  # two ranges on one line
        "Utwór 3 10 - 20",                       # plain seconds next to a number in the label
        "10 - 20 - 30",
    ],
)
def test_ambiguous_line_gives_warning_not_a_guess(line):
    tr, warn = parse_range_line(line)
    assert tr is None, f"{line!r} silently parsed as {tr}"
    assert warn is not None
    assert warn.code == RangeWarningCode.AMBIGUOUS_LINE


def test_ambiguous_line_is_reported_in_list_with_line_number():
    ranges, warnings = parse_range_list("00:00:01 - 00:00:02 A\n00:01:00 - 00:02:00 - 00:03:00\n")
    assert len(ranges) == 1
    assert [w.line_number for w in warnings if w.code == RangeWarningCode.AMBIGUOUS_LINE] == [2]


@pytest.mark.parametrize(
    "line, expected",
    [
        ("10 - 20", (10.0, 20.0, False)),
        ("10.5 - koniec", (10.5, None, True)),
        ("00:00:10 - end intro", (10.0, None, True)),
        ("Rozdział 12: 00:10:00 - 00:20:00", (600.0, 1200.0, False)),
    ],
)
def test_unambiguous_lines_still_parse(line, expected):
    tr, warn = parse_range_line(line)
    assert warn is None, warn
    assert tr is not None
    assert (tr.start_seconds, tr.end_seconds, tr.is_to_end) == expected
