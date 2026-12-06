"""The naming templates of a new workspace."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from stitchcut.ui.main_window import MainWindow


def test_the_default_templates_of_a_new_workspace(tmp_path: Path) -> None:
    """4: the default templates are 'custom' in MergeView and '{source}_{start}-{end}' in CutView."""
    win = MainWindow(config_dir=tmp_path)
    win.show()
    QApplication.processEvents()

    mv = win.merge_view
    cv = win.cut_view

    # 4A: MergeView default template is 'custom' and txt_custom_name is visible
    assert mv.combo_template.currentData() == "custom", (
        f"MergeView template is {mv.combo_template.currentData()!r}, expected 'custom'"
    )
    assert mv.txt_custom_name.isVisible() is True, "txt_custom_name must be visible for 'custom'"

    # 4B: CutView default template is '{source}_{start}-{end}'
    assert cv.combo_cut_template.currentData() == "{source}_{start}-{end}", (
        f"CutView template is {cv.combo_cut_template.currentData()!r}, expected '{{source}}_{{start}}-{{end}}'"
    )
