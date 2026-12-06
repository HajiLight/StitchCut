"""Text from file names in the Merge tab and in the concat list of FFmpeg."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from stitchcut.core.models import (
    MergeTaskConfig,
)
from stitchcut.services.ffmpeg_builder import (
    build_merge_command,
    generate_concat_file,
)
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView


def test_html_in_a_custom_merge_name_is_shown_as_plain_text(tmp_path: Path) -> None:
    """HTML in a custom merge name is shown as plain text.

    Earlier: MergeView.lbl_preview auto-parses HTML tags in custom user name."""
    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)
    try:
        # Simulate user entering HTML tags in custom name
        mv.combo_template.setCurrentIndex(3)  # Custom Name
        mv.txt_custom_name.setText("<b>CustomBold</b>")

        # Check if textFormat is set to PlainText to prevent rich text interpretation
        assert mv.lbl_preview.textFormat() == Qt.TextFormat.PlainText, (
            f"Expected lbl_preview textFormat to be Qt.TextFormat.PlainText, but got {mv.lbl_preview.textFormat()} "
            f"(AutoText allows HTML tag interpretation)"
        )
    finally:
        mv.close()


def test_html_in_a_merge_error_is_shown_as_plain_text(tmp_path: Path) -> None:
    """HTML in a merge error is shown as plain text.

    Earlier: MergeView.lbl_status auto-parses HTML in error messages."""
    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)
    try:
        assert mv.lbl_status.textFormat() == Qt.TextFormat.PlainText, (
            f"Expected lbl_status textFormat to be Qt.TextFormat.PlainText, but got {mv.lbl_status.textFormat()}"
        )
    finally:
        mv.close()


def test_a_path_with_a_newline_is_refused_in_the_concat_list(tmp_path: Path) -> None:
    """generate_concat_file rejects paths with newlines."""
    bad_path = Path("path_with_\n_newline.wav")
    with pytest.raises(ValueError, match="newline"):
        generate_concat_file([bad_path], tmp_path)


def test_apostrophes_and_polish_letters_survive_the_concat_list(tmp_path: Path) -> None:
    """Concat demuxer handles apostrophes and Unicode Polish characters."""
    p1 = tmp_path / "test_O'Connor.wav"
    p2 = tmp_path / "test_zażółć_gęślą_jaźń.wav"

    # Create synthetic audio
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=d=0.2", "-c:a", "pcm_s16le", str(p1)], check=True, capture_output=True)
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=d=0.2", "-c:a", "pcm_s16le", str(p2)], check=True, capture_output=True)

    concat_file = generate_concat_file([p1, p2], tmp_path)
    out_file = tmp_path / "out_concat_safe.wav"

    res = subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file), "-c", "copy", str(out_file)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"FFmpeg concat failed on safe characters: {res.stderr}"
    assert out_file.exists() and out_file.stat().st_size > 0


def test_videos_merged_with_one_without_sound_make_a_video(tmp_path: Path) -> None:
    """Videos merged with one without sound make a video.

    Earlier: Merging video without audio using filter_complex crashes FFmpeg."""
    v1_no_audio = tmp_path / "v1_no_audio.mp4"
    v2_no_audio = tmp_path / "v2_no_audio.mp4"

    # Create video without audio
    cmd_v1 = ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=blue:s=160x120:d=0.5", "-c:v", "libx264", "-an", str(v1_no_audio)]
    cmd_v2 = ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=green:s=160x120:d=0.5", "-c:v", "libx264", "-an", str(v2_no_audio)]
    subprocess.run(cmd_v1, check=True, capture_output=True)
    subprocess.run(cmd_v2, check=True, capture_output=True)

    out_merged = tmp_path / "merged_out.mp4"
    cfg = MergeTaskConfig(
        input_paths=(v1_no_audio, v2_no_audio),
        output_path=out_merged,
        use_filter_complex=True,
    )
    cmd = build_merge_command(cfg)

    # Execute generated FFmpeg command
    res = subprocess.run(cmd.args, capture_output=True, text=True)
    assert res.returncode == 0, (
        f"FFmpeg crashed on video without audio! Error: {res.stderr[-300:]}"
    )
