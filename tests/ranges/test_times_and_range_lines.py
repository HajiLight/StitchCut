"""Unit tests for time parsing, formatting, and range extraction."""

import pytest
from stitchcut.core.time_utils import (
    detect_range_overlaps,
    format_seconds_for_filename,
    format_seconds_to_time,
    parse_range_line,
    parse_range_list,
    parse_time_to_seconds,
)
from stitchcut.core.models import TimeRange


class TestTimeParsing:
    def test_standard_hh_mm_ss(self):
        assert parse_time_to_seconds("00:05:10") == 310.0
        assert parse_time_to_seconds("01:12:00") == 4320.0
        assert parse_time_to_seconds("5:04:02") == 18242.0

    def test_large_hours_above_24_and_99(self):
        # >24 hours
        assert parse_time_to_seconds("28:15:00") == 101700.0
        # >99 hours
        assert parse_time_to_seconds("105:00:00") == 378000.0

    def test_fractional_seconds_dot_and_comma(self):
        assert parse_time_to_seconds("105:00:00.500") == 378000.5
        assert parse_time_to_seconds("01:12:00,500") == 4320.5
        assert parse_time_to_seconds("00:00:01.25") == 1.25

    def test_mm_ss_and_ss_format(self):
        assert parse_time_to_seconds("05:10") == 310.0
        assert parse_time_to_seconds("45.5") == 45.5

    def test_invalid_formats_raise_value_error(self):
        with pytest.raises(ValueError, match="Seconds component must be < 60"):
            parse_time_to_seconds("00:05:65")

        with pytest.raises(ValueError, match="Minutes component must be < 60"):
            parse_time_to_seconds("00:75:10")

        with pytest.raises(ValueError, match="Empty time"):
            parse_time_to_seconds("")

        with pytest.raises(ValueError, match="Invalid timestamp"):
            parse_time_to_seconds("01:02:03:04")


class TestTimeFormatting:
    def test_format_seconds_to_time(self):
        assert format_seconds_to_time(310.0) == "00:05:10"
        assert format_seconds_to_time(378000.0) == "105:00:00"
        assert format_seconds_to_time(378000.5, include_ms=True) == "105:00:00.500"
        assert format_seconds_to_time(4320.5, include_ms=True) == "01:12:00.500"

    def test_format_seconds_for_filename(self):
        assert format_seconds_for_filename(3842.0) == "01h04m02s"
        assert format_seconds_for_filename(378000.0) == "105h00m00s"
        assert format_seconds_for_filename(None, is_to_end=True) == "end"
        assert format_seconds_for_filename(3842.0, is_to_end=True) == "end"


class TestRangeParsing:
    def test_clean_time_range(self):
        tr, warn = parse_range_line("00:05:10 - 00:08:20")
        assert warn is None
        assert tr is not None
        assert tr.start_seconds == 310.0
        assert tr.end_seconds == 500.0
        assert tr.is_to_end is False
        assert tr.label is None

    def test_label_after_range_with_do_separator(self):
        tr, warn = parse_range_line("01:12:00 do 01:15:30 Wywiad z gościem")
        assert warn is None
        assert tr is not None
        assert tr.start_seconds == 4320.0
        assert tr.end_seconds == 4530.0
        assert tr.label == "Wywiad z gościem"

    def test_label_before_range_with_pipe(self):
        tr, warn = parse_range_line("Część 1: Wstęp | 00:00:00 - 00:04:15")
        assert warn is None
        assert tr is not None
        assert tr.start_seconds == 0.0
        assert tr.end_seconds == 255.0
        assert tr.label == "Część 1: Wstęp"

    def test_end_token_with_label_after(self):
        tr, warn = parse_range_line("16:06:29 - koniec Podsumowanie")
        assert warn is None
        assert tr is not None
        assert tr.start_seconds == 57989.0
        assert tr.end_seconds is None
        assert tr.is_to_end is True
        assert tr.label == "Podsumowanie"

    def test_end_tokens_variants(self):
        for token in ["do końca", "do konca", "end", "to end", "eof"]:
            line = f"01:00:00 to {token}"
            tr, warn = parse_range_line(line)
            assert warn is None, f"Failed for token {token}"
            assert tr is not None
            assert tr.start_seconds == 3600.0
            assert tr.is_to_end is True

    def test_tab_separator(self):
        tr, warn = parse_range_line("00:01:00\t00:02:00\tRozdział 2")
        assert warn is None
        assert tr is not None
        assert tr.start_seconds == 60.0
        assert tr.end_seconds == 120.0
        assert tr.label == "Rozdział 2"

    def test_invalid_inverted_range(self):
        tr, warn = parse_range_line("00:10:00 - 00:05:00")
        assert tr is None
        assert "before or equal to start time" in warn

    def test_parse_range_list_multiple_lines_and_comments(self):
        text = """
        # Komentarz
        00:05:10 - 00:08:20
        01:12:00 do 01:15:30 Wywiad z gościem

        Część 1: Wstęp | 00:00:00 - 00:04:15
        16:06:29 - koniec Podsumowanie
        """
        ranges, warnings = parse_range_list(text)
        assert len(ranges) == 4
        # Range 3 (00:00:00-00:04:15) and Range 1 (00:05:10-00:08:20) don't overlap,
        # but let's check overlaps detection
        assert len(ranges) == 4

    def test_detect_overlaps(self):
        r1 = TimeRange(start_seconds=10.0, end_seconds=30.0, label="Clip 1")
        r2 = TimeRange(start_seconds=25.0, end_seconds=40.0, label="Clip 2")
        warnings = detect_range_overlaps([r1, r2])
        assert len(warnings) == 1
        assert "Overlapping ranges detected" in warnings[0]

    def test_duration_boundary_warning(self):
        tr, warn = parse_range_line("00:01:00 - 00:02:00", total_duration=90.0)
        assert tr is not None
        assert warn is not None
        assert "exceeds file duration" in warn
