"""The Merge tab: files with dotted dates and sending a file to the Cut tab."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

AudioFactory = Callable[..., Path]


class TestMergeTabNames:
    """Attacks on file extension handling, dotted dates, and custom name 'fragment'."""

    def test_merge_view_dotted_date_sum_duration_execution(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Merging FLAC with dotted date '27.10.2026-28.10.2026' must not truncate .2026 and must equal sum duration."""
        f1 = make_synthetic_audio("part1.flac", duration_sec=2.0)
        f2 = make_synthetic_audio("part2.flac", duration_sec=3.0)

        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)
        mv.set_files([f1, f2])
        wait_for_merge_files(mv)
        mv.txt_output_dir.setText(str(tmp_path))

        custom_idx = mv.combo_template.findData("custom")
        mv.combo_template.setCurrentIndex(custom_idx)
        mv.txt_custom_name.setText("27.10.2026-28.10.2026")

        mv.btn_merge_now.click()

        # Wait for merge to complete
        for _ in range(100):
            QApplication.processEvents()
            if mv._active_merge_task_id is None:
                break
            time.sleep(0.05)

        merged_path = mv._last_output_path
        assert merged_path is not None, "Merge failed to produce an output path!"
        assert merged_path.exists(), f"Merged file {merged_path} was not created!"

        # Check year 2026 was not truncated to .flac
        assert merged_path.name == "27.10.2026-28.10.2026.flac", (
            f"Dotted date was corrupted! Result: '{merged_path.name}'"
        )

        # Check duration is 5.0s (sum of 2.0s + 3.0s)
        meta = probe_media_file(merged_path)
        assert meta.duration is not None
        assert abs(meta.duration - 5.0) < 0.25, (
            f"STREAMINFO bug! Expected ~5.0s duration, got {meta.duration}s"
        )


class TestSendToCut:
    """Deep Behavioral Attack 2: 'Send to Cut View' button workflow from MergeView to CutView."""

    def test_send_to_cut_view_switches_tab_and_loads_metadata(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Clicking 'Send to Cut View' in MergeView must switch MainWindow tab to CutView and load metadata."""
        f1 = make_synthetic_audio("trackA.wav", duration_sec=1.0)
        f2 = make_synthetic_audio("trackB.wav", duration_sec=1.5)

        win = MainWindow(config_dir=tmp_path)
        win.show()
        QApplication.processEvents()

        # Step 1: Perform merge
        win.merge_view.set_files([f1, f2])
        wait_for_merge_files(win.merge_view)
        win.merge_view.txt_output_dir.setText(str(tmp_path))
        win.merge_view.btn_merge_now.click()

        for _ in range(100):
            QApplication.processEvents()
            if win.merge_view._active_merge_task_id is None:
                break
            time.sleep(0.05)

        merged_file = win.merge_view._last_output_path
        assert merged_file and merged_file.exists()

        # Confirm initial tab is MergeView (index 0)
        assert win.tabs.currentIndex() == 0

        # Step 2: Click 'Send to Cut View'
        assert win.merge_view.btn_send_to_cut.isVisible()
        win.merge_view.btn_send_to_cut.click()
        QApplication.processEvents()
        wait_for_cut_source(win.cut_view)

        # Verification: Tab must switch to CutView (index 1)
        assert win.tabs.currentIndex() == 1, (
            f"MainWindow failed to switch tab to CutView! Current index: {win.tabs.currentIndex()}"
        )

        # Verification: CutView must have the exact merged file loaded
        assert win.cut_view.get_source() == merged_file, (
            f"CutView source mismatch! Expected {merged_file}, got {win.cut_view.get_source()}"
        )

        # Verification: CutView must have probed metadata
        assert win.cut_view._source_metadata is not None, "CutView failed to probe source metadata!"
        assert abs(win.cut_view._source_metadata.duration - 2.5) < 0.25, (
            f"Probed metadata duration incorrect: {win.cut_view._source_metadata.duration}s"
        )

        win.close()
