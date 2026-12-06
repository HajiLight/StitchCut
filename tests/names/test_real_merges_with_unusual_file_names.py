"""Real merges and cuts of files with dots, Polish letters and double extensions in their names."""

from __future__ import annotations

from pathlib import Path

from stitchcut.core.filename_utils import (
    ensure_media_extension,
    get_stem_without_media_extension,
    resolve_filename_collision,
    sanitize_filename,
)


class TestUnusualFileNames:
    """Filenames with multiple dots, Polish diacritics, apostrophes, quotes, spaces, and Windows reserved names."""

    def test_multi_dotted_dates_and_subversions(self) -> None:
        """Filenames with multiple dots representing dates and versioning must not lose stem."""
        name = "nagranie.zebrania.z.dnia.27.10.2026.wersja.2.0.koncowa"
        assert ensure_media_extension(name, ".flac") == "nagranie.zebrania.z.dnia.27.10.2026.wersja.2.0.koncowa.flac"
        assert ensure_media_extension(name + ".wav", ".flac") == "nagranie.zebrania.z.dnia.27.10.2026.wersja.2.0.koncowa.flac"
        assert get_stem_without_media_extension(name + ".wav") == name

    def test_polish_diacritics_and_special_characters(self) -> None:
        """Polish letters (ąćęłńóśźż ĄĆĘŁŃÓŚŹŻ) and apostrophes must be preserved."""
        name = "  Zażółć gęślą jaźń - O'Connor i Łódź (część 1)  "
        ext_result = ensure_media_extension(name, "WAV")
        assert ext_result == "Zażółć gęślą jaźń - O'Connor i Łódź (część 1).wav"

        sanitized = sanitize_filename(name)
        assert "Zażółć" in sanitized
        assert "O'Connor" in sanitized


    def test_double_extensions_and_archive_names(self) -> None:
        """Filenames like backup.tar.gz.mp3 must correctly replace only the media extension."""
        assert ensure_media_extension("backup.tar.gz.mp3", ".flac") == "backup.tar.gz.flac"
        assert get_stem_without_media_extension("backup.tar.gz.mp3") == "backup.tar.gz"

    def test_collision_resolution_on_multi_dotted_filename(self, tmp_path: Path) -> None:
        """Collision resolution (_2, _3) must preserve dotted dates and not truncate at internal dots."""
        file1 = tmp_path / "01.01.2026-02.01.2026.flac"
        file1.touch()
        c2 = resolve_filename_collision(file1)
        assert c2.name == "01.01.2026-02.01.2026_2.flac"
        c2.touch()
        c3 = resolve_filename_collision(file1)
        assert c3.name == "01.01.2026-02.01.2026_3.flac"
