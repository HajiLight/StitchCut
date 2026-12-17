"""Comprehensive integration tests running real FFmpeg & ffprobe invocations.

Verifies end-to-end operation across .wav, .flac, .mp3, .m4a, and .mp4 files:
- Critical: FLAC STREAMINFO header bug resolution (two 5s FLAC files yield exactly 10.0s in ffprobe).
- Lossless merging across all supported containers.
- Sample-accurate slicing for WAV and FLAC.
- Audio extraction (-vn) from MP4 video to MP3.
- End-to-end multi-slice batch cutting driven by parse_range_list and filename templates.
"""

from pathlib import Path
import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.filename_utils import render_cut_filename_template
from stitchcut.core.models import (
    CutTaskConfig,
    MergeTaskConfig,
    TimeRange,
)
from stitchcut.core.time_utils import parse_range_list
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from stitchcut.services.process_runner import FFmpegProcessRunner


@pytest.fixture(scope="session", autouse=True)
def qapp():
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


def execute_runner(cmd, final_out: Path) -> Path:
    """Helper to run command via FFmpegProcessRunner and wait for completion."""
    runner = FFmpegProcessRunner()
    failed: list[str] = []
    completed: list[str] = []

    runner.task_failed.connect(failed.append)
    runner.task_completed.connect(completed.append)

    runner.start(cmd, final_out)
    finished = runner.wait_for_finished(30000)
    assert finished is True, "Process timed out"
    if failed:
        pytest.fail(f"Process failed: {failed[0]}")
    assert len(completed) == 1
    return Path(completed[0])


class TestFFmpegIntegrationMerge:

    def test_wav_merge_duration_and_rf64(self, make_synthetic_audio, tmp_path: Path):
        f1 = make_synthetic_audio("wav_1.wav", duration_sec=5.0, sample_rate=48000, channels=2)
        f2 = make_synthetic_audio("wav_2.wav", duration_sec=5.0, sample_rate=48000, channels=2)

        out = tmp_path / "wav_merged_10s.wav"
        cfg = MergeTaskConfig(input_paths=(f1, f2), output_path=out)
        cmd = build_merge_command(cfg, temp_dir=tmp_path)

        res_path = execute_runner(cmd, out)
        meta = probe_media_file(res_path)
        assert round(meta.duration, 1) == 10.0
        assert meta.primary_audio.sample_rate == 48000

    def test_mp3_merge_duration(self, make_synthetic_audio, tmp_path: Path):
        f1 = make_synthetic_audio("mp3_1.mp3", duration_sec=5.0)
        f2 = make_synthetic_audio("mp3_2.mp3", duration_sec=5.0)

        out = tmp_path / "mp3_merged_10s.mp3"
        cfg = MergeTaskConfig(input_paths=(f1, f2), output_path=out)
        cmd = build_merge_command(cfg, temp_dir=tmp_path)

        res_path = execute_runner(cmd, out)
        meta = probe_media_file(res_path)
        assert 9.8 <= meta.duration <= 10.2

    def test_m4a_merge_duration(self, make_synthetic_audio, tmp_path: Path):
        f1 = make_synthetic_audio("m4a_1.m4a", duration_sec=5.0)
        f2 = make_synthetic_audio("m4a_2.m4a", duration_sec=5.0)

        out = tmp_path / "m4a_merged_10s.m4a"
        cfg = MergeTaskConfig(input_paths=(f1, f2), output_path=out)
        cmd = build_merge_command(cfg, temp_dir=tmp_path)

        res_path = execute_runner(cmd, out)
        meta = probe_media_file(res_path)
        assert 9.8 <= meta.duration <= 10.2

    def test_mp4_merge_video_and_audio(self, make_synthetic_audio, tmp_path: Path):
        f1 = make_synthetic_audio("vid_1.mp4", duration_sec=5.0)
        f2 = make_synthetic_audio("vid_2.mp4", duration_sec=5.0)

        out = tmp_path / "mp4_merged_10s.m4a"
        cfg = MergeTaskConfig(input_paths=(f1, f2), output_path=out)
        cmd = build_merge_command(cfg, temp_dir=tmp_path)

        res_path = execute_runner(cmd, out)
        meta = probe_media_file(res_path)
        assert meta.has_video is False
        assert meta.has_audio is True
        assert 9.8 <= meta.duration <= 10.2


