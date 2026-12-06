"""Time parsing, formatting, and time range parsing utilities for StitchCut.

Supports:
- Hours >24h and >99h (e.g. 105:00:00.500)
- Milliseconds (.ms or ,ms)
- Multi-token range parsing with labels before/after time boundaries
- Natural language end-of-file tokens (koniec, do końca, end, to end, eof)
- Range validation and structured warning generation (overlaps, inverted bounds, duration limits)
- Rejection of non-finite/infinite values (NaN, inf)
"""

from __future__ import annotations

from dataclasses import dataclass

import logging
import math
import re
import unicodedata
from typing import Any, Sequence

from stitchcut.core.models import RangeWarningCode, TimeRange

logger = logging.getLogger(__name__)

# Time tokens.  A token never starts or ends inside a word or another number.
# 1) Clock times: HH:MM:SS or MM:SS (with optional .mmm or ,mmm)
CLOCK_PATTERN_STR = r"(?<![\w:.,])\d+(?::\d{1,2})+(?:[.,]\d+)?(?![\w:])"
# 2) Pure seconds (e.g. "10", "20.5")
SECONDS_PATTERN_STR = r"(?<![\w:.,])\d+(?:[.,]\d+)?(?![\w:])"
# Kept for backwards compatibility of imports.
TIME_PATTERN_STR = rf"(?:{CLOCK_PATTERN_STR}|{SECONDS_PATTERN_STR})"

# Recognized end-of-file tokens (including 'końca' / 'konca' when preceded by 'do')
END_TOKENS = (
    "do końca",
    "do konca",
    "końca",
    "konca",
    "koniec",
    "to end",
    "end",
    "eof",
)
# Whole words only: "endgame" or "koniecznie" is a label, not "to the end".
END_TOKENS_PATTERN_STR = (
    r"(?<!\w)(?:"
    + "|".join(re.escape(tok) for tok in sorted(END_TOKENS, key=len, reverse=True))
    + r")(?!\w)"
)

# Separators between start and end of range:
# Can be -, –, —, − (the minus sign, U+2212), tab, 'do', 'to' with optional surrounding whitespace
RANGE_SEP_PATTERN_STR = r"\s*(?:[-–—−]|\bdo\b|\bto\b|\t)\s*"


def _range_regex(time_pattern: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?P<start>{time_pattern})"
        rf"{RANGE_SEP_PATTERN_STR}"
        rf"(?:(?P<end>{time_pattern})|(?P<eof>{END_TOKENS_PATTERN_STR}))",
        re.IGNORECASE,
    )


_MINUS_CHARS = "-–—−"
# A minus written right in front of the end time: "5 - -10", "00:05 to -00:10".
_NEGATIVE_END_REGEX = re.compile(
    rf"(?:[{_MINUS_CHARS}]|\bdo\b|\bto\b|\t)\s*[{_MINUS_CHARS}](?:{CLOCK_PATTERN_STR}|{SECONDS_PATTERN_STR})",
    re.IGNORECASE,
)


def _has_minus_in_front(line: str, position: int) -> bool:
    """True for a minus right in front of the time at ``position``, not attached to a word.

    "Intro-00:05" is a label and "- 00:05" a list bullet, but "-00:05" and "x -00:05" are
    negative times.
    """
    if position == 0 or line[position - 1] not in _MINUS_CHARS:
        return False
    return position == 1 or line[position - 2].isspace()


_CLOCK_REGEX = re.compile(CLOCK_PATTERN_STR)
_SECONDS_REGEX = re.compile(SECONDS_PATTERN_STR)
_CLOCK_RANGE_REGEX = _range_regex(CLOCK_PATTERN_STR)
_SECONDS_RANGE_REGEX = _range_regex(SECONDS_PATTERN_STR)


class RangeWarning(str):
    """String subclass representing a parsing warning while attaching structured error code."""

    code: RangeWarningCode
    line_number: int | None
    params: dict[str, Any]

    def __new__(
        cls,
        message: str,
        code: RangeWarningCode,
        line_number: int | None = None,
        params: dict[str, Any] | None = None,
    ) -> RangeWarning:
        instance = super().__new__(cls, message)
        instance.code = code
        instance.line_number = line_number
        instance.params = params or {}
        return instance


