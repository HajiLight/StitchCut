"""Without FFmpeg every message names the missing tool, never the file.

Seen on the real window without FFmpeg in PATH: the Cut tab said under the file that FFmpeg and
ffprobe were missing, but the range line said "Error: Invalid or unreadable media source",
blaming a good file.  A disabled main button also looked exactly like an enabled one.
"""

from __future__ import annotations

from collections import Counter
import shutil
import subprocess

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.audio_metadata import clear_probe_cache, set_configured_ffprobe_path
from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import pump_until

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg to make the file")


@pytest.fixture
def mp3_without_tools(tmp_path, monkeypatch):
    mp3 = tmp_path / "dobry.mp3"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", str(mp3)], check=True, timeout=60)
    empty = tmp_path / "empty_path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    set_configured_ffprobe_path(None)
    clear_probe_cache()
    yield mp3
    set_configured_ffprobe_path(None)
    clear_probe_cache()


@pytest.mark.parametrize(("language", "words", "blame"), [("pl", ("FFmpeg", "Ustawienia"), "nieczytelne"), ("en", ("FFmpeg", "Settings"), "unreadable")])
def test_cut_without_ffmpeg_does_not_blame_the_file(tmp_path, mp3_without_tools, language, words, blame):
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    window.show()
    view = window.cut_view
    view.set_source(mp3_without_tools)
    assert pump_until(lambda: not view.is_probing_source, 30)
    QCoreApplication.processEvents()
    text = view.lbl_range_validation.text()
    assert all(w in text for w in words), text
    assert blame not in text.lower(), text
    assert not view.btn_cut_now.isEnabled()
    window.close()


def _main_colour(widget) -> tuple[int, int, int]:
    image = widget.grab().toImage()
    counts = Counter()
    for y in range(2, image.height() - 2, 2):
        for x in range(2, image.width() - 2, 2):
            c = image.pixelColor(x, y)
            counts[(c.red(), c.green(), c.blue())] += 1
    return counts.most_common(1)[0][0]


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_a_disabled_main_button_looks_disabled(tmp_path, theme):
    window = MainWindow(config_dir=tmp_path / "cfg")
    window._on_theme_changed(theme)
    window.show()
    view = window.merge_view
    for button in (view.btn_merge_now, view.btn_add_to_queue):
        button.setEnabled(True)
        QCoreApplication.processEvents()
        enabled = _main_colour(button)
        button.setEnabled(False)
        QCoreApplication.processEvents()
        assert _main_colour(button) != enabled, button.text()
    window.close()
