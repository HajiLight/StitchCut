"""The live previews of result names in Merge and Cut stay on one line.

Before, in StitchCut.exe at 1280x800, "Podgląd na żywo: r01_wynik.wav" was broken inside the name
("r01_wynik.wa" / "v") although the row had room: the label wrapped at any character and the bold
text painted at a scaled DPI needed a little more than it measured.  Now a name that fits is shown
whole on one line, and a longer one is shortened in the middle with "…" (its start and extension
stay), with the whole name, and in Merge the whole path, in the tooltip.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def real_fonts():
    res = subprocess.run([sys.executable, str(Path(__file__).with_name("preview_layout_check.py"))],
                         capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert res.returncode == 0, res.stderr[-3000:]
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_both_previews_are_measured_in_both_languages(real_fonts):
    assert {(r["language"], r["view"]) for r in real_fonts} == {
        (l, v) for l in ("pl", "en") for v in ("MergeView", "CutView")}
    assert [r["text"] for r in real_fonts if r["view"] == "MergeView"] == ["r01_wynik.wav"] * 2


def test_a_name_with_room_is_whole_on_one_line_with_real_fonts(real_fonts):
    for r in real_fonts:
        assert r["shown"] == r["text"], r
        assert r["height"] < 2 * r["line"], r  # one line, not two
        assert r["last_ink"] is not None and r["last_ink"] < r["width"] - 1, r  # nothing cut at the edge


@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_long_name_is_shortened_in_the_middle_with_the_whole_path_in_the_tooltip(tmp_path, language):
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    view = window.merge_view
    view.combo_template.setCurrentIndex(view.combo_template.findData("custom"))
    long_name = "Nagranie_poczatek_" + "x" * 300 + "_koniec"
    view.txt_custom_name.setText(long_name)
    view.txt_output_dir.setText(str(tmp_path / "wyniki"))
    window.resize(1280, 800)
    window.show()
    label = view.lbl_preview
    shown = label.shown_text()
    assert label.text() == f"{long_name}.wav"
    assert "…" in shown and shown.startswith("Nagranie_") and shown.endswith("_koniec.wav")
    assert label.fontMetrics().horizontalAdvance(shown) <= label.contentsRect().width()
    assert label.height() < 2 * label.fontMetrics().height()
    assert label.toolTip() == str(tmp_path / "wyniki" / f"{long_name}.wav")
    view.txt_output_dir.setText("")
    assert label.toolTip() == f"{long_name}.wav"
    window.close()


def test_the_cut_preview_keeps_every_name_in_its_tooltip(tmp_path):
    window = MainWindow(config_dir=tmp_path / "cfg")
    label = window.cut_view.lbl_filename_preview
    names = ", ".join(f"nagranie_{'y' * 60}_{i}.wav" for i in range(5))
    label.setText(names)
    window.resize(1280, 800)
    window.show()
    assert label.text() == names and label.toolTip() == names
    assert "…" in label.shown_text() and label.shown_text().endswith("_4.wav")
    window.close()
