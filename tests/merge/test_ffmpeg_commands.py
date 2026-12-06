"""Unit tests for FFmpeg argument building."""

from pathlib import Path

from stitchcut.core.models import (
    CutTaskConfig,
    MergeTaskConfig,
    TimeRange,
)
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from tests.media_files import write_wav


class TestFFmpegBuilderMerge:
    def test_wav_merged_through_the_filter_uses_rf64_auto_too(self, tmp_path: Path):
        """Files with other parameters go through a filter; a WAV over 4 GiB still needs RF64."""
        first = write_wav(tmp_path / "mono.wav", channels=1)
        second = write_wav(tmp_path / "stereo.wav", channels=2)
        cmd = build_merge_command(
            MergeTaskConfig(input_paths=(first, second), output_path=tmp_path / "wynik.wav", use_filter_complex=True),
            temp_dir=tmp_path,
        )
        assert "-filter_complex" in cmd.args
        assert cmd.args[cmd.args.index("-rf64") + 1] == "auto"

    def test_flac_merge_enforces_reencoding_for_streaminfo(self, tmp_path: Path):
        f1 = tmp_path / "f1.flac"
        f2 = tmp_path / "f2.flac"
        f1.touch()
        f2.touch()

        out = tmp_path / "merged.flac"
        cfg = MergeTaskConfig(input_paths=(f1, f2), output_path=out)
        cmd = build_merge_command(cfg, temp_dir=tmp_path)

        # Must use -c:a flac, NOT -c copy
        assert "-c:a" in cmd.args
        assert "flac" in cmd.args
        assert "-c" not in cmd.args or cmd.args[cmd.args.index("-c") + 1] != "copy"
        assert "-progress" in cmd.args
        assert "pipe:1" in cmd.args
        assert cmd.concat_file_path is not None
        assert cmd.concat_file_path.exists()




class TestFFmpegBuilderCut:
    def test_cut_wav_preserves_source_pcm_codec(self, tmp_path: Path):
        src = tmp_path / "src_24bit.wav"
        out = tmp_path / "cut.wav"
        tr = TimeRange(start_seconds=10.0, end_seconds=25.0)
        cfg = CutTaskConfig(source_path=src, time_range=tr, output_path=out)

        # Mock metadata with pcm_s24le
        from stitchcut.core.models import AudioStreamInfo, MediaMetadata
        audio_info = AudioStreamInfo(
            index=0,
            codec_name="pcm_s24le",
            sample_rate=48000,
            channels=2,
            bit_depth=24,
        )
        meta = MediaMetadata(
            path=src,
            format_name="wav",
            duration=60.0,
            size_bytes=1000,
            audio_streams=(audio_info,),
        )

        cmd = build_cut_command(cfg, source_metadata=meta)
        # Read from a second before the range; the range itself is cut in the filter.
        assert cmd.args[cmd.args.index("-ss") + 1] == "9"
        assert "-t" not in cmd.args
        assert cmd.args[cmd.args.index("-af") + 1].startswith("atrim=start=1000000us:end=16000000us,")
        assert "-c:a" in cmd.args
        idx_ca = cmd.args.index("-c:a")
        assert cmd.args[idx_ca + 1] == "pcm_s24le"
        assert "-rf64" in cmd.args

    def test_cut_flac_uses_flac_codec(self, tmp_path: Path):
        src = tmp_path / "src.flac"
        out = tmp_path / "cut.flac"
        tr = TimeRange(start_seconds=5.0, end_seconds=15.0)
        cfg = CutTaskConfig(source_path=src, time_range=tr, output_path=out)

        cmd = build_cut_command(cfg)
        assert "-c:a" in cmd.args
        assert "flac" in cmd.args


    def test_cut_to_end_has_no_duration_flag(self, tmp_path: Path):
        src = tmp_path / "audio.mp3"
        out = tmp_path / "tail.mp3"
        tr = TimeRange(start_seconds=60.0, end_seconds=None, is_to_end=True)
        cfg = CutTaskConfig(source_path=src, time_range=tr, output_path=out)

        cmd = build_cut_command(cfg)
        assert "-ss" in cmd.args
        assert "-t" not in cmd.args
