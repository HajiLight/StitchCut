"""A WAV without samples."""

from __future__ import annotations

import struct
from pathlib import Path

from stitchcut.core.audio_metadata import probe_media_file


class TestInputFiles:
    """Tests special containers and handling of corrupted or unreadable inputs."""


    def test_a_wav_without_samples_has_zero_length(self, tmp_path: Path):
        """WAV with 0 data chunk size is probed safely with duration 0.0 without crash."""
        p = tmp_path / "zero_samples.wav"
        fmt_chunk = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, 44100, 88200, 2, 16)
        data_chunk = struct.pack("<4sI", b"data", 0)
        riff_size = 4 + len(fmt_chunk) + len(data_chunk)
        riff_header = struct.pack("<4sI4s", b"RIFF", riff_size, b"WAVE")
        p.write_bytes(riff_header + fmt_chunk + data_chunk)

        meta = probe_media_file(p)
        assert meta.duration == 0.0
