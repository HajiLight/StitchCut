"""Unit tests for filename handling, extensions, templates, and collision resolution."""

from datetime import datetime
from pathlib import Path

from stitchcut.core.filename_utils import (
    ensure_media_extension,
    extract_date_from_filename,
    render_cut_filename_template,
    render_merge_filename_template,
    resolve_filename_collision,
    sanitize_filename,
)
from stitchcut.core.models import TimeRange


class TestEnsureMediaExtension:
    """Critical tests verifying that dotted dates are NEVER truncated."""

    def test_dotted_dates_are_preserved(self):
        # A dotted date must not be taken for an extension
        name = "27.10.2026-28.10.2026"
        res = ensure_media_extension(name, ".flac")
        assert res == "27.10.2026-28.10.2026.flac"

    def test_various_dotted_dates_and_extensions(self):
        dates = ["01.01.2026-02.01.2026", "2026.05.15_session", "meeting.25.12.2025"]
        exts = [".wav", ".flac", ".mp3", ".m4a", ".mp4", ".ogg", ".opus"]
        for d in dates:
            for ext in exts:
                res = ensure_media_extension(d, ext)
                assert res == f"{d}{ext}"

    def test_replace_existing_media_extension(self):
        assert ensure_media_extension("recording.wav", ".flac") == "recording.flac"
        assert ensure_media_extension("audio.mp3", "wav") == "audio.wav"
        assert ensure_media_extension("video.mp4", ".mkv") == "video.mkv"

    def test_keep_identical_media_extension(self):
        assert ensure_media_extension("song.flac", ".flac") == "song.flac"
        assert ensure_media_extension("song.FLAC", ".flac") == "song.FLAC"

    def test_replace_media_extension_on_dotted_date_file(self):
        assert ensure_media_extension("27.10.2026-28.10.2026.wav", ".flac") == "27.10.2026-28.10.2026.flac"

    def test_whitespace_and_trailing_dots(self):
        assert ensure_media_extension("  interview.wav.  ", ".mp3") == "interview.mp3"


class TestSanitizeFilename:
    def test_replaces_illegal_characters(self):
        dirty = 'audio:clip?"1"|<2>*3.wav'
        clean = sanitize_filename(dirty)
        assert ":" not in clean
        assert "?" not in clean
        assert '"' not in clean
        assert "|" not in clean
        assert "<" not in clean
        assert ">" not in clean
        assert "*" not in clean

    def test_windows_reserved_device_names(self):
        assert sanitize_filename("CON") == "_CON"
        assert sanitize_filename("nul.txt") == "_nul.txt"
        assert sanitize_filename("prn") == "_prn"


class TestDateExtraction:
    def test_extract_from_compact_yyyymmdd(self):
        assert extract_date_from_filename("20261028_104500.wav") == "2026.10.28"

    def test_extract_from_hyphenated_date(self):
        assert extract_date_from_filename("REC_2026-10-28.mp3") == "2026.10.28"

    def test_extract_from_dotted_dd_mm_yyyy(self):
        assert extract_date_from_filename("28.10.2026.flac") == "2026.10.28"

    def test_fallback_to_mtime(self):
        mtime = datetime(2025, 4, 12, 10, 0, 0)
        assert extract_date_from_filename("no_date_here.wav", fallback_mtime=mtime) == "2025.04.12"


class TestTemplateRendering:
    def test_render_merge_preset_date_range(self, tmp_path: Path):
        p1 = tmp_path / "20261027_01.wav"
        p2 = tmp_path / "20261028_02.wav"
        template = "{first_date_dmy}-{last_date_dmy}"
        res = render_merge_filename_template(template, [p1, p2], ".flac")
        assert res == "27.10.2026-28.10.2026.flac"

    def test_render_merge_default_template_without_mtime_fallback(self, tmp_path: Path):
        p1 = tmp_path / "audio_part1.wav"
        p2 = tmp_path / "audio_part2.wav"
        p1.touch()
        p2.touch()
        res = render_merge_filename_template("{first_date_dmy}-{last_date_dmy}", [p1, p2], ".wav")
        assert res == "audio_part1_merged.wav"

    def test_render_merge_first_stem(self, tmp_path: Path):
        p1 = tmp_path / "interview.wav"
        p2 = tmp_path / "interview_part2.wav"
        template = "{first_stem}_merged"
        res = render_merge_filename_template(template, [p1, p2], ".wav")
        assert res == "interview_merged.wav"

    def test_render_cut_without_label(self):
        tr = TimeRange(start_seconds=64.0, end_seconds=125.0)  # 00h01m04s - 00h02m05s
        res = render_cut_filename_template(None, "speech.mp3", 1, tr, ".mp3")
        assert res == "speech_00h01m04s-00h02m05s.mp3"

    def test_render_cut_with_label(self):
        tr = TimeRange(start_seconds=3600.0, end_seconds=3900.0, label="Interview Part")
        res = render_cut_filename_template(None, "podcast.wav", 2, tr, ".flac")
        assert res == "podcast_01h00m00s-01h05m00s_Interview_Part.flac"

    def test_render_cut_to_end(self):
        tr = TimeRange(start_seconds=7200.0, end_seconds=None, is_to_end=True, label="Outro")
        res = render_cut_filename_template(None, "stream.m4a", 5, tr, ".m4a")
        assert res == "stream_02h00m00s-end_Outro.m4a"


class TestCollisionResolution:
    def test_resolves_when_file_exists(self, tmp_path: Path):
        orig = tmp_path / "recording.flac"
        orig.write_text("dummy")

        candidate = resolve_filename_collision(orig)
        assert candidate == tmp_path / "recording_2.flac"

        # Create recording_2.flac
        candidate.write_text("dummy 2")
        candidate3 = resolve_filename_collision(orig)
        assert candidate3 == tmp_path / "recording_3.flac"

    def test_resolves_dotted_date_filename(self, tmp_path: Path):
        orig = tmp_path / "27.10.2026-28.10.2026.flac"
        orig.write_text("dummy")

        candidate = resolve_filename_collision(orig)
        # Suffix must stay .flac, date must NOT be cut
        assert candidate.name == "27.10.2026-28.10.2026_2.flac"
