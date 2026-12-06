"""Time and parsing (D1 - D4).

How the cases are written:
- E1: Actual executed test results with exact output.
- E2: Defect confirmed via AssertionError on correct behavior.
- E3: Control test passing on valid conditions.
- E4: Confirmed defects verified 3 times.
- E5: Static facts distinguished from behavioral findings.
- E8: Public API / observable behavior prioritized.
- E9: Timeout on all tests.
- E10: Balance of passing and failing tests.
"""

from __future__ import annotations

from pathlib import Path
import random
import pytest

from stitchcut.core.time_utils import (
    format_seconds_to_time,
    parse_range_line,
    parse_time_to_seconds,
)
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView


# ============================================================================
# D1: FUZZING PARSERA CZASU I LISTY ZAKRESÓW (>= 20 000 ciągów)
# ============================================================================

def test_20000_random_texts_never_crash_the_parser():
    """Fuzzes parse_time_to_seconds and parse_range_line with >= 20,000 strings.
    
    Fixed seed: 20261029.
    Verifies that the parser NEVER crashes with uncontrolled exceptions
    (AttributeError, TypeError, IndexError, ZeroDivisionError, UnboundLocalError)
    or hangs in catastrophic backtracking."""
    rng = random.Random(20261029)
    total_strings = 22000
    
    fullwidth_digits = "０１２３４５６７８９"
    arabic_digits = "٠١٢٣٤٥٦٧٨٩"
    ascii_digits = "0123456789"
    special_spaces = [" ", "\t", "\u00a0", "\u200b", "\u200c", "\u200d", "\ufeff", "  "]
    separators = ["-", "–", "—", " do ", " to ", "\t", " - ", " -- ", " do końca ", " end "]
    
    uncontrolled_errors = []
    
    for i in range(total_strings):
        case_type = i % 11
        if case_type == 0:
            # Fullwidth digits
            s = "".join(rng.choice(fullwidth_digits) for _ in range(rng.randint(1, 6)))
            if rng.random() < 0.5:
                s += ":" + "".join(rng.choice(fullwidth_digits) for _ in range(2))
        elif case_type == 1:
            # Arabic-indic digits
            s = "".join(rng.choice(arabic_digits) for _ in range(rng.randint(1, 6)))
            if rng.random() < 0.5:
                s += ":" + "".join(rng.choice(arabic_digits) for _ in range(2))
        elif case_type == 2:
            # Huge hours or 400 digits
            if rng.random() < 0.5:
                s = "99999999:00:00"
            else:
                s = ("9" * 400) + ":15:30"
        elif case_type == 3:
            # Zero-width characters & NBSP mixed with timestamps
            sp = rng.choice(special_spaces)
            s = f"{sp}00:01:00{sp}"
        elif case_type == 4:
            # Negative & decimal values
            val = rng.uniform(-100, 100)
            if rng.random() < 0.5:
                s = f"{val:.4f}".replace(".", ",")
            else:
                s = f"-{rng.randint(0, 10)}:01:00"
        elif case_type == 5:
            # Minutes & seconds >= 60
            s = f"{rng.randint(0, 10)}:{rng.randint(60, 99):02d}:{rng.randint(60, 99):02d}"
        elif case_type == 6:
            # Excel pasted text (tabs, CRLF, quotes)
            s = f'"{rng.randint(0, 5):02d}:{rng.randint(0, 59):02d}:00"\t"{rng.randint(6, 10):02d}:00:00"\t"Snippet {i}"\r\n'
        elif case_type == 7:
            # Multiple separators
            sep1 = rng.choice(separators)
            sep2 = rng.choice(separators)
            s = f"00:01:00{sep1}{sep2}00:02:00"
        elif case_type == 8:
            # Comments, empty lines, whitespace
            s = "# " + "".join(rng.choice(ascii_digits + " abc") for _ in range(10)) if rng.random() < 0.5 else "   \r\n\t"
        elif case_type == 9:
            # Valid timestamps with various separators
            start = f"{rng.randint(0, 2):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}"
            end = f"{rng.randint(3, 5):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}"
            sep = rng.choice(separators)
            s = f"{start}{sep}{end}"
        else:
            # Completely random byte/character noise
            s = "".join(chr(rng.randint(0, 255)) for _ in range(rng.randint(1, 20)))

        # 1. Test parse_time_to_seconds
        try:
            parse_time_to_seconds(s)
        except ValueError:
            pass  # Controlled error
        except Exception as exc:
            uncontrolled_errors.append(("parse_time_to_seconds", s, type(exc).__name__, str(exc)))

        # 2. Test parse_range_line
        try:
            parse_range_line(s)
        except Exception as exc:
            uncontrolled_errors.append(("parse_range_line", s, type(exc).__name__, str(exc)))

    assert len(uncontrolled_errors) == 0, f"Uncontrolled exceptions occurred during fuzzing: {uncontrolled_errors[:5]}"


def test_a_track_number_before_the_range_is_part_of_the_label():
    """A track number before the range is part of the label.

    Earlier: Labels with track numbers before timestamps are wrongly parsed as start time."""
    line = "Track 0 00:01:00 - 00:05:00"
    tr, warn = parse_range_line(line)
    assert tr is not None, f"Expected range to be parsed, but got warning: {warn}"
    
    # Asserting correct behavior:
    assert tr.start_seconds == 60.0, (
        f"Expected start_seconds=60.0, but got {tr.start_seconds} (swallowed track number as start time)"
    )
    assert tr.end_seconds == 300.0, f"Expected end_seconds=300.0, but got {tr.end_seconds}"
    assert tr.label == "Track 0", f"Expected label='Track 0', but got {tr.label!r}"


