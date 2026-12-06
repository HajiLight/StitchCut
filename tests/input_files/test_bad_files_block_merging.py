"""Empty and damaged files block merging."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files

AudioFactory = Callable[..., Path]


class TestMergeTabWithBadFiles:
    """Chaos Attack 1: 0-byte and corrupted files loaded into MergeView must be blocked."""

    def test_corrupted_and_zero_byte_files_block_merge_buttons(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Adding a 0-byte file and corrupted text file must block 'Merge Now' and 'Add to Queue'."""
        f_zero = tmp_path / "zero_byte.flac"
        f_zero.touch()  # 0 bytes

        f_corrupt = tmp_path / "corrupted_header.flac"
        f_corrupt.write_text("NOT_A_FLAC_FILE_PLAIN_TEXT_HEADER", encoding="utf-8")

        f_valid = make_synthetic_audio("valid.flac", duration_sec=2.0)

        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)
        mv.set_files([f_zero, f_corrupt, f_valid])
        wait_for_merge_files(mv)
        QApplication.processEvents()

        # Table must contain all 3 files
        assert mv.table_files.rowCount() == 3

        # Earlier: In stitchcut/ui/merge_view.py-523, _update_ui_state only checks len(self._files) >= 2!
        # It does not verify whether files are 0-byte or corrupted, allowing broken merges!
        assert not mv.btn_merge_now.isEnabled(), (
            "MergeView.btn_merge_now is ENABLED despite "
            "0-byte and corrupted files on the list! UI fails to block broken merge operations!"
        )
        assert not mv.btn_add_to_queue.isEnabled(), (
            "MergeView.btn_add_to_queue is ENABLED with corrupted files!"
        )
