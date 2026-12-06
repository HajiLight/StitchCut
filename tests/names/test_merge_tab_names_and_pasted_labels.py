"""Names proposed by the Merge tab and labels from the paste window in the names of cuts."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from tests.qt_wait import wait_for_merge_files

AudioFactory = Callable[..., Path]


class TestMergeTabNames:
    """Attacks on file extension handling, dotted dates, and custom name 'fragment'."""

    def test_merge_view_proposes_flac_and_mp4_extensions(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Loading .flac files must propose .flac; loading .mp4 must propose .mp4."""
        f1_flac = make_synthetic_audio("track1.flac", duration_sec=1.0)
        f2_flac = make_synthetic_audio("track2.flac", duration_sec=1.0)
        f1_mp4 = make_synthetic_audio("video1.mp4", duration_sec=1.0)
        f2_mp4 = make_synthetic_audio("video2.mp4", duration_sec=1.0)

        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)

        # 1. FLAC files
        mv.set_files([f1_flac, f2_flac])
        wait_for_merge_files(mv)
        assert mv.lbl_target_format.text() == "FLAC"
        assert mv.lbl_preview.text().endswith(".flac"), f"Proposed name '{mv.lbl_preview.text()}' does not end with .flac!"
        assert not mv.lbl_preview.text().endswith(".wav"), "FLAC files wrongly proposed with .wav extension!"

        # 2. MP4 files (the result is audio only: the audio track goes into M4A)
        mv.set_files([f1_mp4, f2_mp4])
        wait_for_merge_files(mv)
        assert mv.lbl_target_format.text() == "M4A"
        assert mv.lbl_preview.text().endswith(".m4a"), f"Proposed name '{mv.lbl_preview.text()}' does not end with .m4a!"
        assert not mv.lbl_preview.text().endswith(".mp4"), "MP4 files wrongly proposed with video .mp4 extension!"

    def test_a_custom_name_with_the_extension_does_not_get_it_twice(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """A custom name with the extension does not get it twice.

        Earlier: Entering 'name.flac' into custom name produces 'name.flac.flac' due to missing ensure_media_extension."""
        f1 = make_synthetic_audio("s1.flac", duration_sec=1.0)
        f2 = make_synthetic_audio("s2.flac", duration_sec=1.0)

        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)
        mv.set_files([f1, f2])
        wait_for_merge_files(mv)

        custom_idx = mv.combo_template.findData("custom")
        mv.combo_template.setCurrentIndex(custom_idx)
        mv.txt_custom_name.setText("27.10.2026-28.10.2026.flac")

        task = mv._create_merge_task_item()
        output_name = task.merge_config.output_path.name

        # Earlier: MergeView uses f"{custom_val}.{target_ext}" instead of ensure_media_extension!
        assert not output_name.endswith(".flac.flac"), (
            f"Double extension created: '{output_name}'! "
            "MergeView must use ensure_media_extension()!"
        )


    def test_merge_view_custom_name_fragment_preserved(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Custom name 'fragment' entered by user must never be overwritten by default date template."""
        f1 = make_synthetic_audio("a.flac", duration_sec=1.0)
        f2 = make_synthetic_audio("b.flac", duration_sec=1.0)

        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)
        mv.set_files([f1, f2])
        wait_for_merge_files(mv)

        custom_idx = mv.combo_template.findData("custom")
        mv.combo_template.setCurrentIndex(custom_idx)
        mv.txt_custom_name.setText("fragment")

        # Trigger re-sort or table refresh
        mv.combo_sort.setCurrentIndex(1)  # Sort by date
        QApplication.processEvents()

        assert "fragment.flac" in mv.lbl_preview.text(), (
            f"Custom name 'fragment' was overwritten! Current preview: '{mv.lbl_preview.text()}'"
        )


class TestPasteWindowLabels:
    """Attacks on batch range parsing, Polish labels extraction, and generated filenames."""

    def test_pasted_polish_labels_are_in_the_file_names(self, tmp_path: Path) -> None:
        """Pasted Polish labels are in the file names.

        Earlier: Pasted Polish labels 'Podsumowanie' and 'Wstęp' are extracted, but filenames omit labels!"""
        source = tmp_path / "recording.wav"
        source.touch()

        dlg = PasteRangesDialog(
            source_path=source,
            total_duration=120.0,
            template="{source}_{start}-{end}",  # Default template from CutView
            target_ext="wav",
        )

        # Paste Polish ranges
        pasted_text = "00:00:01 do końca Podsumowanie\n00:00:00 - 00:00:02 Wstęp"
        dlg.txt_ranges_input.setPlainText(pasted_text)
        QApplication.processEvents()

        assert dlg.table_preview.rowCount() == 2

        # Column 4: Labels
        label_row0 = dlg.table_preview.item(0, 4).text()
        label_row1 = dlg.table_preview.item(1, 4).text()
        assert label_row0 == "Podsumowanie", f"Expected label 'Podsumowanie', got '{label_row0}'"
        assert label_row1 == "Wstęp", f"Expected label 'Wstęp', got '{label_row1}'"

        # Column 5: Generated filenames
        fname0 = dlg.table_preview.item(0, 5).text()
        fname1 = dlg.table_preview.item(1, 5).text()

        # Earlier: the default template with a label is:
        # "Domyślny wzorzec z etykietą: {index}_{label}_{start}-{end}"
        # But PasteRangesDialog inherits "{source}_{start}-{end}" from CutView and omits labels entirely!
        assert "Podsumowanie" in fname0, (
            f"Generated filename '{fname0}' "
            "completely omits label 'Podsumowanie'!"
        )
        assert "Wstęp" in fname1, (
            f"Generated filename '{fname1}' "
            "completely omits label 'Wstęp'!"
        )
