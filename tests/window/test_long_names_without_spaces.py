"""A long name without spaces never makes the window wider.

Names with spaces wrapped well, but one of about 60 characters without a space (120 at 1280 px)
gave Cut a horizontal scroll bar; a very long path in an error message did the same.  The whole
name stays readable: it wraps inside the word instead of being cut off.

The fonts of the test platform are wider than the real ones, so the check does not depend on
them: with a long name the view needs no more width than with a short one.  The real Windows
fonts are checked at the smallest window by test_small_window_layout.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")

LONG = "Nagranie_" + "x" * 150 + "_koniec"


def _settle() -> None:
    for _ in range(5):
        QCoreApplication.processEvents()


def _cut_width(tmp_path: Path, language: str, name: str, label: str) -> tuple[int, MainWindow]:
    window = MainWindow(config_dir=tmp_path / f"cfg_{len(name)}")
    set_application_language(language)
    window.retranslate_ui()
    window.resize(850, 580)
    window.show()
    view = window.cut_view
    view.set_source(write_wav(tmp_path / f"{name}.wav", seconds=1.0))
    wait_for_cut_source(view)
    view.combo_cut_template.setCurrentIndex(view.combo_cut_template.findData("{index}_{label}_{start}-{end}"))
    view.txt_label.setText(label)
    window.tabs.setCurrentWidget(view)
    _settle()
    return view.scroll_content.minimumSizeHint().width(), window


@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_long_source_name_and_label_need_no_more_width_in_cut(tmp_path, language):
    short_width, short = _cut_width(tmp_path, language, "krotki", "Intro")
    long_width, window = _cut_width(tmp_path, language, LONG, "Etykieta" + "y" * 80)
    view = window.cut_view
    assert long_width <= short_width, (long_width, short_width)
    assert LONG in view.lbl_source_name.text()  # the whole name, not shortened
    assert "y" * 80 in view.lbl_filename_preview.text()
    short.close()
    window.close()


@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_long_path_in_an_error_message_needs_no_more_width(tmp_path, language):
    """The output "folder" is a file: the sentence names the whole path."""
    widths = []
    for name in ("plik", "z" * 200):
        not_a_folder = tmp_path / name
        not_a_folder.write_bytes(b"")
        window = MainWindow(config_dir=tmp_path / f"cfg_{len(name)}")
        set_application_language(language)
        window.retranslate_ui()
        window.resize(850, 580)
        window.show()
        view = window.cut_view
        view.set_source(write_wav(tmp_path / "a.wav", seconds=1.0))
        wait_for_cut_source(view)
        view.txt_output_dir.setText(str(not_a_folder))
        view.txt_start_time.setText("00:00:00")
        view.txt_end_time.setText("00:00:01")
        window.tabs.setCurrentWidget(view)
        view.btn_cut_now.click()
        assert pump_until(lambda: not window.queue_manager.is_running and not view._batch_active(), 30)
        _settle()
        assert name[:40] in view.lbl_status.text(), view.lbl_status.text()  # the sentence keeps its first 300 characters
        widths.append(view.minimumSizeHint().width())
        window.close()
    assert widths[1] <= widths[0], widths


@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_long_merge_name_needs_no_more_width_in_the_preview(tmp_path, language):
    widths = []
    for name in ("krotka", LONG):
        window = MainWindow(config_dir=tmp_path / f"cfg_{len(name)}")
        set_application_language(language)
        window.retranslate_ui()
        window.resize(850, 580)
        window.show()
        view = window.merge_view
        view.set_files([write_wav(tmp_path / "a.wav"), write_wav(tmp_path / "b.wav")])
        wait_for_merge_files(view)
        view.combo_template.setCurrentIndex(view.combo_template.findData("custom"))
        view.txt_custom_name.setText(name)
        _settle()
        widths.append(view.scroll_content.minimumSizeHint().width())
        assert name in view.lbl_preview.text()
        window.close()
    assert widths[1] <= widths[0], widths