def parse_time_to_seconds(time_str: str) -> float:
    """Parses a timestamp string into float seconds.

    Supports:
        - "HH:MM:SS" or "H:MM:SS" or "HHH:MM:SS"
        - "MM:SS"
        - "SS" or "SS.mmm"
        - Milliseconds separated by '.' or ',' (e.g. "01:00:00,500" -> 3600.5)

    Raises:
        ValueError: If the string cannot be parsed or represents a non-finite/negative time.
    """
    clean = time_str.strip().replace(",", ".")
    if not clean:
        raise ValueError("Empty time string")

    # Guard against negative values, including -00:01:00 or -0.5
    if clean.startswith("-"):
        raise ValueError(f"Negative timestamp is not supported: {time_str}")

    # Guard against NaN, inf, -inf
    clean_lower = clean.lower()
    if "nan" in clean_lower or "inf" in clean_lower:
        raise ValueError(f"Non-finite timestamp is not permitted: {time_str}")

    parts = clean.split(":")
    if any(p.strip().startswith("-") for p in parts):
        raise ValueError(f"Negative time components are not supported: {time_str}")
    # int() and float() also take "1e2", "+5", "1_000" and the digits of other alphabets.
    if not all(ch in "0123456789.:" or ch.isspace() for ch in clean):
        raise ValueError(f"Invalid timestamp '{time_str}': only digits, ':' and '.' are allowed")
    try:
        if len(parts) == 1:
            val = float(parts[0])
            if not math.isfinite(val):
                raise ValueError(f"Non-finite timestamp value: {val}")
            if val < 0:
                raise ValueError(f"Negative time values are not supported: {val}")
            return val
        elif len(parts) == 2:
            minutes = int(parts[0])
            seconds = float(parts[1])
            if not math.isfinite(minutes) or not math.isfinite(seconds):
                raise ValueError(f"Non-finite time components: {time_str}")
            if minutes < 0 or seconds < 0:
                raise ValueError("Negative time components are not supported")
            if seconds >= 60.0:
                raise ValueError(f"Seconds component must be < 60 in MM:SS format: {time_str}")
            total = minutes * 60.0 + seconds
            if not math.isfinite(total):
                raise ValueError(f"Non-finite total timestamp: {time_str}")
            return total
        elif len(parts) == 3:
            hours = int(parts[0])
            minutes = int(parts[1])
            seconds = float(parts[2])
            if not math.isfinite(hours) or not math.isfinite(minutes) or not math.isfinite(seconds):
                raise ValueError(f"Non-finite time components: {time_str}")
            if hours < 0 or minutes < 0 or seconds < 0:
                raise ValueError("Negative time components are not supported")
            if minutes >= 60:
                raise ValueError(f"Minutes component must be < 60 in HH:MM:SS format: {time_str}")
            if seconds >= 60.0:
                raise ValueError(f"Seconds component must be < 60 in HH:MM:SS format: {time_str}")
            total = hours * 3600.0 + minutes * 60.0 + seconds
            if not math.isfinite(total):
                raise ValueError(f"Non-finite total timestamp: {time_str}")
            return total
        else:
            raise ValueError(f"Invalid timestamp format (too many colons): {time_str}")
    except (ValueError, OverflowError) as e:
        logger.debug("Failed parsing timestamp '%s': %s", time_str, e)
        raise ValueError(f"Invalid timestamp '{time_str}': {e}") from e


def format_seconds_to_time(seconds: float, include_ms: bool = False) -> str:
    """Formats seconds into HH:MM:SS or HH:MM:SS.mmm format.

    Correctly formats durations >= 100h without truncation (e.g. 105:00:00).
    """
    if seconds < 0:
        seconds = 0.0

    total_sec = int(seconds)
    ms = int(round((seconds - total_sec) * 1000))
    if ms >= 1000:
        total_sec += 1
        ms -= 1000

    hours = total_sec // 3600
    rem = total_sec % 3600
    minutes = rem // 60
    secs = rem % 60

    if include_ms:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_seconds_with_fraction(seconds: float) -> str:
    """HH:MM:SS, with milliseconds when the time has them (0.9 s is 00:00:00.900, not 00:00:00)."""
    return format_seconds_to_time(seconds, include_ms=abs(seconds - round(seconds)) >= 0.0005)


