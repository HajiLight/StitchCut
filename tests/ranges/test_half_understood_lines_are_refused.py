"""A line read only in part is marked as wrong, instead of being cut at times nobody meant."""

from __future__ import annotations

import pytest

from stitchcut.core.models import RangeWarningCode
from stitchcut.core.time_utils import parse_range_line


@pytest.mark.parametrize(
    "line",
    [
        # a word of "from ... to ..." next to the range would become its label
        "do 00:10 - 00:20",
        "to 00:10 - 00:20 Intro",
        "do: 00:10 - 00:20",
        "od - 00:10 - 00:20",
        "od (00:10 - 00:20)",
        "od godz. 00:10 - 00:20",
        "00:10 - 00:20 do końca",
        "00:10 - 00:20 to the end",
        "00:10 - 00:20 (do końca)",
        "od ok. 00:10 - 00:20",
        "01. do 00:10 - 00:20",
        # "start" of a title, and a number that is no time
        "Start - 5 pytań do gościa",
        "Pre-start - 00:00:07",
        # minutes and hours would be cut as seconds
        "10 - 20 min",
        "10 - 20 minut rozmowy",
        "1 - 2 godziny",
        "10 - 20 (min)",
        "10 - 20 m",
        "w minutach 10 - 20",
        # "1.10.20" is no number of seconds; 1 - 1.1 s was cut
        "1 - 1.10.20",
        "00:10 - 00:20.5.1",
        "00:10: - 00:20",
    ],
)
def test_the_line_is_refused(line):
    parsed, warning = parse_range_line(line)
    assert parsed is None
    assert warning.code in (RangeWarningCode.UNPARSABLE_LINE, RangeWarningCode.AMBIGUOUS_LINE)


@pytest.mark.parametrize(
    ("line", "start", "end", "label"),
    [
        ("00:10 - 00:20 od nowa", 10.0, 20.0, "od nowa"),
        ("00:10 - 00:20 to jest ważne", 10.0, 20.0, "to jest ważne"),
        ("00:10 - 00:20 do domu", 10.0, 20.0, "do domu"),
        ("Rozmowa od serca 00:10 - 00:20", 10.0, 20.0, "Rozmowa od serca"),
        ("Radio 00:10 - 00:20", 10.0, 20.0, "Radio"),
        ("00:10 - 00:20 10 min ciszy", 10.0, 20.0, "10 min ciszy"),
        ("10 - 20 minimalizm", 10.0, 20.0, "minimalizm"),
        ("10 - 20,5 s", 10.0, 20.5, "s"),
        ("start - 00:05 5 pytań", 0.0, 5.0, "5 pytań"),
        ("(start - 90)", 0.0, 90.0, None),
        ("How to - 00:10 - 00:20", 10.0, 20.0, "How to"),
        ("To do: 00:10 - 00:20", 10.0, 20.0, "To do"),
        ("00:10 - 00:20 do końca świata", 10.0, 20.0, "do końca świata"),
        ("00:10 - 00:20 To end the war", 10.0, 20.0, "To end the war"),
        ("10 - 20 M. Kowalski", 10.0, 20.0, "M. Kowalski"),
        ("10 - 20 Minuta ciszy", 10.0, 20.0, "Minuta ciszy"),
        # a colon before the title
        ("00:10 - 00:20: Wstęp", 10.0, 20.0, "Wstęp"),
        ("00:00:10 - 00:00:20.5: Wstęp", 10.0, 20.5, "Wstęp"),
        ("start - 00:20: Wstęp", 0.0, 20.0, "Wstęp"),
        ("10 - 20: Wstęp", 10.0, 20.0, "Wstęp"),
        ("00:10 - 00:20:", 10.0, 20.0, None),
        ("Odcinek 5: 00:10 - 00:20", 10.0, 20.0, "Odcinek 5"),
        ("5: 10 - 20", 10.0, 20.0, "5"),
        # no spaces at the dash
        ("1:05:35-end", 3935.0, None, None),
        ("1:05:35–koniec Outro", 3935.0, None, "Outro"),
        ("10-end", 10.0, None, None),
        ("start-end", 0.0, None, None),
        ("start-00:10", 0.0, 10.0, None),
    ],
)
def test_titles_with_similar_words_stay(line, start, end, label):
    parsed, warning = parse_range_line(line)
    assert warning is None
    assert (parsed.start_seconds, parsed.end_seconds, parsed.label) == (start, end, label)


@pytest.mark.parametrize(
    ("line", "label"),
    [
        ("00:10 - 00:20: Wstęp", "Wstęp"),
        ("10 - 20: Wstęp", "Wstęp"),
        ("start - 00:20: Wstęp", "Wstęp"),
        ("00:10 - 00:20 Mecz 3-2: gole", "Mecz 3-2: gole"),
        ("00:10 - 00:20: Mecz 3-2: gole", "Mecz 3-2: gole"),
        ("00:10 - 00:20 2020-12-15: spotkanie", "2020-12-15: spotkanie"),
        ("Mecz 3-2: gole 00:10 - 00:20", "Mecz 3-2: gole"),
    ],
)
def test_only_the_colon_right_after_the_range_is_taken_away(line, label):
    parsed, warning = parse_range_line(line)
    assert warning is None
    assert (parsed.end_seconds, parsed.label) == (20.0, label)


@pytest.mark.parametrize("line", ["Rozdział 1-2: wstęp", "Odcinki 10-12: finał", "Lata 1914-1918: wojna"])
def test_a_title_with_numbers_and_a_colon_is_not_a_range(line):
    assert parse_range_line(line)[0] is None
