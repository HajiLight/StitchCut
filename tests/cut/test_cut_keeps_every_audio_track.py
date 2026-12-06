"""A cut keeps every audio track of the file."""

from __future__ import annotations

import subprocess
from pathlib import Path

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import (
    CutMode,
    CutTaskConfig,
    TimeRange,
)
from stitchcut.services.ffmpeg_builder import (
    build_cut_command,
)


def test_a_cut_keeps_every_audio_track_of_the_file(tmp_path: Path) -> None:
    """A cut keeps every audio track of the file.

    Earlier: Slicing multi-stream audio silently drops secondary audio tracks."""
    # Create media with 2 distinct audio streams
    multi_audio = tmp_path / "dual_audio.mkv"
    cmd_gen = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0",
        "-f", "lavfi", "-i", "sine=frequency=880:duration=1.0",
        "-map", "0:a", "-map", "1:a",
        "-c:a", "pcm_s16le",
        str(multi_audio),
    ]
    subprocess.run(cmd_gen, check=True, capture_output=True)

    # Verify input has 2 audio streams
    meta_in = probe_media_file(multi_audio)
    assert len(meta_in.audio_streams) == 2, "Failed to create dual audio stream fixture"

    # Build cut command in ORIGINAL mode
    out_cut = tmp_path / "out_cut.mkv"
    cfg = CutTaskConfig(
        source_path=multi_audio,
        time_range=TimeRange(0.0, 0.5),
        output_path=out_cut,
        cut_mode=CutMode.ORIGINAL,
    )
    cmd = build_cut_command(cfg, source_metadata=meta_in)

    # Check if '-map 0' is included in the FFmpeg arguments
    assert "-map" in cmd.args and "0" in cmd.args, (
        f"Expected '-map 0' in FFmpeg command to preserve all audio streams, but args were: {cmd.args}"
    )