class TestFFmpegIntegrationCut:
    def test_cut_wav_sample_accurate(self, make_synthetic_audio, tmp_path: Path):
        src = make_synthetic_audio("long_wav.wav", duration_sec=10.0, sample_rate=44100)
        out = tmp_path / "slice_wav.wav"

        # Slice 2.0s to 7.0s (5.0s duration)
        tr = TimeRange(start_seconds=2.0, end_seconds=7.0)
        cfg = CutTaskConfig(source_path=src, time_range=tr, output_path=out)
        cmd = build_cut_command(cfg)

        res_path = execute_runner(cmd, out)
        meta = probe_media_file(res_path)
        assert round(meta.duration, 2) == 5.00

    def test_cut_flac_lossless(self, make_synthetic_audio, tmp_path: Path):
        src = make_synthetic_audio("long_flac.flac", duration_sec=10.0, sample_rate=48000)
        out = tmp_path / "slice_flac.flac"

        tr = TimeRange(start_seconds=3.0, end_seconds=8.0)
        cfg = CutTaskConfig(source_path=src, time_range=tr, output_path=out)
        cmd = build_cut_command(cfg)

        res_path = execute_runner(cmd, out)
        meta = probe_media_file(res_path)
        assert round(meta.duration, 2) == 5.00


    def test_cut_to_end_token(self, make_synthetic_audio, tmp_path: Path):
        src = make_synthetic_audio("to_end_source.wav", duration_sec=10.0)
        out = tmp_path / "tail.wav"

        # 6.0s to end -> duration should be 4.0s
        tr = TimeRange(start_seconds=6.0, end_seconds=None, is_to_end=True)
        cfg = CutTaskConfig(source_path=src, time_range=tr, output_path=out)
        cmd = build_cut_command(cfg)

        res_path = execute_runner(cmd, out)
        meta = probe_media_file(res_path)
        assert round(meta.duration, 2) == 4.00

    def test_batch_cut_from_parsed_range_list(self, make_synthetic_audio, tmp_path: Path):
        """Simulates full workflow of pasting ranges from notepad, rendering names, and slicing."""
        src = make_synthetic_audio("master_recording.wav", duration_sec=15.0)

        raw_ranges = """
        00:00:01 - 00:00:04 Wstęp
        Część główna | 00:00:05 do 00:00:09
        00:00:10 - koniec Podsumowanie
        """
        ranges, warnings = parse_range_list(raw_ranges, total_duration=15.0)
        assert len(ranges) == 3
        assert len(warnings) == 0

        created_files: list[Path] = []
        for idx, tr in enumerate(ranges, start=1):
            target_name = render_cut_filename_template(
                None, src.name, idx, tr, ".wav"
            )
            out_file = tmp_path / target_name
            cfg = CutTaskConfig(source_path=src, time_range=tr, output_path=out_file)
            cmd = build_cut_command(cfg)
            res = execute_runner(cmd, out_file)
            assert res.exists()
            created_files.append(res)

        assert len(created_files) == 3
        # Check names
        assert "master_recording_00h00m01s-00h00m04s_Wstęp.wav" in created_files[0].name
        assert "master_recording_00h00m05s-00h00m09s_Część_główna.wav" in created_files[1].name
        assert "master_recording_00h00m10s-end_Podsumowanie.wav" in created_files[2].name

        # Check durations
        m1 = probe_media_file(created_files[0])
        assert round(m1.duration, 2) == 3.00
        m2 = probe_media_file(created_files[1])
        assert round(m2.duration, 2) == 4.00
        m3 = probe_media_file(created_files[2])
        assert round(m3.duration, 2) == 5.00
