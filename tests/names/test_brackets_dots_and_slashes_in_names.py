"""Angle brackets, dots and slashes in the names of results."""

from __future__ import annotations

from pathlib import Path

from stitchcut.core.filename_utils import sanitize_filename
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView


def test_angle_brackets_are_removed_from_cut_names(tmp_path: Path) -> None:
    """CutView sanitizes labels via sanitize_filename, stripping < and >."""
    sanitized = sanitize_filename("label_with_<b>html</b>_tags")
    assert "<" not in sanitized and ">" not in sanitized


def test_a_custom_merge_name_with_dots_and_slashes_stays_in_the_output_folder(tmp_path: Path) -> None:
    """A custom merge name with dots and slashes stays in the output folder.

    Earlier: MergeView custom name allows Path Traversal outside output directory."""
    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)
    try:
        f1 = tmp_path / "input1.wav"
        f2 = tmp_path / "input2.wav"
        f1.write_bytes(b"data1")
        f2.write_bytes(b"data2")
        mv.set_files([f1, f2])

        intended_out_dir = tmp_path / "intended_output_folder"
        intended_out_dir.mkdir(parents=True, exist_ok=True)
        mv.txt_output_dir.setText(str(intended_out_dir))

        # Attacker / user enters relative path navigation
        mv.combo_template.setCurrentIndex(3)  # Custom Name
        mv.txt_custom_name.setText("..\\..\\escaped_outside")

        task = mv._create_merge_task_item()
        actual_output_parent = task.merge_config.output_path.resolve().parent

        # Expected: output file MUST reside inside intended_out_dir
        assert actual_output_parent == intended_out_dir.resolve(), (
            f"Path traversal detected! Expected parent '{intended_out_dir.resolve()}', "
            f"but output resolves outside to '{actual_output_parent}'"
        )
    finally:
        mv.close()
