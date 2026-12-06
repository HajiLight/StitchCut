"""Ranges of the Cut tab and cutting the sound of a video in several formats."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import TaskStatus
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import wait_for_cut_source

AudioFactory = Callable[..., Path]


class TestCutTabRanges:
    """Range validation of the Cut tab."""


    def test_cut_view_set_source_enables_all_ui_fields(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Passing .flac and .mp4 to set_source must not crash with NameError/AttributeError and must enable fields."""
        f_flac = make_synthetic_audio("source.flac", duration_sec=3.0)
        f_mp4 = make_synthetic_audio("source.mp4", duration_sec=3.0)

        qm = QueueManager(config_dir=tmp_path)
        cv = CutView(queue_manager=qm)

        # 1. FLAC
        cv.set_source(f_flac)
        wait_for_cut_source(cv)
        assert cv.btn_open_source_dir.isEnabled()
        assert cv.btn_paste_ranges.isEnabled()
        assert cv.btn_cut_now.isEnabled()
        assert cv.btn_add_to_queue.isEnabled()
        assert cv.txt_start_time.isEnabled()
        assert cv.txt_end_time.isEnabled()

        # 2. MP4
        cv.set_source(f_mp4)
        wait_for_cut_source(cv)
        assert cv.btn_open_source_dir.isEnabled()
        assert cv.btn_paste_ranges.isEnabled()
        assert cv.btn_cut_now.isEnabled()
        assert cv.btn_add_to_queue.isEnabled()

    def test_cut_view_inverted_range_disabled(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Inverted range (Od: 00:05:00, Do: 00:01:00) must disable cut and add buttons."""
        f_flac = make_synthetic_audio("short.flac", duration_sec=10.0)

        qm = QueueManager(config_dir=tmp_path)
        cv = CutView(queue_manager=qm)
        cv.set_source(f_flac)
        wait_for_cut_source(cv)

        cv.txt_start_time.setText("00:05:00")
        cv.txt_end_time.setText("00:01:00")
        QApplication.processEvents()

        assert not cv.btn_cut_now.isEnabled(), "Inverted range (00:05:00 > 00:01:00) failed to disable 'Cut Now'!"
        assert not cv.btn_add_to_queue.isEnabled(), "Inverted range failed to disable 'Add to Queue'!"

    def test_a_range_beyond_the_end_is_not_cut_or_queued(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """A range beyond the end is not cut or queued.

        Earlier: Setting start time 99:00:00 on 10s file fails to block UI and enqueues broken tasks."""
        f_flac = make_synthetic_audio("ten_sec.flac", duration_sec=10.0)

        qm = QueueManager(config_dir=tmp_path)
        cv = CutView(queue_manager=qm)
        cv.set_source(f_flac)
        wait_for_cut_source(cv)

        cv.txt_start_time.setText("99:00:00")
        cv.txt_end_time.setText("99:01:00")
        QApplication.processEvents()

        # Earlier: In cut_view.py, _on_range_changed calls _update_ui_state(range_valid=True)
        # despite start_sec (356400s) vastly exceeding duration (10s)!
        initial_tasks = len(qm.get_tasks())
        assert not cv.btn_cut_now.isEnabled(), (
            "UI failed to block 'Cut Now' on out-of-bounds range "
            "(start 99:00:00 on 10s file)! Buttons remain enabled!"
        )
        assert not cv.btn_add_to_queue.isEnabled(), (
            "UI failed to block 'Add to Queue' on out-of-bounds range!"
        )

        cv.btn_cut_now.click()
        assert len(qm.get_tasks()) == initial_tasks, (
            "Out-of-bounds broken task was enqueued into QueueManager!"
        )

    def test_a_start_beyond_the_end_with_to_the_end_is_not_cut(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """A start beyond the end with to the end is not cut.

        Earlier: Setting start time 99:00:00 with 'To End of File' on 10s file must be blocked."""
        f_flac = make_synthetic_audio("short.flac", duration_sec=10.0)

        qm = QueueManager(config_dir=tmp_path)
        cv = CutView(queue_manager=qm)
        cv.set_source(f_flac)
        wait_for_cut_source(cv)

        cv.txt_start_time.setText("99:00:00")
        cv.chk_to_end.setChecked(True)
        QApplication.processEvents()

        # Earlier: cut_view.py does not invalidate UI when start_sec exceeds duration with is_to_end=True
        assert not cv.btn_cut_now.isEnabled(), (
            "UI enables 'Cut Now' when slicing from 99:00:00 to EOF on a 10s file!"
        )


class TestCutFromVideo:
    """Deep Behavioral Attack 3: Multi-format audio extraction from MP4 video in CutView."""

    def test_multiformat_audio_extraction_from_mp4(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Cutting MP4 with WAV, MP3, and FLAC selected must extract 3 audio files with no video streams."""
        mp4_source = make_synthetic_audio("video_lecture.mp4", duration_sec=2.0)

        qm = QueueManager(config_dir=tmp_path)
        cv = CutView(queue_manager=qm)
        cv.set_source(mp4_source)
        wait_for_cut_source(cv)
        cv.txt_start_time.setText("00:00:00")
        cv.txt_end_time.setText("00:00:01")
        cv.txt_output_dir.setText(str(tmp_path))

        # Uncheck original, check WAV, MP3, and FLAC
        cv.chk_fmt_original.setChecked(False)
        cv.chk_fmt_wav.setChecked(True)
        cv.chk_fmt_mp3.setChecked(True)
        cv.chk_fmt_flac.setChecked(True)

        cv.btn_cut_now.click()

        # Wait for all tasks to finish
        for _ in range(120):
            QApplication.processEvents()
            tasks = qm.get_tasks()
            if len(tasks) == 3 and all(t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) for t in tasks):
                break
            time.sleep(0.05)

        tasks = qm.get_tasks()
        assert len(tasks) == 3, f"Expected 3 tasks in QueueManager, got {len(tasks)}"

        for i, t in enumerate(tasks):
            assert t.status == TaskStatus.COMPLETED, (
                f"Task {i} ({t.target_description}) failed with error: {t.error_message}"
            )
            out_file = t.output_path
            assert out_file and out_file.exists(), f"Output file {out_file} was not generated on disk!"
            assert out_file.stat().st_size > 0, f"Output file {out_file} is 0 bytes!"

            # Probe output file: must contain audio stream, but ZERO video streams (-vn)
            meta = probe_media_file(out_file)
            assert len(meta.audio_streams) >= 1, f"Extracted file {out_file.name} missing audio stream!"
            assert len(meta.video_streams) == 0, f"Extracted file {out_file.name} still contains video stream!"
