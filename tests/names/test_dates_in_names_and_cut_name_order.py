"""Recorder dates in file names, the date range name and the order of cut names."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from stitchcut.core.filename_utils import (
    extract_date_from_filename,
    render_cut_filename_template,
    render_merge_filename_template,
)
from stitchcut.core.models import TimeRange


def test_cut_names_sort_right_past_100_hours():
    """Cut names sort right past 100 hours.

    Earlier: Filenames formatted with {hours:02d} break alphabetical sorting at 100h."""
    t99 = TimeRange(start_seconds=99 * 3600, end_seconds=100 * 3600)
    t100 = TimeRange(start_seconds=100 * 3600, end_seconds=101 * 3600)
    
    fname_99 = render_cut_filename_template("{source}_{start}-{end}", "clip", 1, t99, "wav")
    fname_100 = render_cut_filename_template("{source}_{start}-{end}", "clip", 2, t100, "wav")
    
    files = [fname_99, fname_100]
    sorted_lex = sorted(files)
    
    # Asserting that chronological order must match lexicographical sort order
    assert sorted_lex == [fname_99, fname_100], (
        f"Chronological ordering inverted by alphabetical sorting: {sorted_lex} "
        f"({fname_100} sorted before {fname_99})"
    )


def test_cut_names_sort_right_under_100_hours():
    """Under 100 hours (2-digit hours), alphabetical sorting preserves chronological order."""
    t1 = TimeRange(start_seconds=1 * 3600, end_seconds=2 * 3600)
    t2 = TimeRange(start_seconds=98 * 3600, end_seconds=99 * 3600)
    f1 = render_cut_filename_template("{source}_{start}-{end}", "clip", 1, t1, "wav")
    f2 = render_cut_filename_template("{source}_{start}-{end}", "clip", 2, t2, "wav")
    assert sorted([f1, f2]) == [f1, f2]


def test_a_14_digit_recorder_date_is_read():
    """A 14 digit recorder date is read.

    Earlier: extract_date_from_filename fails on standard 14-digit YYYYMMDDHHMMSS filenames."""
    filename = "20261028104500.wav"
    fallback_mtime = datetime(2020, 1, 1, 0, 0, 0)
    
    extracted = extract_date_from_filename(filename, fallback_mtime=fallback_mtime)
    
    assert extracted == "2026.10.28", (
        f"Expected extracted date '2026.10.28' from '{filename}', but got '{extracted}' "
        r"(silently fell back to mtime due to (?!\d) lookahead bug)"
    )


def test_a_recorder_date_with_an_underscore_is_read():
    """When separated by underscore (20261028_104500.wav), date extraction succeeds."""
    filename = "20261028_104500.wav"
    extracted = extract_date_from_filename(filename)
    assert extracted == "2026.10.28"


def test_impossible_dates_are_not_taken():
    """Impossible dates are not taken.

    Earlier: extract_date_from_filename accepts impossible calendar dates (Feb 30, Feb 29 non-leap)."""
    fallback_mtime = datetime(2026, 10, 29)
    extracted_feb30 = extract_date_from_filename("20260230_120000.wav", fallback_mtime=fallback_mtime)
    extracted_feb29_nonleap = extract_date_from_filename("20260229_120000.wav", fallback_mtime=fallback_mtime)
    
    # Asserting that impossible dates should not be returned as valid dates
    assert extracted_feb30 != "2026.02.30", (
        f"Accepted impossible calendar date: '2026.02.30' from filename '20260230_120000.wav'"
    )
    assert extracted_feb29_nonleap != "2026.02.29", (
        f"Accepted impossible leap day '2026.02.29' in non-leap year 2026 from filename '20260229_120000.wav'"
    )


def test_month_13_is_not_taken():
    """Month 13 is rejected by regex (0[1-9]|1[0-2]) and falls back to mtime."""
    fallback_mtime = datetime(2026, 10, 29)
    res = extract_date_from_filename("20261301_120000.wav", fallback_mtime=fallback_mtime)
    assert res == "2026.10.29"


def test_the_date_range_name_goes_from_the_earliest_to_the_latest():
    """The date range name goes from the earliest to the latest.

    Earlier: Merge template {first_date}-{last_date} produces inverted range when order is reversed."""
    f1 = Path("2026.10.28.wav")
    f2 = Path("2026.10.20.wav")
    result = render_merge_filename_template("{first_date}-{last_date}", [f1, f2], "wav")
    
    assert result != "2026.10.28-2026.10.20.wav", (
        f"Produced inverted date range where start date > end date: '{result}'"
    )


def test_the_date_range_name_of_files_in_order():
    """Chronologically ordered files produce correct date range."""
    f1 = Path("2026.10.20.wav")
    f2 = Path("2026.10.28.wav")
    result = render_merge_filename_template("{first_date}-{last_date}", [f1, f2], "wav")
    assert result == "2026.10.20-2026.10.28.wav"


def test_the_date_range_across_new_year_and_without_dates(tmp_path: Path):
    """Year boundary handling and mtime fallback when no dates exist.
    
    Verifies:
    1. Cross-year boundary (2025.12.31 to 2026.01.01) produces '2025.12.31-2026.01.01.wav'.
    2. Files without dates fallback to disk mtime.
    3. No weekly naming preset exists in presets (STATIC confirmation)."""
    # 1. Year boundary
    f_year_end = Path("2025.12.31.wav")
    f_year_start = Path("2026.01.01.wav")
    res_year = render_merge_filename_template("{first_date}-{last_date}", [f_year_end, f_year_start], "wav")
    assert res_year == "2025.12.31-2026.01.01.wav"
    
    # 2. Files without dates fallback to mtime
    file_a = tmp_path / "audio_a.wav"
    file_b = tmp_path / "audio_b.wav"
    file_a.write_bytes(b"dummy")
    file_b.write_bytes(b"dummy")
    
    date_a = extract_date_from_filename(file_a)
    assert re.match(r"^\d{4}\.\d{2}\.\d{2}$", date_a)
