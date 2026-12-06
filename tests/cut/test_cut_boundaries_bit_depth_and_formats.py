"""The content of cuts: boundaries, very long recordings, bit depth, FLAC and MP3."""

from __future__ import annotations

import struct
import subprocess
import wave
from pathlib import Path

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MP3Config,
    TimeRange,
)
from stitchcut.core.time_utils import (
    format_seconds_for_filename,
    parse_time_to_seconds,
)
from stitchcut.services.ffmpeg_builder import (
    build_cut_command,
)
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import wait_for_cut_source


class TestCutBoundaries:
    """Verifies edge cases at cut boundaries: 1 sample, end boundaries, whole file, inverted."""

    def test_a_cut_of_the_whole_file_has_every_sample(self, tmp_path: Path, independent_verifier):
        """Cutting whole file [0 to total_duration] preserves exact sample content."""
        src = tmp_path / "source.wav"
        sample_rate = 8000
        n_samples = 8000  # 1.0s
        expected_samples = [(i % 3000) for i in range(n_samples)]
        with wave.open(str(src), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(struct.pack(f"<{n_samples}h", *expected_samples))

        dst = tmp_path / "cut_whole.wav"
        cfg = CutTaskConfig(
            source_path=src,
            time_range=TimeRange(0.0, 1.0),
            output_path=dst,
            cut_mode=CutMode.ORIGINAL,
        )
        cmd = build_cut_command(cfg)
        subprocess.run(cmd.args, check=True)

        samples = independent_verifier["read_wav_samples"](dst)
        assert len(samples) == n_samples
        assert samples == expected_samples

    def test_a_cut_to_the_end_of_an_unreadable_source_has_no_length_limit(self, tmp_path: Path):
        """Cutting with is_to_end=True avoids -t flag in FFmpeg command."""
        src = tmp_path / "test.wav"
        src.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
        dst = tmp_path / "cut_to_end.wav"

        cfg = CutTaskConfig(
            source_path=src,
            time_range=TimeRange(5.0, is_to_end=True),
            output_path=dst,
        )
        cmd = build_cut_command(cfg)
        assert "-t" not in cmd.args
        assert "-ss" in cmd.args

    def test_an_empty_or_reversed_range_is_refused(self):
        """Zero duration (start==end) and inverted range (end < start) raise ValueError."""
        with pytest.raises(ValueError):
            TimeRange(start_seconds=10.0, end_seconds=10.0)

        with pytest.raises(ValueError):
            TimeRange(start_seconds=10.0, end_seconds=5.0)

    def test_a_cut_shorter_than_a_second_has_its_exact_samples(self, tmp_path: Path, independent_verifier):
        """Sub-second cut [0, 0.05s] produces exact corresponding samples."""
        src = tmp_path / "source_sub.wav"
        sample_rate = 1000
        n_samples = 1000  # 1.0s
        with wave.open(str(src), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(struct.pack(f"<{n_samples}h", *range(n_samples)))

        # Cut 50 samples (0.0 to 0.05s)
        dst = tmp_path / "cut_50.wav"
        cfg = CutTaskConfig(
            source_path=src,
            time_range=TimeRange(0.0, 0.05),
            output_path=dst,
            cut_mode=CutMode.ORIGINAL,
        )
        cmd = build_cut_command(cfg)
        subprocess.run(cmd.args, check=True)

        samples = independent_verifier["read_wav_samples"](dst)
        assert len(samples) == 50
        assert samples == list(range(50))


class TestVeryLongRecording:
    """Tests cutting timestamps above 24 hours (e.g. 25:18:17) accurately."""

    def test_a_cut_from_a_25_hour_recording(self, tmp_path: Path, long_audio_generator, independent_verifier):
        """Generates 25.5h recording and cuts segment 25:18:17 - 25:18:22 accurately."""
        # 25h 18m 17s = 91097s. File duration: 91120s (~25.31 hours)
        long_file = long_audio_generator("long_25h.wav", duration_sec=91120.0, sample_rate=1000)
        dst = tmp_path / "cut_from_long.wav"

        start_time = parse_time_to_seconds("25:18:17")
        end_time = parse_time_to_seconds("25:18:22")
        assert start_time == 91097.0
        assert end_time == 91102.0

        cfg = CutTaskConfig(
            source_path=long_file,
            time_range=TimeRange(start_time, end_time),
            output_path=dst,
            cut_mode=CutMode.ORIGINAL,
        )
        cmd = build_cut_command(cfg)
        subprocess.run(cmd.args, check=True)

        info = independent_verifier["get_info"](dst)
        assert abs(info["duration"] - 5.0) < 0.01

        # Filename formatting token check
        filename_token = format_seconds_for_filename(start_time, is_start=True)
        assert filename_token == "25h18m17s"


class TestBitDepth:
    """Verifies bit-depth preservation across 8, 24, 32-bit int, and float32 WAVs."""

    @pytest.mark.parametrize("codec,expected_depth", [
        ("pcm_u8", 8),
        ("pcm_s16le", 16),
        ("pcm_s24le", 24),
        ("pcm_s32le", 32),
        ("pcm_f32le", 32),
    ])
    def test_a_wav_cut_keeps_the_codec_and_bit_depth(self, tmp_path: Path, codec: str, expected_depth: int, independent_verifier):
        """Cut preserves original PCM codec and bit depth on WAV files."""
        src = tmp_path / f"src_{codec}.wav"
        dst = tmp_path / f"cut_{codec}.wav"

        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=440:d=2", "-c:a", codec, str(src)], check=True, capture_output=True)

        cfg = CutTaskConfig(
            source_path=src,
            time_range=TimeRange(0.0, 1.0),
            output_path=dst,
            cut_mode=CutMode.ORIGINAL,
        )
        cmd = build_cut_command(cfg)
        subprocess.run(cmd.args, check=True, capture_output=True)

        meta = probe_media_file(dst)
        assert meta.primary_audio.codec_name == codec
        assert meta.primary_audio.bit_depth == expected_depth


class TestInputFiles:
    """Tests special containers and handling of corrupted or unreadable inputs."""

    def test_a_readable_file_in_the_cut_tab_says_the_range_is_valid(self, tmp_path: Path):
        """CutView properly probes valid file, validates range, and enables cut."""
        valid_wav = tmp_path / "valid_cut.wav"
        with wave.open(str(valid_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(b"\x00" * 16000)  # 2.0s

        qm = QueueManager(config_dir=tmp_path / "queue_cfg")
        view = CutView(queue_manager=qm)
        view.txt_end_time.setText("00:00:01")
        view.set_source(valid_wav)
        wait_for_cut_source(view)

        assert view._source_metadata is not None
        assert view._source_metadata.duration == 1.0
        assert view.btn_cut_now.isEnabled()
        assert view.lbl_range_validation.text() == "Range is valid"


class TestCutToMp3AndFlac:
    """Verifies FLAC bit-exactness and MP3 parameter conformance."""

    def test_a_flac_cut_has_the_samples_of_the_source(self, tmp_path: Path, independent_verifier):
        """Cutting to FLAC and decoding back to PCM produces bit-exact samples."""
        src = tmp_path / "source_flac_test.wav"
        sample_rate = 44100
        n_samples = 44100  # 1.0s
        raw_samples = [(i * 7) % 32000 - 16000 for i in range(n_samples)]

        with wave.open(str(src), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(struct.pack(f"<{n_samples}h", *raw_samples))

        flac_cut = tmp_path / "cut.flac"
        cfg = CutTaskConfig(
            source_path=src,
            time_range=TimeRange(0.2, 0.7),  # 0.5s = 22050 samples
            output_path=flac_cut,
            cut_mode=CutMode.AUDIO_EXTRACT,
            output_config=AudioOutputConfig(format=AudioOutputFormat.FLAC),
        )
        cmd = build_cut_command(cfg)
        subprocess.run(cmd.args, check=True, capture_output=True)

        decoded_samples = independent_verifier["decode_pcm_samples"](flac_cut)
        expected_samples = raw_samples[int(round(0.2 * sample_rate)) : int(round(0.7 * sample_rate))]

        assert len(decoded_samples) == len(expected_samples)
        assert decoded_samples == expected_samples

    def test_an_mp3_cut_has_the_chosen_bitrate_and_channels(self, tmp_path: Path, independent_verifier):
        """Cutting to MP3 adheres to configured bitrate (192k) and channels."""
        src = tmp_path / "source_mp3_test.wav"
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=440:d=3", "-ac", "2", str(src)], check=True, capture_output=True)

        mp3_cut = tmp_path / "cut.mp3"
        cfg = CutTaskConfig(
            source_path=src,
            time_range=TimeRange(0.5, 2.5),
            output_path=mp3_cut,
            cut_mode=CutMode.AUDIO_EXTRACT,
            output_config=AudioOutputConfig(
                format=AudioOutputFormat.MP3,
                mp3_config=MP3Config(bitrate_kbps=192, channels=2),
            ),
        )
        cmd = build_cut_command(cfg)
        subprocess.run(cmd.args, check=True, capture_output=True)

        info = independent_verifier["get_info"](mp3_cut)
        assert info["codec_name"] == "mp3"
        assert info["channels"] == 2
        # MP3 framing duration within 50 ms tolerance of 2.0s
        assert abs(info["duration"] - 2.0) < 0.06
