"""Removing and moving files on the merge list."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files


class TestMergeList:
    """E6: Selection deletion, multi-move, manual sort preservation, clear during task."""

    def test_remove_deletes_every_selected_file(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """Remove deletes every selected file.

        Earlier: In MergeView, when multiple rows are selected, clicking 'Remove'"""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = MergeView(queue_manager=qm)
        files = [make_custom_audio(f"file_{i}.wav", duration=0.5) for i in range(4)]
        view.add_files(files)
        wait_for_merge_files(view)

        # Select rows 1 and 2
        from PySide6.QtCore import QItemSelectionModel
        view.table_files.selectionModel().select(
            view.table_files.model().index(1, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )
        view.table_files.selectionModel().select(
            view.table_files.model().index(2, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )
        QCoreApplication.processEvents()

        view._on_remove_clicked()
        QCoreApplication.processEvents()

        remaining = len(view.get_files())
        # If 2 items were selected and deleted, 2 items should remain
        assert remaining == 2, (
            f"MergeView multiselect Remove only deleted 1 item instead of 2! Remaining: {remaining}"
        )

    def test_remove_deletes_one_selected_file(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """Removing a single selected row decreases count by 1."""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = MergeView(queue_manager=qm)
        files = [make_custom_audio(f"single_{i}.wav", duration=0.5) for i in range(3)]
        view.add_files(files)
        wait_for_merge_files(view)

        view.table_files.selectRow(0)
        view.table_files.setCurrentCell(0, 0)
        view._on_remove_clicked()

        assert len(view.get_files()) == 2

    def test_moving_a_file_by_hand_switches_to_manual_order(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """Moving a file by hand switches to manual order.

        Earlier: After sorting by date or alphabetical, manually reordering items"""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = MergeView(queue_manager=qm)
        f1 = make_custom_audio("A_file.wav", duration=0.5)
        f2 = make_custom_audio("B_file.wav", duration=0.5)
        view.add_files([f1, f2])
        wait_for_merge_files(view)

        # Set sort to alphabetical
        alpha_idx = view.combo_sort.findData("alpha")
        view.combo_sort.setCurrentIndex(alpha_idx)
        assert view.combo_sort.currentData() == "alpha"

        # Manually swap row 1 up
        view.table_files.setCurrentCell(1, 0)
        view._on_move_up_clicked()
        QCoreApplication.processEvents()

        current_sort_mode = view.combo_sort.currentData()
        assert current_sort_mode == "manual", (
            f"After manual reordering, combo_sort remained set to '{current_sort_mode}' "
            f"instead of resetting to 'manual'!"
        )
