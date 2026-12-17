"""Filename manipulation, extension safeguarding, template rendering, and collision handling.

Includes:
- Safe extension appending/replacement that never truncates dotted dates (e.g. 27.10.2026-28.10.2026).
- Cross-platform filename sanitization (Windows & Linux).
- Merge and cut template rendering with token substitution ({source}, {index}, {label}, {start}, {end}, {first_stem}, etc.).
- Dictaphone date extraction from filenames with fallback to file modification timestamp (mtime).
- Safe collision resolution with numerical suffixes (_2, _3).
"""

from __future__ import annotations

from collections.abc import Collection

from datetime import datetime
import functools
import logging
from pathlib import Path, PureWindowsPath
import re
import unicodedata
import sys
from typing import Sequence

from stitchcut.core.error_text import system_name_length
from stitchcut.core.models import TimeRange
from stitchcut.core.paths import is_link, quick_exists
from stitchcut.core.time_utils import format_seconds_for_filename

logger = logging.getLogger(__name__)

# Recognized audio and video extensions: the one list for dropping, the open dialogs and names.
KNOWN_MEDIA_EXTENSIONS: frozenset[str] = frozenset({
    ".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".aif",
    ".ac3", ".eac3", ".mka", ".wv",
    ".mp4", ".mkv", ".mov", ".webm", ".avi"
})


def media_file_dialog_filter(media_label: str, all_label: str) -> str:
    """The filter of an open dialog: the known formats first, then every file."""
    patterns = " ".join(f"*{ext}" for ext in sorted(KNOWN_MEDIA_EXTENSIONS))
    return f"{media_label} ({patterns});;{all_label} (*.*)"

# Audio file type for each codec that can be stored as it is.  ``.mka`` (Matroska audio)
# holds every other codec; PCM is written to WAV, see ``audio_extension_for_codec``.
_AUDIO_EXTENSION_BY_CODEC: dict[str, str] = {
    "aac": "m4a",
    "alac": "m4a",
    "opus": "opus",
    "vorbis": "ogg",
    "flac": "flac",
    "mp3": "mp3",
    "ac3": "ac3",
    "eac3": "eac3",
}


def audio_extension_for_codec(codec_name: str | None) -> str:
    """Extension (without the dot) of an audio file that can hold this codec unchanged."""
    codec = (codec_name or "").lower()
    if codec.startswith("pcm_"):
        return "wav"
    return _AUDIO_EXTENSION_BY_CODEC.get(codec, "mka")

# Windows reserved device names
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset({
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
})

# Characters illegal in file names across Windows and POSIX
_ILLEGAL_CHARS_PATTERN = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


# Longest file *name* (one path component) on NTFS, FAT32/exFAT, ext4 and APFS.
MAX_FILENAME_LENGTH = 255


def reserved_folder_name(folder: Path | str) -> str | None:
    """The part of a folder path that Windows reserves for a device (CON, AUX, ...), if any.

    Such a folder can be created by a program, but Explorer then cannot open or delete it.
    Whatever follows the first dot does not matter: "con.txt" is reserved as well.
    """
    if sys.platform != "win32":
        return None
    for part in PureWindowsPath(folder).parts[1:]:
        if part.split(".")[0].strip().upper() in _WINDOWS_RESERVED_NAMES:
            return part
    return None


def folder_name_windows_shortens(folder: Path | str) -> str | None:
    """The part of a folder path that ends with a dot or a space, which Windows removes, if any.

    "C:/Music/kropka." is created and used as "C:/Music/kropka": the result would be in another
    folder than the one shown, and "x. . " even ended with "folder not found".
    """
    if sys.platform != "win32":
        return None
    for part in PureWindowsPath(folder).parts[1:]:
        if part not in (".", "..") and part != part.rstrip(". "):
            return part
    return None


# A result that failed the check is kept under this prefix, in the language of the program.
VALIDATION_FAILED_PREFIXES = {"pl": "BLAD_WALIDACJI_", "en": "VALIDATION_FAILED_"}


