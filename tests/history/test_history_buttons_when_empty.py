"""The buttons of an empty history."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from stitchcut.services.history_service import HistoryService
from stitchcut.ui.history_view import HistoryView


class TestEmptyHistory:
    """Attacks HistoryView: action buttons must be disabled when history has 0 entries."""

    def test_history_view_buttons_disabled_when_empty(
        self, tmp_path: Path
    ) -> None:
        hs = HistoryService(config_dir=tmp_path)
        hv = HistoryView(history_service=hs)
        hv.show()
        QApplication.processEvents()

        assert len(hv._displayed_entries) == 0
        assert hv.btn_clear_history.isEnabled() is False, (
            "btn_clear_history is enabled on empty history!"
        )
        assert hv.btn_open_file.isEnabled() is False, (
            "btn_open_file is enabled on empty history!"
        )
        assert hv.btn_open_folder.isEnabled() is False, (
            "btn_open_folder is enabled on empty history!"
        )
        assert hv.btn_show_details.isEnabled() is False, (
            "btn_show_details is enabled on empty history!"
        )
        hv.close()
