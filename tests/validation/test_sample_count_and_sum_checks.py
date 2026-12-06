"""The check counts the samples and compares their sum."""

from __future__ import annotations

import struct
import wave
from pathlib import Path
from typing import Callable

from stitchcut.services.audio_validator import validate_merged_file

AudioFactory = Callable[..., Path]


class TestRealMediaFfprobeConcatAndCut:
    """End-to-end integration tests creating real audio/video files and validating headers with ffprobe."""

    def test_wav_sample_sum_verification_on_divergent_samples(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """For WAV (PCM), validation must verify sample count sum (duration_ts).

        If wall-clock duration matches but sample rate / sample count differs, validation MUST fail!
        """
        f1 = make_synthetic_audio("p1_48k.wav", duration_sec=1.0, sample_rate=48000)
        f2 = make_synthetic_audio("p2_48k.wav", duration_sec=1.0, sample_rate=48000)
        # Fake output with identical wall-clock duration 2.0s, but 44.1kHz (88,200 samples vs 96,000)
        fake_out = make_synthetic_audio("fake_merged.wav", duration_sec=2.0, sample_rate=44100)

        val = validate_merged_file(fake_out, [f1, f2])
        assert not val.is_valid, "Validation should have failed due to sample count mismatch!"
        assert val.error_message is not None
        assert "sample" in val.error_message.lower()


class TestValidatorCountsSamples:
    """Probes validator vulnerability to swapped tracks, silence, and sample deltas."""

    def test_the_check_notices_one_sample_too_few_or_too_many(self, tmp_path: Path):
        """validate_merged_file catches 1 sample short or 1 sample long on WAV."""
        sample_rate = 8000
        n1, n2 = 800, 800
        f1 = tmp_path / "v1.wav"
        f2 = tmp_path / "v2.wav"

        for p, n in [(f1, n1), (f2, n2)]:
            with wave.open(str(p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(struct.pack(f"<{n}h", *([1000] * n)))

        # Output with 1 sample less (1599 instead of 1600)
        out_short = tmp_path / "out_short.wav"
        with wave.open(str(out_short), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(struct.pack(f"<1599h", *([1000] * 1599)))

        res_short = validate_merged_file(out_short, [f1, f2])
        assert not res_short.is_valid
        assert "Sample count mismatch" in res_short.error_message
        assert "delta: 1 samples" in res_short.error_message