def validation_failed_prefix(language: str) -> str:
    return VALIDATION_FAILED_PREFIXES["pl" if language == "pl" else "en"]


def name_with_affixes(prefix: str, name: str, suffix_tag: str = "", max_len: int = MAX_FILENAME_LENGTH) -> str:
    """Returns ``prefix + stem + suffix_tag + extension`` within ``max_len`` (as the system counts).

    Used for working copies such as ``.tmp_<id>_<name>`` or ``BLAD_WALIDACJI_<name>_<id>``:
    the original name may already be close to the limit, so its stem is shortened
    (never the prefix, tag or extension, which the program relies on).  The length is in
    UTF-16 units, like the system's limit: an emoji takes two and is never cut in half.
    """
    p = Path(name)
    ext = p.suffix
    stem = name[: -len(ext)] if ext else name
    room = max_len - system_name_length(prefix + suffix_tag + ext)
    if room < 1:
        raise ValueError(f"Prefix and extension leave no room for a file name: {prefix!r} {ext!r}")
    kept: list[str] = []
    for ch in stem:
        room -= system_name_length(ch)
        if room < 0:
            break
        kept.append(ch)
    return f"{prefix}{''.join(kept)}{suffix_tag}{ext}"


_DIGITS = re.compile(r"(\d+)")


