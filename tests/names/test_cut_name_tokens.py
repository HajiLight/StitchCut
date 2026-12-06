"""Cut names replace each token once and keep no invisible characters.

A source named "film{index}.wav" came out as "film03_03.wav": the value of {source} was read
again as a template.  A label pasted from a file with a byte order mark kept the invisible
U+FEFF at the start of the file name.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stitchcut.core.filename_utils import render_cut_filename_template
from stitchcut.core.models import TimeRange
from stitchcut.core.time_utils import parse_range_list


@pytest.mark.parametrize(
    ("source", "template", "expected"),
    [
        ("film{index}.wav", "{source}_{index}", "film{index}_03.wav"),
        ("{label}.wav", "{source}-{label}", "{label}-Intro.wav"),
        ("a{start}.wav", "{source}_{start}", "a{start}_00h00m01s.wav"),
    ],
)
def test_text_inside_a_value_is_not_read_as_a_token(source, template, expected):
    name = render_cut_filename_template(template, Path(source), 3, TimeRange(1.0, 2.0, label="Intro"), "wav")
    assert name == expected


def test_a_label_with_a_byte_order_mark_gives_a_clean_name():
    name = render_cut_filename_template("{label}_{start}", Path("a.wav"), 1, TimeRange(1.0, 2.0, label="﻿Intro"), "wav")
    assert name == "Intro_00h00m01s.wav"


def test_pasted_text_with_a_byte_order_mark_gives_a_clean_label():
    ranges, warnings = parse_range_list("﻿00:00:01 - 00:00:02 Intro\n00:00:03 - 00:00:04 ​Koniec")
    assert not warnings
    assert [r.label for r in ranges] == ["Intro", "Koniec"]


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (0.5, 1.5, "a_00h00m00.500s-00h00m01.500s.wav"),  # before: 00h00m00s-00h00m02s
        (1.0, 2.5, "a_00h00m01s-00h00m02.500s.wav"),
        (59.9, 61.25, "a_00h00m59.900s-00h01m01.250s.wav"),
        (1.0, 3.0, "a_00h00m01s-00h00m03s.wav"),  # whole seconds as before
    ],
)
def test_a_fraction_of_a_second_is_kept_in_the_name(start, end, expected):
    """The fraction is in the name only when the range has it."""
    assert render_cut_filename_template("{source}_{start}-{end}", Path("a.wav"), 1, TimeRange(start, end), "wav") == expected