def format_end_of_sound(seconds: float) -> str:
    """The end of a sound for a time field: whole milliseconds, never before the real end.

    Without the fraction a 61.6 s file got the end 00:01:01 and every cut "to the end" lost
    0.6 s; a 0.6 s file got 00:00:00, which is no range at all.
    """
    millis = math.ceil(round(max(seconds, 0.0) * 1000, 6))
    return format_seconds_to_time(millis / 1000, include_ms=millis % 1000 != 0)


def format_seconds_for_filename(
    seconds: float | None,
    is_to_end: bool = False,
    is_start: bool = False,
    min_hour_digits: int = 2,
    fraction_digits: int = 3,
) -> str:
    """Formats timestamp into token-friendly string for filenames (e.g. 01h04m02s or 'end').

    ``fraction_digits``: 3 (milliseconds), or 6 (microseconds) for a range shorter than that.

    A time with a fraction of a second keeps it, in milliseconds (00h00m00.500s): start and end
    are then never rounded apart.  Whole seconds stay as they
    were.  ``is_start`` is kept for the callers; it no longer changes the result.
    Supports padded 3-digit hours (min_hour_digits=3 or hours >= 100) to maintain chronological
    lexicographical sorting.
    """
    if is_to_end or seconds is None:
        return "end"

    scale = 10**fraction_digits
    units = max(0, int(round(seconds * scale)))
    total_sec, fraction = divmod(units, scale)

    hours = total_sec // 3600
    rem = total_sec % 3600
    minutes = rem // 60
    secs = rem % 60
    width = max(2, min_hour_digits)
    if hours >= 100 and width < 3:
        width = 3
    seconds_text = f"{secs:02d}.{fraction:0{fraction_digits}d}" if fraction else f"{secs:02d}"
    return f"{hours:0{width}d}h{minutes:02d}m{seconds_text}s"


_CLOSING_BRACKET = {"(": ")", "[": "]", "{": "}", "<": ">"}
# The number of a line in a list: "01.", "1)", "(3)", "#4" (not a year: "2024 - Rok" stays).
_LIST_NUMBER = re.compile(r"(?:\d{1,3}[.)]?|\(\d{1,3}\)|#\d{1,3})")


def _clean_label_text(text: str) -> str | None:
    """Cleans up surrounding delimiter characters from extracted label text."""
    cleaned = text.strip()
    cleaned = re.sub(r"^[\s|:;\-–—−\t]+|[\s|:;\-–—−\t]+$", "", cleaned).strip()
    return cleaned if cleaned else None


