"""Dropping files: every supported format is taken, nothing is skipped silently, one list of formats.

Before: .aiff, .wma and .avi dropped on Merge vanished without a word although Cut knew some of
them; a folder was read without its subfolders and without saying so; a second file dropped on
Cut was ignored; the formats were listed in four places that did not agree.  The drop is a real
QDropEvent sent to the real view; a drop from Explorer itself is checked by hand before a release.
"""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication

from stitchcut.core.filename_utils import KNOWN_MEDIA_EXTENSIONS
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

ENCODERS = {".aiff": ["-c:a", "pcm_s16be"], ".wma": ["-c:a", "wmav2"], ".ac3": ["-c:a", "ac3"], ".mka": ["-c:a", "flac"]}


def _media(path: Path) -> Path:
    if path.suffix == ".avi":
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=5:duration=0.5",
                        "-f", "lavfi", "-i", "sine=duration=0.5", "-c:v", "mjpeg", "-c:a", "pcm_s16le", "-shortest", str(path)],
                       check=True, timeout=60)
    else:
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.5", *ENCODERS[path.suffix], str(path)],
                       check=True, timeout=60)
    return path


def _drop(widget, paths: list[Path]) -> None:
    """Drag enter, then drop, as Qt delivers a drop from another program."""
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    buttons, modifiers = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    enter = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, mime, buttons, modifiers)
    QApplication.sendEvent(widget, enter)
    if enter.isAccepted():
        QApplication.sendEvent(widget, QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, buttons, modifiers))


def _filter_extensions(file_filter: str) -> set[str]:
    first = file_filter.split(";;")[0]
    return {f".{e.lower()}" for e in re.findall(r"\*\.(\w+)", first)}


@pytest.mark.parametrize("suffix", [".aiff", ".wma", ".avi", ".ac3", ".mka"])
def test_merge_takes_every_supported_format_dropped_on_it(tmp_path, suffix):
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    dropped = _media(tmp_path / f"x{suffix}")
    _drop(view, [write_wav(tmp_path / "a.wav"), dropped])
    wait_for_merge_files(view)
    assert view.get_files() == [tmp_path / "a.wav", dropped]


@pytest.mark.parametrize(("language", "word"), [("pl", "Pominięto"), ("en", "Skipped")])
def test_a_dropped_file_that_is_not_media_is_named(tmp_path, language, word):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    note = tmp_path / "notatki.txt"
    note.write_text("not audio")
    _drop(view, [write_wav(tmp_path / "a.wav"), note])
    wait_for_merge_files(view)
    assert view.get_files() == [tmp_path / "a.wav"]
    assert view.lbl_status.isVisibleTo(view) and word in view.lbl_status.text() and "notatki.txt" in view.lbl_status.text()


@pytest.mark.parametrize(("language", "word"), [("pl", "Podfoldery"), ("en", "Subfolders")])
def test_a_dropped_folder_says_its_subfolders_are_not_added(tmp_path, language, word):
    set_application_language(language)
    folder = tmp_path / "nagrania"
    (folder / "starsze").mkdir(parents=True)
    write_wav(folder / "1.wav")
    write_wav(folder / "2.wav")
    write_wav(folder / "starsze" / "3.wav")
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    _drop(view, [folder])
    wait_for_merge_files(view)
    assert view.get_files() == [folder / "1.wav", folder / "2.wav"]
    assert word in view.lbl_status.text() and "starsze" in view.lbl_status.text()


@pytest.mark.parametrize(("language", "word"), [("pl", "jednym"), ("en", "one file")])
def test_cut_says_which_of_several_dropped_files_it_took(tmp_path, language, word):
    set_application_language(language)
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    first, second = write_wav(tmp_path / "pierwszy.wav"), write_wav(tmp_path / "drugi.wav")
    _drop(view, [first, second])
    wait_for_cut_source(view)
    assert view.get_source() == first
    assert word in view.lbl_status.text() and "pierwszy.wav" in view.lbl_status.text()


@pytest.mark.parametrize("suffix", [".aiff", ".wma", ".avi"])
def test_cut_takes_the_same_formats(tmp_path, suffix):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    dropped = _media(tmp_path / f"x{suffix}")
    _drop(view, [dropped])
    wait_for_cut_source(view)
    assert view.get_source() == dropped


def test_the_open_dialogs_list_the_same_formats_as_the_drop(tmp_path):
    merge = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    cut = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg2"))
    assert _filter_extensions(merge._media_file_filter()) == set(KNOWN_MEDIA_EXTENSIONS)
    assert _filter_extensions(cut._media_file_filter()) == set(KNOWN_MEDIA_EXTENSIONS)
