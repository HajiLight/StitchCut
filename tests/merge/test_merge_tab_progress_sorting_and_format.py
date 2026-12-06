"""Behaviour of the views under load and with unusual files.

Each case was an earlier defect:
1. Dead Progress Bar Freeze Bug (0% -> 100%) during merge with conversion.
2. QFont::setPointSize <= 0 (-1) console warning and pixel-size stylesheet bugs.
3. Mixed audio parameters (22050Hz mono + 48000Hz stereo) and album cover (attached_pic) video false-positive.
4. Track number sorting (ASCII vs Natural sort: Track 1, Track 10, Track 2).
5. Missing Cancel button in MergeView / CutView during execution.
6. Missing target format persistence in MergeView across sessions.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import time
from typing import Callable

import pytest
from PySide6.QtWidgets import QApplication

from stitchcut.core.audio_metadata import compare_merge_compatibility, probe_media_file
from stitchcut.core.models import MergeTaskConfig
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files

AudioFactory = Callable[..., Path]


@pytest.fixture(scope="session", autouse=True)
def qapp() -> QApplication:
    """Ensure singleton QApplication in headless offscreen mode."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance()
    if app is None:
        app = QApplication(["stitchcut", "-platform", "offscreen"])
    return app


# ==============================================================================
# WEKTOR 1: ATAK NA MARTWY PASEK POSTĘPU PRZY SCALANIU (0% -> 100% Freeze Bug)
# ==============================================================================