def parse_range_line(
    line: str, total_duration: float | None = None
) -> tuple[TimeRange | None, RangeWarning | None]:
    """Parses a single line into a TimeRange and optional structured RangeWarning.

    Rules (a line is either read in exactly one way or rejected with a warning):
    - If the line contains clock times (MM:SS / HH:MM:SS), only those are times;
      plain numbers ("Odcinek 2", "Rok 2024 - 2025") belong to the label.
    - Otherwise plain numbers are seconds ("10 - 20").
    - The line must hold exactly one range and no other time token; anything else
      (three times, two ranges, a plain-seconds range next to a number in the label)
      is AMBIGUOUS_LINE.
    - End tokens are whole words only ("end", not "endgame").
    """
    raw_line = line.strip()
    if not raw_line or raw_line.startswith("#"):
        return None, None

    clock_tokens = _CLOCK_REGEX.findall(raw_line)
    if clock_tokens:
        time_tokens, range_regex = clock_tokens, _CLOCK_RANGE_REGEX
    else:
        time_tokens, range_regex = _SECONDS_REGEX.findall(raw_line), _SECONDS_RANGE_REGEX

    matches = list(range_regex.finditer(raw_line))
    if (matches and _has_minus_in_front(raw_line, matches[0].start())) or (
        not matches and _NEGATIVE_END_REGEX.search(raw_line)
    ):
        msg = f"Negative time in line: '{raw_line}'"
        return None, RangeWarning(msg, code=RangeWarningCode.NEGATIVE_TIME)
    if not matches:
        msg = f"Cannot parse range from line: '{raw_line}'"
        return None, RangeWarning(msg, code=RangeWarningCode.UNPARSABLE_LINE)

    match = matches[0]
    times_in_range = 2 if match.group("end") is not None else 1
    if len(matches) > 1 or len(time_tokens) != times_in_range:
        msg = (
            f"Ambiguous line, it can be read as more than one range: '{raw_line}'. "
            f"Keep one range per line and write numbers in the label so they cannot be "
            f"taken for times."
        )
        return None, RangeWarning(
            msg,
            code=RangeWarningCode.AMBIGUOUS_LINE,
            params={"times_found": list(time_tokens)},
        )

    start_raw = match.group("start")
    end_raw = match.group("end") if match.group("end") is not None else match.group("eof")

    prefix = raw_line[: match.start()]
    suffix = raw_line[match.end() :]

    # Brackets around the range ("(00:10 - 00:20) Intro") are not part of the label.
    stripped_prefix, stripped_suffix = prefix.rstrip(), suffix.lstrip()
    if stripped_prefix[-1:] and stripped_suffix[:1] and _CLOSING_BRACKET.get(stripped_prefix[-1]) == stripped_suffix[0]:
        prefix, suffix = stripped_prefix[:-1], stripped_suffix[1:]

    label_prefix = _clean_label_text(prefix)
    label_suffix = _clean_label_text(suffix)

    combined_label: str | None = None
    if label_prefix and label_suffix and _LIST_NUMBER.fullmatch(label_prefix):
        # "01. 00:10 - 00:20 Intro": the number of a list, then the title.
        combined_label = f"{label_prefix} {label_suffix}"
    elif label_prefix and label_suffix:
        combined_label = f"{label_prefix} - {label_suffix}"
    elif label_prefix:
        combined_label = label_prefix
    elif label_suffix:
        combined_label = label_suffix

    try:
        start_sec = parse_time_to_seconds(start_raw)
    except ValueError as err:
        msg = f"Invalid start time '{start_raw}' in line '{raw_line}': {err}"
        return None, RangeWarning(msg, code=RangeWarningCode.INVALID_START_TIME, params={"raw": start_raw})

    is_to_end = match.group("eof") is not None

    end_sec: float | None = None
    if not is_to_end:
        try:
            end_sec = parse_time_to_seconds(end_raw)
        except ValueError as err:
            msg = f"Invalid end time '{end_raw}' in line '{raw_line}': {err}"
            return None, RangeWarning(msg, code=RangeWarningCode.INVALID_END_TIME, params={"raw": end_raw})

        if end_sec <= start_sec:
            msg = (
                f"End time ({format_seconds_to_time(end_sec)}) is before or equal to "
                f"start time ({format_seconds_to_time(start_sec)}) in line: '{raw_line}'"
            )
            return None, RangeWarning(
                msg,
                code=RangeWarningCode.INVERTED_RANGE,
                params={"start_sec": start_sec, "end_sec": end_sec},
            )

    warning: RangeWarning | None = None
    if total_duration is not None:
        if start_sec > total_duration:
            msg = (
                f"Start time ({format_seconds_to_time(start_sec)}) exceeds file duration "
                f"({format_seconds_to_time(total_duration)})"
            )
            warning = RangeWarning(
                msg,
                code=RangeWarningCode.EXCEEDS_DURATION,
                params={"start_sec": start_sec, "total_duration": total_duration},
            )
        elif end_sec is not None and end_sec > total_duration:
            msg = (
                f"End time ({format_seconds_to_time(end_sec)}) exceeds file duration "
                f"({format_seconds_to_time(total_duration)})"
            )
            warning = RangeWarning(
                msg,
                code=RangeWarningCode.EXCEEDS_DURATION,
                params={"end_sec": end_sec, "total_duration": total_duration},
            )

    return TimeRange(
        start_seconds=start_sec,
        end_seconds=end_sec,
        is_to_end=is_to_end,
        label=combined_label,
    ), warning


@dataclass(frozen=True)
class ParsedRangeLine:
    """What one line of a pasted range list turned into."""

    line_number: int
    text: str
    time_range: TimeRange | None  # None: the line is not a usable range
    warning: RangeWarning | None


