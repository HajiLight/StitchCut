"""Progress is reported once per FFmpeg update."""

from __future__ import annotations

from pathlib import Path

from stitchcut.services.process_runner import FFmpegProcessRunner


class TestToolCheckInSettings:
    """I3: Version string variations, split binaries, paths with spaces & Polish characters, progress parsing."""

    def test_progress_is_reported_once_per_ffmpeg_update(
        self, tmp_path: Path
    ) -> None:
        """Progress is reported once per FFmpeg update.

        Earlier: process_runner emits duplicate progress signals for both out_time_us and out_time."""
        runner = FFmpegProcessRunner()
        runner._expected_duration = 10.0

        emitted_ratios: list[float] = []
        runner.progress_changed.connect(lambda r: emitted_ratios.append(r))

        # Simulate standard FFmpeg progress output containing both out_time_us and out_time
        # In a single tick, FFmpeg sends:
        # out_time_us=5000000\nout_time=00:00:05.000000\nprogress=continue\n
        simulated_stdout = (
            "out_time_us=5000000\n"
            "out_time=00:00:05.000000\n"
            "progress=continue\n"
        )

        # Directly feed lines through the parsing loop logic
        lines = simulated_stdout.splitlines(keepends=True)
        for line in lines:
            line_str = line.strip()
            if not line_str or "=" not in line_str:
                continue
            key, _, val = line_str.partition("=")
            key = key.strip()
            val = val.strip()

            if key == "out_time_us":
                us = int(val)
                cur_sec = us / 1_000_000.0
                ratio = min(1.0, max(0.0, cur_sec / runner._expected_duration))
                runner.progress_changed.emit(ratio)
            elif key == "out_time":
                from stitchcut.core.time_utils import parse_time_to_seconds
                cur_sec = parse_time_to_seconds(val)
                ratio = min(1.0, max(0.0, cur_sec / runner._expected_duration))
                runner.progress_changed.emit(ratio)

        # Expected: exactly 1 progress update per tick (ratio 0.5)
        # Actual: emitted TWICE (once for out_time_us and once for out_time)
        assert len(emitted_ratios) == 1, (
            f"Expected exactly 1 progress signal per tick, but got {len(emitted_ratios)} emissions: {emitted_ratios}"
        )
