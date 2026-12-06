"""Files dropped on the tabs."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtWidgets import QApplication

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_cut_source


class TestDroppedFiles:
    """E5: Drag and drop validation for non-audio, duplicates, and folders."""

    def test_a_text_file_does_not_enable_cutting(
        self, tmp_path: Path
    ) -> None:
        """A text file does not enable cutting.

        Earlier: Setting/dropping a non-audio file (e.g. text file or PDF) into CutView"""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        view = CutView(queue_manager=qm)
        text_file = tmp_path / "notes.txt"
        text_file.write_text("This is an ordinary text document, not media.", encoding="utf-8")

        view.set_source(text_file)
        wait_for_cut_source(view)
        QCoreApplication.processEvents()

        can_cut = view.btn_cut_now.isEnabled()
        status_text = view.lbl_range_validation.text()

        assert not can_cut, (
            f"CutView accepted non-audio text file and enabled 'Cut Now'! "
            f"lbl_range_validation='{status_text}', can_cut={can_cut}"
        )


class TestMergeListDrop:
    """Attacks MergeView.dropEvent: dropping non-media files must be ignored."""

    def test_files_that_are_not_media_are_not_dropped_on_the_merge_list(
        self, tmp_path: Path
    ) -> None:
        from PySide6.QtCore import QMimeData, QUrl
        from PySide6.QtGui import QDropEvent

        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)
        mv.show()
        QApplication.processEvents()

        txt_file = tmp_path / "notes.txt"
        txt_file.write_text("Hello world", encoding="utf-8")
        pdf_file = tmp_path / "doc.pdf"
        pdf_file.write_bytes(b"%PDF-1.4 test")

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(txt_file)), QUrl.fromLocalFile(str(pdf_file))])
        drop_ev = QDropEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)

        mv.dropEvent(drop_ev)
        QApplication.processEvents()

        assert len(mv.get_files()) == 0, (
            f"Non-media files were accepted! Files: {[f.name for f in mv.get_files()]}"
        )
        mv.close()