def parse_range_lines(text: str, total_duration: float | None = None) -> list[ParsedRangeLine]:
    """Parses a pasted list line by line; empty lines and # comments give no entry."""
    parsed: list[ParsedRangeLine] = []
    for line_num, line in enumerate(text.strip().splitlines(), start=1):
        # Text copied from a file may carry a byte order mark or zero-width spaces: invisible,
        # they would end up in the label and the file name.
        stripped = "".join(ch for ch in line if unicodedata.category(ch) != "Cf").strip()
        if not stripped or stripped.startswith("#"):
            continue

        tr, warn = parse_range_line(stripped, total_duration=total_duration)
        line_warn = None
        if warn:
            line_warn = RangeWarning(
                f"Line {line_num}: {warn}",
                code=warn.code,
                line_number=line_num,
                params=warn.params,
            )
        parsed.append(ParsedRangeLine(line_num, stripped, tr, line_warn))
    return parsed


def parse_range_list(
    text: str, total_duration: float | None = None
) -> tuple[list[TimeRange], list[RangeWarning]]:
    """Parses a multi-line string containing time ranges and labels.

    Returns:
        tuple[list[TimeRange], list[RangeWarning]]: Parsed ranges and list of warnings.
    """
    parsed = parse_range_lines(text, total_duration=total_duration)
    ranges = [line.time_range for line in parsed if line.time_range is not None]
    warnings = [line.warning for line in parsed if line.warning is not None]

    overlap_warnings = detect_range_overlaps(ranges)
    warnings.extend(overlap_warnings)

    return ranges, warnings


# A list of nested ranges has a pair for almost every two lines; nobody reads that many.
MAX_OVERLAP_WARNINGS = 1000


def _range_end(r: TimeRange) -> float:
    return float("inf") if r.is_to_end or r.end_seconds is None else r.end_seconds


def overlapping_range_numbers(ranges: Sequence[TimeRange]) -> set[int]:
    """Numbers (from 1, in list order) of the ranges overlapping another one, however many there are.

    Sorted by start, a range overlaps something before it exactly when it starts before the
    furthest end so far, and something after it exactly when the next range starts before its end.
    """
    ordered = sorted(
        (r.start_seconds, _range_end(r), number)
        for number, r in enumerate(ranges, start=1)
        if r.start_seconds < _range_end(r)
    )
    numbers: set[int] = set()
    furthest_end = float("-inf")
    for start, end, number in ordered:
        if start < furthest_end:
            numbers.add(number)
        furthest_end = max(furthest_end, end)
    for (_, end, number), (next_start, _, _) in zip(ordered, ordered[1:]):
        if next_start < end:
            numbers.add(number)
    return numbers


def detect_range_overlaps(ranges: Sequence[TimeRange]) -> list[RangeWarning]:
    """Warnings about overlapping pairs of ranges, at most MAX_OVERLAP_WARNINGS of them."""
    ordered = sorted(enumerate(ranges), key=lambda item: item[1].start_seconds)
    pairs: list[tuple[int, int]] = []
    for position, (i, r1) in enumerate(ordered):
        end1 = _range_end(r1)
        for j, r2 in ordered[position + 1:]:
            if r2.start_seconds >= end1:
                break  # sorted by start: nothing further can reach this range
            if max(r1.start_seconds, r2.start_seconds) < min(end1, _range_end(r2)):
                pairs.append((min(i, j), max(i, j)))
        if len(pairs) >= MAX_OVERLAP_WARNINGS:
            break

    warnings: list[RangeWarning] = []
    for i, j in sorted(pairs[:MAX_OVERLAP_WARNINGS]):
        r1, r2 = ranges[i], ranges[j]
        start1, end1, start2, end2 = r1.start_seconds, _range_end(r1), r2.start_seconds, _range_end(r2)
        label1 = f" '{r1.label}'" if r1.label else ""
        label2 = f" '{r2.label}'" if r2.label else ""
        msg = (
            f"Overlapping ranges detected: Item {i+1}{label1} "
            f"[{format_seconds_to_time(start1)} - {format_seconds_to_time(end1) if end1 != float('inf') else 'end'}] "
            f"overlaps with Item {j+1}{label2} "
            f"[{format_seconds_to_time(start2)} - {format_seconds_to_time(end2) if end2 != float('inf') else 'end'}]."
        )
        warnings.append(
            RangeWarning(
                msg,
                code=RangeWarningCode.OVERLAPPING_RANGE,
                params={"item_a": i + 1, "item_b": j + 1},
            )
        )
    return warnings
