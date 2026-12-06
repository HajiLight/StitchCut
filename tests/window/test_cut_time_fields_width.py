"""The time fields of the Cut tab are not too narrow."""

from __future__ import annotations

from pathlib import Path

from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView


class TestErgonomicsAndDialogTranslations:
    """Tests layout ergonomics and dialog translation completeness."""

    def test_cut_view_time_inputs_have_no_restrictive_max_width(self, tmp_path: Path) -> None:
        """Time input fields in CutView must not have artificial 120px max width restrictions."""
        hist = HistoryService(config_dir=tmp_path)
        qm = QueueManager(config_dir=tmp_path, history_service=hist)
        cv = CutView(queue_manager=qm)

        assert cv.txt_start_time.maximumWidth() >= 10000, "txt_start_time has restrictive maximumWidth!"
        assert cv.txt_end_time.maximumWidth() >= 10000, "txt_end_time has restrictive maximumWidth!"
        assert cv.txt_start_time.minimumWidth() >= 100
