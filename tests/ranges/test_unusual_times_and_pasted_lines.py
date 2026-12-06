"""Times over 100 hours, values that are not times, and unusual pasted lines."""

from __future__ import annotations

import pytest

from stitchcut.core.time_utils import (
    format_seconds_for_filename,
    format_seconds_to_time,
    parse_range_line,
    parse_range_list,
    parse_time_to_seconds,
)


class TestLongAndUnusualTimes:
    """Timestamps >100h, commas as decimal points, and rejection of non-finite values."""

    def test_hours_greater_than_100_parsed_and_formatted(self) -> None:
        """Durations exceeding 100 hours must be parsed without error or overflow."""
        # 105 hours, 12 minutes, 34 seconds, 500 ms
        seconds = parse_time_to_seconds("105:12:34.500")
        expected_sec = 105 * 3600 + 12 * 60 + 34.5
        assert seconds == pytest.approx(expected_sec)

        # Format back to time
        formatted = format_seconds_to_time(seconds, include_ms=True)
        assert formatted == "105:12:34.500"

        # Format for filename
        fname_token = format_seconds_for_filename(seconds)
        assert fname_token == "105h12m34.500s"


    @pytest.mark.parametrize("bad_val", ["nan", "NaN", "inf", "-inf", "+inf", "1e309", "-1e309"])
    def test_reject_non_finite_and_infinite_timestamps(self, bad_val: str) -> None:
        """Non-finite floats (NaN, inf) must be strictly rejected with ValueError to protect FFmpeg command line."""
        with pytest.raises(ValueError):
            parse_time_to_seconds(bad_val)

    def test_reject_out_of_bounds_time_components(self) -> None:
        """Minutes or seconds >= 60 must raise ValueError."""
        with pytest.raises(ValueError):
            parse_time_to_seconds("00:60:00")
        with pytest.raises(ValueError):
            parse_time_to_seconds("00:00:60")
        with pytest.raises(ValueError):
            parse_time_to_seconds("105:99:99")

    def test_reject_negative_time_components(self) -> None:
        """Negative timestamps must be rejected."""
        with pytest.raises(ValueError):
            parse_time_to_seconds("-01:00:00")
        with pytest.raises(ValueError):
            parse_time_to_seconds("-5.0")


class TestPastedRangesParsing:
    """Range list parsing with unusual formats, EOF tokens, labels, and overlaps."""

    def test_natural_polish_do_konca_syntax(self) -> None:
        """A range to the end in Polish: '16:06:29 - koniec Podsumowanie' or '105:00:04 do końca Podsumowanie'."""
        parsed, warn = parse_range_line("105:00:04 do końca Podsumowanie")
        assert warn is None
        assert parsed is not None
        assert parsed.is_to_end is True
        assert parsed.label == "Podsumowanie"
        assert parsed.start_seconds == 378004.0


    def test_dash_variants_and_tabs(self) -> None:
        """Separators: en-dash (–), em-dash (—), standard hyphen (-), tab (\t), 'do', 'to'."""
        lines = [
            "00:01:00 – 00:02:00 EnDash",
            "00:02:00 — 00:03:00 EmDash",
            "00:03:00\t00:04:00\tTabSeparated",
            "00:04:00 to 00:05:00 EnglishTo",
            "00:05:00 do 00:06:00 PolishDo",
        ]
        text = "\n".join(lines)
        ranges, warnings = parse_range_list(text)
        assert len(ranges) == 5
        assert len(warnings) == 0

    def test_label_before_and_after_range_with_pipes(self) -> None:
        """Labels before range, after range, or separated by pipes."""
        line = "Część 1: Rozmowa | 00:10:00 - 00:20:00 | Podsumowanie wątku"
        parsed, warn = parse_range_line(line)
        assert warn is None
        assert parsed is not None
        assert "Część 1: Rozmowa" in (parsed.label or "")
        assert "Podsumowanie wątku" in (parsed.label or "")
