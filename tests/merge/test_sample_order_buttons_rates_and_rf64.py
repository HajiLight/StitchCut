"""Correct data through the processing pipeline (A).
"""

from __future__ import annotations

from pathlib import Path
import struct
import subprocess
import wave

from PySide6.QtWidgets import QApplication

from stitchcut.core.models import (
    CutTaskConfig,
    MergeTaskConfig,
    TimeRange,
)
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.ffmpeg_builder import (
    build_cut_command,
    build_merge_command,
)
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.media_files import write_wav
from tests.qt_wait import wait_for_merge_files


# ===========================================================================
# A1: Kolejność i zawartość po scaleniu (5 plików z sygnaturami)
# ===========================================================================

class TestMergeOrder:
    """Verifies that merged files contain exact PCM sample ordering as configured."""

    def test_a_merge_keeps_the_order_set_by_hand_sample_by_sample(
        self, tmp_path: Path, independent_verifier
    ):
        """5 distinct audio files reordered manually must produce PCM matching table order."""
        # Generate 5 small 16-bit mono WAV files with distinct DC/constant sample values
        sample_rate = 8000
        n_samples_per_file = 800  # 0.1s each
        files: list[Path] = []
        signatures = [1111, 2222, 3333, 4444, 5555]

        for idx, sig in enumerate(signatures, start=1):
            p = tmp_path / f"track_{idx}.wav"
            with wave.open(str(p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                raw_data = struct.pack(f"<{n_samples_per_file}h", *([sig] * n_samples_per_file))
                wf.writeframes(raw_data)
            files.append(p)

        # Setup MergeView with files in initial order [1, 2, 3, 4, 5]
        qm = QueueManager(config_dir=tmp_path / "queue_cfg")
        view = MergeView(queue_manager=qm)
        view.set_files(files)
        wait_for_merge_files(view)

        # Reorder manually in UI: move row 4 (track_5) up to row 0
        view.table_files.selectRow(4)
        for _ in range(4):
            view._on_move_up_clicked()

        current_files = view.get_files()
        assert current_files[0].name == "track_5.wav"

        # Build merge command and execute
        out_path = tmp_path / "merged_a1.wav"
        cfg = MergeTaskConfig(
            input_paths=tuple(current_files),
            output_path=out_path,
        )
        cmd = build_merge_command(cfg, temp_dir=tmp_path)
        res = subprocess.run(cmd.args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)

        # Read samples directly using independent verifier
        samples = independent_verifier["read_wav_samples"](out_path)
        expected_signatures = [5555, 1111, 2222, 3333, 4444]

        # Check that samples in output strictly follow the reordered sequence
        for block_idx, expected_sig in enumerate(expected_signatures):
            start = block_idx * n_samples_per_file
            end = start + n_samples_per_file
            block = samples[start:end]
            assert all(s == expected_sig for s in block), (
                f"Block {block_idx} did not match expected signature {expected_sig}"
            )


# ===========================================================================
# A2: Permutacje i duplikaty
# ===========================================================================

class TestMergeButtons:
    """Tests reverse order, single file, and duplicate file handling."""


    def test_one_file_cannot_be_merged(self, tmp_path: Path):
        """Single file properly disables merge buttons in MergeView."""
        p = tmp_path / "single.wav"
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(b"\x00" * 1600)

        qm = QueueManager(config_dir=tmp_path / "queue_cfg")
        view = MergeView(queue_manager=qm)
        view.set_files([p])
        wait_for_merge_files(view)

        assert not view.btn_merge_now.isEnabled()
        assert not view.btn_add_to_queue.isEnabled()

    def test_two_files_can_be_merged(self, tmp_path: Path):
        """Two distinct files are both added and enable merge buttons."""
        p1 = tmp_path / "song1.wav"
        p2 = tmp_path / "song2.wav"
        for p in [p1, p2]:
            with wave.open(str(p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(8000)
                wf.writeframes(b"\x00" * 1600)

        qm = QueueManager(config_dir=tmp_path / "queue_cfg")
        view = MergeView(queue_manager=qm)
        view.add_files([p1, p2])
        # Metadata probing runs in the background; wait for it (test-side only).
        import time
        deadline = time.monotonic() + 15.0
        while view._probing_paths and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        QApplication.processEvents()

        assert len(view.get_files()) == 2
        assert view.btn_merge_now.isEnabled()


# ===========================================================================
# A5: Różne parametry próbkowania i kanałów
# ===========================================================================

class TestMixedSampleRates:
    """Verifies behavior when merging mixed parameters (mono 22050, stereo 48000, mono 44100)."""

    def test_a_resampled_wav_merge_passes_the_check(self, tmp_path: Path):
        """A resampled WAV merge passes the check.

        Earlier: validate_merged_file naively sums sample counts across differing sample rates."""
        f1 = tmp_path / "f1_22050.wav"
        f2 = tmp_path / "f2_48000.wav"
        f3 = tmp_path / "f3_44100.wav"
        out = tmp_path / "merged_a5.wav"

        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=440:r=22050:d=2", "-ac", "1", str(f1)], check=True, capture_output=True)
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=880:r=48000:d=3", "-ac", "2", str(f2)], check=True, capture_output=True)
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=1320:r=44100:d=4", "-ac", "1", str(f3)], check=True, capture_output=True)

        # Build and run the merge command generated by application
        cfg = MergeTaskConfig(input_paths=(f1, f2, f3), output_path=out)
        cmd = build_merge_command(cfg, temp_dir=tmp_path)
        subprocess.run(cmd.args, check=True, capture_output=True)

        assert out.exists()

        # Run application's own validator
        val_res = validate_merged_file(out, [f1, f2, f3])

        # EXPECTED BEHAVIOR: Validator should recognize differing sample rates and validate
        # based on total duration (9.0s) rather than summing raw samples from mismatched sample rates.
        # Earlier: Fails with "Sample count mismatch in merged WAV: measured 198450 samples, expected sum of 364500 samples"
        assert val_res.is_valid, f"Validator falsely rejected valid merged WAV: {val_res.error_message}"

    def test_a_wav_merge_at_one_sample_rate_passes_the_check(self, tmp_path: Path):
        """validate_merged_file correctly passes when inputs share sample rate."""
        f1 = tmp_path / "c1.wav"
        f2 = tmp_path / "c2.wav"
        out = tmp_path / "c_out.wav"

        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=440:r=44100:d=2", "-ac", "1", str(f1)], check=True, capture_output=True)
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=880:r=44100:d=3", "-ac", "1", str(f2)], check=True, capture_output=True)

        cfg = MergeTaskConfig(input_paths=(f1, f2), output_path=out)
        cmd = build_merge_command(cfg, temp_dir=tmp_path)
        subprocess.run(cmd.args, check=True, capture_output=True)

        val_res = validate_merged_file(out, [f1, f2])
        assert val_res.is_valid, f"Control failed: {val_res.error_message}"
        assert val_res.duration == 5.0


# ===========================================================================
# A10: Duże pliki i RF64
# ===========================================================================

class TestRf64:
    """Verifies that RF64 auto mode is always present for WAV outputs and not for FLAC/MP3."""

    def test_every_wav_command_allows_rf64(self, tmp_path: Path):
        """WAV commands include -rf64 auto."""
        src = write_wav(tmp_path / "in.wav")  # a merge input must be readable
        out_wav = tmp_path / "out.wav"
        out_flac = tmp_path / "out.flac"
        out_mp3 = tmp_path / "out.mp3"

        # Merge commands
        cmd_wav = build_merge_command(MergeTaskConfig((src,), out_wav))
        assert "-rf64" in cmd_wav.args
        rf64_idx = cmd_wav.args.index("-rf64")
        assert cmd_wav.args[rf64_idx + 1] == "auto"

        cmd_flac = build_merge_command(MergeTaskConfig((src,), out_flac))
        assert "-rf64" not in cmd_flac.args

        cmd_mp3 = build_merge_command(MergeTaskConfig((src,), out_mp3))
        assert "-rf64" not in cmd_mp3.args

        # Cut commands
        cfg_cut_wav = CutTaskConfig(src, TimeRange(0, 1), out_wav)
        cut_cmd_wav = build_cut_command(cfg_cut_wav)
        assert "-rf64" in cut_cmd_wav.args

        cfg_cut_flac = CutTaskConfig(src, TimeRange(0, 1), out_flac)
        cut_cmd_flac = build_cut_command(cfg_cut_flac)
        assert "-rf64" not in cut_cmd_flac.args