def _explorer_compare():
    """StrCmpLogicalW of Windows: the order File Explorer shows names in; None elsewhere."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        compare = ctypes.WinDLL("shlwapi").StrCmpLogicalW
        compare.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p)
        compare.restype = ctypes.c_int
        return compare
    except (OSError, AttributeError):
        return None


_STR_CMP_LOGICAL = _explorer_compare()
# Letters that are not a base letter with a mark in Unicode, so NFD does not split them.
_OWN_LETTERS = str.maketrans({"ł": "l", "đ": "d", "ø": "o", "ı": "i", "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th"})


def _letters_key(part: str) -> tuple[str, str]:
    """Letters with marks right after their base letter ("Ćma" after "Cma", before "Dom")."""
    folded = part.casefold()
    base = "".join(c for c in unicodedata.normalize("NFD", folded) if not unicodedata.combining(c))
    return base.translate(_OWN_LETTERS), folded


def _fallback_key(text: str) -> list:
    parts = _DIGITS.split(text)
    return [(0, int(part), ("", "")) if part.isdigit() else (1, 0, _letters_key(part)) for part in parts]


@functools.total_ordering
class _NameKey:
    """Compares names as File Explorer does, or by _fallback_key where Windows cannot tell."""

    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text

    def _compare(self, other: _NameKey) -> int:
        if _STR_CMP_LOGICAL is not None:
            result = _STR_CMP_LOGICAL(self.text, other.text)
        else:
            mine, theirs = _fallback_key(self.text), _fallback_key(other.text)
            result = (mine > theirs) - (mine < theirs)
        # Names equal to the comparison ("a" and "A") keep one fixed order.
        return result or (self.text > other.text) - (self.text < other.text)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _NameKey) and self._compare(other) == 0

    def __lt__(self, other: _NameKey) -> bool:
        return self._compare(other) < 0

    __hash__ = None  # type: ignore[assignment]


def natural_key(text: str | Path) -> _NameKey:
    """The order a person reads names in, the order of File Explorer: digits as numbers ("track2"
    before "track10"), capitals the same as small letters, letters with marks next to their base
    letter (Ć, Ł, Ś, Ż, É among the C, L, S, Z, E, not after Z).  The one rule for every list the
    program sorts by name.  On Windows it is Explorer's own comparison (StrCmpLogicalW, in the
    language of the system); elsewhere a key close to it."""
    return _NameKey(str(text))


def in_name_order(paths) -> list[Path]:
    """Files added together (one drop, one choice in a dialog), by their full path in name order.

    File Explorer gives a selection with the file under the mouse first and the rest after it,
    going round; a dialog gives its own order.  Several folders follow each other by their paths.
    """
    return sorted((Path(p) for p in paths), key=natural_key)


def temporary_output_name(final_name: str, run_id: str) -> str:
    """The working copy FFmpeg writes before it becomes the result (``run_id``: 8 characters)."""
    return name_with_affixes(f".tmp_{run_id}_", final_name)


def write_check_name(run_id: str) -> str:
    """The empty file that asks the system whether the output folder takes files."""
    return f".tmp_{run_id}_write_check"


def validation_failed_name(final_name: str, language: str, run_id: str) -> str:
    """The name a result that failed the check is kept under (``run_id``: 6 characters)."""
    return name_with_affixes(validation_failed_prefix(language), final_name, f"_{run_id}")


def paths_written_for(final_output: Path) -> list[Path]:
    """Every path the program writes for this result: the result and its working files."""
    folder = final_output.parent
    return [
        final_output,
        folder / temporary_output_name(final_output.name, "0" * 8),
        folder / write_check_name("0" * 8),
        *(folder / validation_failed_name(final_output.name, language, "0" * 6) for language in VALIDATION_FAILED_PREFIXES),
    ]


def sanitize_filename(filename: str, replacement: str = "_", empty: str = "output") -> str:
    """Sanitizes a candidate filename by removing or replacing illegal characters.

    Guarantees cross-platform safety on both Windows and Linux, strips leading/trailing
    periods and whitespace, and prevents collisions with reserved Windows device names.
    Also replaces multiple consecutive dots to prevent directory traversal.
    """
    # Invisible format characters (a byte order mark, zero-width spaces) from pasted text.
    filename = "".join(ch for ch in filename if unicodedata.category(ch) != "Cf")
    clean = _ILLEGAL_CHARS_PATTERN.sub(replacement, filename)
    clean = re.sub(r"\.{2,}", replacement, clean)
    clean = clean.strip().rstrip(".").strip()

    # Check for empty result
    if not clean:
        clean = empty
        if not clean:
            return clean

    # Check for reserved Windows filenames (e.g. CON, NUL)
    stem_upper = clean.split(".")[0].upper()
    if stem_upper in _WINDOWS_RESERVED_NAMES:
        clean = f"_{clean}"

    return clean


def ensure_media_extension(filename: str, target_ext: str) -> str:
    """Safely appends or replaces media extension without corrupting dotted dates.

    Guarantees that filenames containing dots representing dates (such as
    '27.10.2026-28.10.2026') are not corrupted by Path.suffix.
    Sanitizes candidate stem to prevent directory traversal and reserved device names.
    """
    clean_name = filename.strip().rstrip(".")
    clean_name = sanitize_filename(clean_name)
    norm_ext = "." + target_ext.strip().lstrip(".").lower()
    p = Path(clean_name)

    if p.suffix.lower() in KNOWN_MEDIA_EXTENSIONS:
        if p.suffix.lower() == norm_ext:
            return p.name
        return f"{p.stem}{norm_ext}"

    return f"{clean_name}{norm_ext}"


def get_stem_without_media_extension(path_or_name: Path | str) -> str:
    """Returns the stem of a media file, preserving internal dots like dates."""
    name = Path(path_or_name).name.strip()
    p = Path(name)
    if p.suffix.lower() in KNOWN_MEDIA_EXTENSIONS:
        return p.stem
    return name


def parse_date_pattern_from_filename(filename: str | Path) -> datetime | None:
    """Extracts a datetime from filename ONLY if a recognizable date pattern is found in the stem.

    Does not fall back to disk mtime or current time.
    Supports:
        - 14-digit YYYYMMDDHHMMSS (dictaphones / voice recorders)
        - Compact YYYYMMDD with optional _HHMMSS
        - Delimited YYYY-MM-DD or YYYY.MM.DD
        - Delimited DD.MM.YYYY
    """
    clean_name = get_stem_without_media_extension(filename if isinstance(filename, str) else filename.name)

    # 1. 14-digit continuous YYYYMMDDHHMMSS (e.g. 20261028104500)
    m14 = re.search(r"(?<!\d)((?:19|20)\d\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])([01]\d|2[0-3])([0-5]\d)([0-5]\d)(?!\d)", clean_name)
    if m14:
        try:
            return datetime(
                int(m14.group(1)), int(m14.group(2)), int(m14.group(3)),
                int(m14.group(4)), int(m14.group(5)), int(m14.group(6)),
            )
        except ValueError:
            pass

    # 2. Compact YYYYMMDD with optional separator and time
    m_compact = re.search(r"(?<!\d)((?:19|20)\d\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?:[-_.T ]([01]\d|2[0-3])([0-5]\d)([0-5]\d))?", clean_name)
    if m_compact:
        try:
            h = int(m_compact.group(4)) if m_compact.group(4) is not None else 0
            mi = int(m_compact.group(5)) if m_compact.group(5) is not None else 0
            s = int(m_compact.group(6)) if m_compact.group(6) is not None else 0
            return datetime(int(m_compact.group(1)), int(m_compact.group(2)), int(m_compact.group(3)), h, mi, s)
        except ValueError:
            pass

    # 3. Delimited YYYY-MM-DD or YYYY.MM.DD with optional time
    m_delim = re.search(r"(?<!\d)((?:19|20)\d\d)[-._](0[1-9]|1[0-2])[-._](0[1-9]|[12]\d|3[01])(?:[-_.T ]([01]\d|2[0-3])[-._:]([0-5]\d)(?:[-._:]([0-5]\d))?)?", clean_name)
    if m_delim:
        try:
            h = int(m_delim.group(4)) if m_delim.group(4) is not None else 0
            mi = int(m_delim.group(5)) if m_delim.group(5) is not None else 0
            s = int(m_delim.group(6)) if m_delim.group(6) is not None else 0
            return datetime(int(m_delim.group(1)), int(m_delim.group(2)), int(m_delim.group(3)), h, mi, s)
        except ValueError:
            pass

    # 4. Delimited DD.MM.YYYY with optional time
    m_dmy = re.search(r"(?<!\d)(0[1-9]|[12]\d|3[01])[-._](0[1-9]|1[0-2])[-._]((?:19|20)\d\d)(?:[-_.T ]([01]\d|2[0-3])[-._:]([0-5]\d)(?:[-._:]([0-5]\d))?)?", clean_name)
    if m_dmy:
        try:
            h = int(m_dmy.group(4)) if m_dmy.group(4) is not None else 0
            mi = int(m_dmy.group(5)) if m_dmy.group(5) is not None else 0
            s = int(m_dmy.group(6)) if m_dmy.group(6) is not None else 0
            return datetime(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)), h, mi, s)
        except ValueError:
            pass

    return None


def extract_datetime_from_filename(
    filename: str | Path, fallback_mtime: datetime | None = None
) -> datetime:
    """Extracts a datetime object from filename containing timestamp patterns.

    Supports:
        - 14-digit YYYYMMDDHHMMSS (e.g. 20261028104500.wav)
        - Compact YYYYMMDD with optional _HHMMSS (e.g. 20261028_104500.wav)
        - Delimited YYYY-MM-DD or YYYY.MM.DD with optional time
        - DD.MM.YYYY with optional time
    Validates calendar dates (e.g. rejects Feb 30 or Feb 29 non-leap) and falls
    back to disk mtime or current datetime if parsing fails.
    """
    parsed = parse_date_pattern_from_filename(filename)
    if parsed is not None:
        return parsed

    path_obj = Path(filename) if isinstance(filename, (str, Path)) else None
    # Check disk mtime if not explicitly provided and file exists
    if fallback_mtime is None and path_obj is not None:
        try:
            if path_obj.is_file():
                fallback_mtime = datetime.fromtimestamp(path_obj.stat().st_mtime)
        except OSError as e:
            logger.debug("Could not inspect mtime for %s: %s", path_obj, e)

    return fallback_mtime or datetime.now()


def extract_date_from_filename(
    filename: str | Path,
    fallback_mtime: datetime | None = None,
    date_format: str = "%Y.%m.%d",
) -> str:
    """Attempts to extract a date string from dictaphone or timestamped filenames.

    Matches patterns like:
        - YYYY-MM-DD or YYYY.MM.DD (e.g. 2026-10-28_recording or 1999.12.31)
        - DD.MM.YYYY (e.g. 28.10.2026)
        - Compact YYYYMMDD / YYYYMMDDHHMMSS (e.g. 20261028_104500 or 20261028104500)
    Validates calendar boundaries (rejecting invalid leap dates) and falls back safely to mtime.
    """
    dt = extract_datetime_from_filename(filename, fallback_mtime=fallback_mtime)
    return dt.strftime(date_format)


def format_recorder_date_range(
    first_path: Path | str,
    last_path: Path | str,
    target_ext: str = "wav",
) -> str | None:
    """Formats a date range DD.MM.YYYY-DD.MM.YYYY for recorder dates (YYYYMMDDHHMMSS).

    If dates are not recognized in filename stems, returns None (does not use mtime).
    """
    d1 = parse_date_pattern_from_filename(first_path)
    d2 = parse_date_pattern_from_filename(last_path)
    if d1 is None or d2 is None:
        return None
    dt_min, dt_max = (d1, d2) if d1 <= d2 else (d2, d1)
    range_str = f"{dt_min.strftime('%d.%m.%Y')}-{dt_max.strftime('%d.%m.%Y')}"
    return ensure_media_extension(range_str, target_ext)


def render_merge_filename_template(
    template: str,
    input_paths: Sequence[Path],
    target_ext: str,
    input_mtimes: Sequence[datetime] | None = None,
) -> str:
    """Renders a merge filename based on preset template or custom user pattern.

    Available tokens:
        - {first_stem}: Stem of the first input file
        - {last_stem}: Stem of the last input file
        - {first_date}: Extracted date from first file (YYYY.MM.DD)
        - {last_date}: Extracted date from last file (YYYY.MM.DD)
        - {first_date_dmy}: Extracted date in Polish/European format (DD.MM.YYYY)
        - {last_date_dmy}: Extracted date in Polish/European format (DD.MM.YYYY)
        - {folder_name}: Name of the directory containing the first input
        - {today}: Current date (YYYY.MM.DD)
        - {count}: Number of files being merged
    """
    if not input_paths:
        return ensure_media_extension("merged_output", target_ext)

    first_path = input_paths[0]
    last_path = input_paths[-1]

    first_stem = get_stem_without_media_extension(first_path)
    last_stem = get_stem_without_media_extension(last_path)

    d1_raw = parse_date_pattern_from_filename(first_path)
    d2_raw = parse_date_pattern_from_filename(last_path)

    d1_parsed = d1_raw
    d2_parsed = d2_raw

    # No date in the file name: the file's modification time is used instead.
    if d1_parsed is None:
        if input_mtimes and len(input_mtimes) > 0 and input_mtimes[0]:
            d1_parsed = input_mtimes[0]
        else:
            p1 = Path(first_path)
            if p1.exists():
                try:
                    d1_parsed = datetime.fromtimestamp(p1.stat().st_mtime)
                except OSError:
                    pass

    if d2_parsed is None:
        if input_mtimes and len(input_mtimes) >= len(input_paths) and input_mtimes[-1]:
            d2_parsed = input_mtimes[-1]
        else:
            p2 = Path(last_path)
            if p2.exists():
                try:
                    d2_parsed = datetime.fromtimestamp(p2.stat().st_mtime)
                except OSError:
                    pass

    tmpl_working = template if template else "{first_date_dmy}-{last_date_dmy}"

    if "{first_date_dmy}-{last_date_dmy}" in tmpl_working:
        range_res = format_recorder_date_range(first_path, last_path, target_ext)
        if range_res is not None:
            base_range = get_stem_without_media_extension(range_res)
            tmpl_working = tmpl_working.replace("{first_date_dmy}-{last_date_dmy}", base_range)
        else:
            tmpl_working = tmpl_working.replace("{first_date_dmy}-{last_date_dmy}", f"{first_stem}_merged")

    if "{first_date}-{last_date}" in tmpl_working:
        if d1_parsed is not None and d2_parsed is not None:
            d_min, d_max = sorted([d1_parsed, d2_parsed])
            tmpl_working = tmpl_working.replace(
                "{first_date}-{last_date}",
                f"{d_min.strftime('%Y.%m.%d')}-{d_max.strftime('%Y.%m.%d')}",
            )
        else:
            tmpl_working = tmpl_working.replace("{first_date}-{last_date}", f"{first_stem}_merged")

    first_date = d1_parsed.strftime("%Y.%m.%d") if d1_parsed else first_stem
    last_date = d2_parsed.strftime("%Y.%m.%d") if d2_parsed else last_stem
    first_date_dmy = d1_raw.strftime("%d.%m.%Y") if d1_raw else first_stem
    last_date_dmy = d2_raw.strftime("%d.%m.%Y") if d2_raw else last_stem

    folder_name = first_path.parent.name or "media"
    today_str = datetime.now().strftime("%Y.%m.%d")
    count_str = str(len(input_paths))

    rendered = (
        tmpl_working.replace("{first_stem}", first_stem)
        .replace("{last_stem}", last_stem)
        .replace("{first_date}", first_date)
        .replace("{last_date}", last_date)
        .replace("{first_date_dmy}", first_date_dmy)
        .replace("{last_date_dmy}", last_date_dmy)
        .replace("{folder_name}", folder_name)
        .replace("{today}", today_str)
        .replace("{count}", count_str)
    )

    sanitized = sanitize_filename(rendered)
    return ensure_media_extension(sanitized, target_ext)


def propose_merged_filename(
    template: str,
    input_paths: Sequence[Path],
    target_ext: str,
    input_mtimes: Sequence[datetime] | None = None,
) -> str:
    """Alias for render_merge_filename_template."""
    return render_merge_filename_template(template, input_paths, target_ext, input_mtimes)


def label_for_name(label: str | None) -> str:
    """The label as it goes into a file name; "" when nothing of it is left to see.

    A label of only invisible characters (a zero-width space pasted with the text) or only
    dots and spaces is no label: it must not become the word "output" in the name.
    """
    raw = (label or "").strip()
    return sanitize_filename(raw.replace(" ", "_"), empty="") if raw else ""


def effective_cut_template(chosen: str | None, has_label: bool) -> str:
    """The template a cut really uses: the chosen one, or for "auto" the one that fits the range.

    "auto" begins with the name of the source, so cuts sort next to it; a label goes to the end.
    """
    if chosen in (None, "", "auto"):
        return "{source}_{start}-{end}_{label}" if has_label else "{source}_{start}-{end}"
    return chosen


CUT_TEMPLATE_TOKENS = ("source", "index", "idx", "label", "start", "end")
_CUT_TOKEN_PATTERN = re.compile(r"\{(" + "|".join(CUT_TEMPLATE_TOKENS) + r")\}")
_ANY_TOKEN_PATTERN = re.compile(r"\{[^{}]*\}")


def unknown_cut_template_tokens(template: str | None) -> list[str]:
    """Tokens in braces a cut name template does not know, e.g. ["{foo}"]; [] when all are known."""
    found = _ANY_TOKEN_PATTERN.findall(template or "")
    return list(dict.fromkeys(t for t in found if not _CUT_TOKEN_PATTERN.fullmatch(t)))


def render_cut_filename_template(
    template: str | None,
    source_path: Path | str,
    index: int,
    time_range: TimeRange,
    target_ext: str,
    sound_end: float | None = None,
) -> str:
    """Renders a slice/cut filename based on template tokens.

    ``sound_end``: where the sound of the source ends.  A range may end a little after it (the
    fields allow 0.05 s more), but the file then ends with the sound, and so does the name.
    A range to the end of the recording gets that time too, the same name as with the time typed.

    Tokens:
        - {source}: Source media filename stem
        - {index} or {idx}: 2-digit index (01, 02, ...)
        - {label}: Slice label or title
        - {start}: Start time string (e.g. 01h04m02s)
        - {end}: End time string (e.g. 01h05m23s; 'end' only when the length is not known)

    If template is None or empty:
        - If label is present: '{source}_{start}-{end}_{label}'
        - If label is absent: '{source}_{start}-{end}'
    """
    source_stem = get_stem_without_media_extension(source_path)
    idx_str = f"{index:02d}"
    end_seconds = None if time_range.is_to_end else time_range.end_seconds
    if sound_end is not None and sound_end > time_range.start_seconds and (end_seconds is None or end_seconds > sound_end):
        end_seconds = sound_end
    min_hour_digits = 3 if max(time_range.start_seconds, end_seconds or 0.0) >= 100 * 3600 else 2

    start_str = format_seconds_for_filename(
        time_range.start_seconds, is_start=True, min_hour_digits=min_hour_digits
    )
    end_str = format_seconds_for_filename(end_seconds, min_hour_digits=min_hour_digits)
    if end_str == start_str:
        # A range shorter than a millisecond (00:00:01.0001-00:00:01.0003): in milliseconds the
        # name would give the same start and end, so both are written in microseconds.
        start_str = format_seconds_for_filename(time_range.start_seconds, min_hour_digits=min_hour_digits, fraction_digits=6)
        end_str = format_seconds_for_filename(end_seconds, min_hour_digits=min_hour_digits, fraction_digits=6)

    label_str = label_for_name(time_range.label)

    pattern = effective_cut_template((template or "").strip(), bool(label_str))

    # One pass: a value that itself holds "{index}" (a file named so) is not read again.
    values = {"source": source_stem, "index": idx_str, "idx": idx_str, "label": label_str, "start": start_str, "end": end_str}
    rendered = _CUT_TOKEN_PATTERN.sub(lambda m: values[m.group(1)], pattern)

    # Clean up double underscores or dangling separators if label was empty
    rendered = re.sub(r"_{2,}", "_", rendered)
    rendered = re.sub(r"^_|_$", "", rendered)

    sanitized = sanitize_filename(rendered)
    return ensure_media_extension(sanitized, target_ext)


def resolve_filename_collision(target_path: Path, reserved: Collection[Path] = ()) -> Path:
    """Returns a unique Path by appending _2, _3, etc. if target_path already exists.

    ``reserved``: paths promised to other tasks that have not written their files yet.
    Uses safe media extension handling so that dates in filenames are never stripped.
    """
    # A set is looked up as it is (a long batch asks once per file); on Windows Path compares
    # without regard to case, like the file system does.
    taken = reserved if isinstance(reserved, (set, frozenset)) else set(reserved)

    def is_free(path: Path) -> bool:
        # A server that does not answer: the name counts as free, the runner asks again at the end.
        # A link is a taken name even when its target is missing: replacing it would write
        # the result where the link points, or remove the user's link.
        return path not in taken and not quick_exists(path, if_unknown=False) and not is_link(path)

    if is_free(target_path):
        return target_path

    directory = target_path.parent
    clean_stem = get_stem_without_media_extension(target_path)
    suffix = target_path.suffix.lower()

    # If suffix is not a recognized media extension, treat whole name as stem
    if suffix not in KNOWN_MEDIA_EXTENSIONS:
        clean_stem = target_path.name
        suffix = ""

    counter = 2
    while True:
        candidate_name = f"{clean_stem}_{counter}{suffix}"
        candidate_path = directory / candidate_name
        if is_free(candidate_path):
            return candidate_path
        counter += 1


resolve_collision_path = resolve_filename_collision