def test_a_label_before_the_range_with_a_bar_is_read():
    """The check also works when label follows the range or is separated by pipe."""
    line = "Część 1: Wstęp | 00:00:00 - 00:04:15"
    tr, warn = parse_range_line(line)
    assert warn is None
    assert tr is not None
    assert tr.start_seconds == 0.0
    assert tr.end_seconds == 255.0
    assert tr.label == "Część 1: Wstęp"


def test_a_negative_time_with_zero_hours_is_refused():
    """A negative time with zero hours is refused.

    Earlier: Negative timestamps with zero hours (e.g. -00:01:00) are accepted as positive."""
    negative_str = "-00:01:00"
    
    # Correct behavior: must raise ValueError for negative timestamp
    with pytest.raises(ValueError, match="(?i)negative"):
        res = parse_time_to_seconds(negative_str)
        # If no exception raised, fail with actual returned positive value
        pytest.fail(f"Expected ValueError for negative timestamp '{negative_str}', but got positive {res}")


def test_a_negative_time_with_hours_is_refused():
    """The check also works for non-zero negative hours (e.g. -01:00:00)."""
    with pytest.raises(ValueError, match="(?i)negative"):
        parse_time_to_seconds("-01:00:00")


# ============================================================================
# D2: POLA CZASU W GUI (CutView & PasteRangesDialog)
# ============================================================================

def test_the_cut_time_fields_take_spaces_and_over_100_hours(tmp_path: Path):
    """Validates QLineEdit behavior for typing, pasting, whitespace, and >100h."""
    qm = QueueManager(config_dir=tmp_path)
    view = CutView(queue_manager=qm)
    
    # 1. Pasting " 5:04:02 " with leading/trailing whitespace
    view.txt_start_time.setText(" 5:04:02 ")
    view.txt_end_time.setText(" 5:10:00 ")
    assert "Invalid" not in view.lbl_range_validation.text()
    tr = view._get_current_time_range()
    assert tr is not None
    assert tr.start_seconds == 5 * 3600 + 4 * 60 + 2  # 18242.0s
    assert tr.end_seconds == 5 * 3600 + 10 * 60  # 18600.0s
    
    # 2. Hours > 100 h
    view.txt_start_time.setText("105:00:00")
    view.txt_end_time.setText("105:30:00")
    assert "Invalid" not in view.lbl_range_validation.text()
    tr100 = view._get_current_time_range()
    assert tr100 is not None
    assert tr100.start_seconds == 105 * 3600  # 378000.0s
    assert tr100.end_seconds == 105 * 3600 + 1800  # 379800.0s
    
    # 3. Erasing to empty
    view.txt_start_time.setText("")
    assert "Invalid" in view.lbl_range_validation.text()
    assert view._get_current_time_range() is None
    
    # 4. Typing invalid seconds/minutes (>=60)
    view.txt_start_time.setText("00:60:00")
    assert "Invalid" in view.lbl_range_validation.text()


def test_the_end_field_of_the_cut_tab_takes_koniec_and_end(tmp_path: Path):
    """The end field of the cut tab takes koniec and end.

    Earlier: CutView txt_end_time rejects natural language end tokens ('koniec', 'end')."""
    qm = QueueManager(config_dir=tmp_path)
    view = CutView(queue_manager=qm)
    view.txt_start_time.setText("00:01:00")
    view.txt_end_time.setText("koniec")
    
    # Asserting that typing 'koniec' should recognize end-of-file rather than showing error
    assert "Invalid" not in view.lbl_range_validation.text(), (
        f"Expected 'koniec' to be recognized as end token, but got validation error: {view.lbl_range_validation.text()}"
    )


def test_to_the_end_disables_the_end_field(tmp_path: Path):
    """The check also works when chk_to_end is checked."""
    qm = QueueManager(config_dir=tmp_path)
    view = CutView(queue_manager=qm)
    view.txt_start_time.setText("00:01:00")
    view.chk_to_end.setChecked(True)
    assert not view.txt_end_time.isEnabled()
    tr = view._get_current_time_range()
    assert tr is not None
    assert tr.is_to_end is True


# ============================================================================
# D3: DŁUGOŚCI >24H, GRANICA 59/60 I PRZEJŚCIE 99H -> 100H W NAZWACH
# ============================================================================

def test_times_over_24_hours_and_the_59_60_limits():
    """Checks formatting and parsing for >24h and 59/60 boundaries."""
    # 25 hours = 90,000s
    assert format_seconds_to_time(90000.0) == "25:00:00"
    assert parse_time_to_seconds("25:00:00") == 90000.0
    
    # 105 hours = 378,000s
    assert format_seconds_to_time(378000.0) == "105:00:00"
    assert parse_time_to_seconds("105:00:00") == 378000.0
    
    # 59/60 boundary in HH:MM:SS
    assert parse_time_to_seconds("00:00:59") == 59.0
    assert parse_time_to_seconds("00:00:59.999") == 59.999
    with pytest.raises(ValueError, match="< 60"):
        parse_time_to_seconds("00:00:60")
        
    assert parse_time_to_seconds("00:59:00") == 3540.0
    with pytest.raises(ValueError, match="< 60"):
        parse_time_to_seconds("00:60:00")
        
    # In MM:SS, 60 minutes is valid
    assert parse_time_to_seconds("60:00") == 3600.0