class TestMergeProgress:
    """Attacks progress reporting during Merge tasks with conversion."""

    def test_a_merge_command_knows_its_expected_length(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """A merge command knows its expected length.

        Earlier: build_merge_command returns FFmpegCommand with expected_duration=None, killing progress calculation."""
        f1 = make_synthetic_audio("p1.flac", duration_sec=2.0)
        f2 = make_synthetic_audio("p2.flac", duration_sec=3.0)

        cfg = MergeTaskConfig(
            input_paths=(f1, f2),
            output_path=tmp_path / "out.mp3",
            target_format="mp3",
        )
        cmd = build_merge_command(cfg, temp_dir=tmp_path)

        # Earlier: build_merge_command in ffmpeg_builder.py & 206 NEVER sets expected_duration!
        assert cmd.expected_duration is not None and cmd.expected_duration > 0, (
            "build_merge_command returns expected_duration=None! "
            "ProcessRunner cannot calculate progress percentage (cur_sec / None is impossible), "
            "freezing the progress bar at 0% until completion!"
        )

    def test_a_merge_with_conversion_shows_progress(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """A merge with conversion shows progress.

        Earlier: Running merge with conversion emits 0 intermediate progress updates; jumps straight from 0% to 100%."""
        f1 = make_synthetic_audio("t1.flac", duration_sec=2.0)
        f2 = make_synthetic_audio("t2.flac", duration_sec=2.0)
        f3 = make_synthetic_audio("t3.flac", duration_sec=2.0)

        win = MainWindow(config_dir=tmp_path)
        win.show()
        QApplication.processEvents()

        win.merge_view.set_files([f1, f2, f3])
        wait_for_merge_files(win.merge_view)
        win.merge_view.txt_output_dir.setText(str(tmp_path))

        # Select MP3 target format
        idx_mp3 = win.merge_view.combo_target_format.findData("mp3")
        assert idx_mp3 >= 0
        win.merge_view.combo_target_format.setCurrentIndex(idx_mp3)

        progress_history: list[int] = []
        win.merge_view.progress_bar.valueChanged.connect(lambda v: progress_history.append(v))

        raw_progress_ratios: list[float] = []
        win.queue_manager.task_progress.connect(lambda _, p: raw_progress_ratios.append(p))

        win.merge_view.btn_merge_now.click()

        # Wait for merge to complete
        for _ in range(120):
            QApplication.processEvents()
            if win.merge_view._active_merge_task_id is None:
                break
            time.sleep(0.05)

        # Filter intermediate progress updates: 1 <= val < 100
        intermediate_gui_progress = [v for v in progress_history if 0 < v < 100]
        intermediate_ratios = [p for p in raw_progress_ratios if 0.0 < p < 1.0]

        # Earlier: User sees 0% for the entire duration because zero intermediate updates were ever emitted!
        assert len(intermediate_gui_progress) > 0 or len(intermediate_ratios) > 0, (
            f""
            f"Progress bar stayed at 0% throughout the entire merge and jumped directly to 100%! "
            f"Values recorded: {progress_history}. No intermediate progress emitted!"
        )

        win.close()


# ==============================================================================
# WEKTOR 3: ATAK PRAWDZIWIE MIESZANYMI PARAMETRAMI AUDIO I OKŁADKĄ FLAC
# ==============================================================================

class TestConversionOfFilesThatFit:
    """Attacks stream compatibility detection, Windows file handle limits, and attached_pic album covers."""

    def test_files_that_fit_together_are_converted_without_a_filter_per_file(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Files that fit together are converted without a filter per file.

        Earlier: Converting 17 compatible FLACs to MP3 uses 17 '-i' flags and filter_complex instead of concat demuxer."""
        files = [make_synthetic_audio(f"track_{i:02d}.flac", duration_sec=1.0) for i in range(17)]

        cfg = MergeTaskConfig(
            input_paths=tuple(files),
            output_path=tmp_path / "album.mp3",
            target_format="mp3",
        )
        cmd = build_merge_command(cfg, temp_dir=tmp_path)

        # Count -i flags
        num_i_flags = sum(1 for arg in cmd.args if arg == "-i")

        # Earlier: In ffmpeg_builder.py, is_format_conversion forces needs_filter=True,
        # opening all 17 inputs simultaneously with -filter_complex instead of using -f concat demuxer!
        # At >200 files, this crashes with Windows 'Too many open files' handle limit!
        assert num_i_flags <= 2, (
            f"Format conversion unnecessarily used "
            f"{num_i_flags} '-i' input flags with filter_complex instead of -f concat demuxer! "
            "Exceeds Windows process file descriptor limits for large album merges!"
        )

    def test_a_flac_with_cover_art_is_not_a_video(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """A FLAC with cover art is not a video.

        Earlier: FLAC with embedded album cover (attached_pic MJPEG) is falsely detected as a video stream."""
        # Create dummy cover image
        img_file = tmp_path / "cover.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=blue:size=300x300:d=1", "-vframes", "1", str(img_file)],
            check=True,
            capture_output=True,
        )

        # Create FLAC with attached_pic
        flac_with_art = tmp_path / "song_with_art.flac"
        cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
            "-i", str(img_file),
            "-map", "0:a",
            "-map", "1:v",
            "-c:a", "flac",
            "-c:v", "mjpeg",
            "-disposition:v", "attached_pic",
            str(flac_with_art),
        ]
        subprocess.run(cmd, check=True, capture_output=True)

        meta_art = probe_media_file(flac_with_art)
        meta_plain = probe_media_file(make_synthetic_audio("plain.flac", duration_sec=1.0))

        # Earlier: probe_media_file in audio_metadata.py treats attached_pic as a regular video stream!
        assert len(meta_art.video_streams) == 0 or meta_art.primary_video is None, (
            "probe_media_file treats embedded album art (attached_pic) "
            "as a regular video stream! Causes false-positive stream incompatibility during merge!"
        )

        report = compare_merge_compatibility([meta_art, meta_plain])
        assert report.is_compatible, (
            f"compare_merge_compatibility marked two audio files as "
            f"incompatible due to album art! Differences: {report.differences}"
        )


# ==============================================================================
# WEKTOR 4: ATAK NA SORTOWANIE NUMERÓW ŚCIEŻEK (ASCII vs Natural Sort)
# ==============================================================================

class TestNaturalSorting:
    """Attacks file ordering in MergeView: ASCII sort corrupts track numbers like Track 1, Track 2, Track 10."""

    def test_alphabetical_sort_puts_track_2_before_track_10(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Alphabetical sort puts track 2 before track 10.

        Earlier: ASCII sort in MergeView sorts Track 10 before Track 2! (Track 1, Track 10, Track 2)."""
        f1 = make_synthetic_audio("Track 1.wav", duration_sec=0.5)
        f2 = make_synthetic_audio("Track 2.wav", duration_sec=0.5)
        f10 = make_synthetic_audio("Track 10.wav", duration_sec=0.5)

        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)

        # Add in arbitrary order
        mv.set_files([f2, f10, f1])
        wait_for_merge_files(mv)

        # Select alphabetical sort
        idx_alpha = mv.combo_sort.findData("alpha")
        mv.combo_sort.setCurrentIndex(idx_alpha)
        QApplication.processEvents()

        sorted_names = [p.name for p in mv.get_files()]

        # Earlier: In merge_view.py, lambda p: p.name.lower() performs ASCII sort!
        # Result: ['Track 1.wav', 'Track 10.wav', 'Track 2.wav'] instead of natural order!
        assert sorted_names == ["Track 1.wav", "Track 2.wav", "Track 10.wav"], (
            f"Alphabetical sort corrupted album track numbering! "
            f"Got: {sorted_names}. Track 10 was placed before Track 2 due to missing natural sort!"
        )


# ==============================================================================
# WEKTOR 5: ATAK NA PODWÓJNE KLIKNIĘCIE I BRAK PRZYCISKU ANULUJ W WIDOKACH
# ==============================================================================

class TestMergeTabDuringAMerge:
    """Attacks missing Cancel buttons in MergeView and CutView during active execution."""


    def test_add_to_queue_is_disabled_during_a_merge(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Add to queue is disabled during a merge.

        Earlier: While 'Merge Now' is executing, 'Add to Queue' remains enabled, allowing duplicate tasks."""
        f1 = make_synthetic_audio("a.wav", duration_sec=5.0)
        f2 = make_synthetic_audio("b.wav", duration_sec=5.0)

        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)
        mv.set_files([f1, f2])
        wait_for_merge_files(mv)
        mv.txt_output_dir.setText(str(tmp_path))

        mv.btn_merge_now.click()
        QApplication.processEvents()

        # While merge is active:
        assert not mv.btn_merge_now.isEnabled(), "btn_merge_now must be disabled during active merge!"

        # Earlier: btn_add_to_queue is NOT disabled in MergeView._on_merge_now_clicked!
        assert not mv.btn_add_to_queue.isEnabled(), (
            "MergeView.btn_add_to_queue remains ENABLED while 'Merge Now' "
            "is actively running! Allows users to inadvertently spawn duplicate competing queue tasks!"
        )
