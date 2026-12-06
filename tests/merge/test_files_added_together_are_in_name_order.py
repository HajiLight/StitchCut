"""Several files added at once come in name order, whatever order Windows hands them over in.

Stage 9: the author dragged the files of a folder onto Merge, and the list came out turned round
(4_glissando_czesc_2, …, glissando_calosc, 1_mono…, 4_glissando_czesc_1).  File Explorer gives a
selection with the file under the mouse first, then the rest in its view order, going round
(checked on the real Explorer in Windows Sandbox); "Manual / Drop Order" kept that.  A folder was
sorted, but as plain text: "track10" came before "track2".

Now each batch (one drop, one "Add Files..." or "Add Folder..." choice) is sorted the way a person
reads names: digits as numbers, capitals the same as small letters, by the full path (so several
folders follow each other).  The batches themselves stay in the order they came in.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QFileDialog

from stitchcut.core import filename_utils
from stitchcut.core.filename_utils import natural_key
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")

NAMES = ["1_mono_440Hz.wav", "2_stereo_tylko_lewy_660Hz.wav", "3_mono_550Hz.wav", "4_glissando_czesc_1.wav", "4_glissando_czesc_2.wav",
         "4_glissando_czesc_3.wav", "5_ton_330Hz.wav", "6_ton_495Hz.wav", "7_dziesiec_tonow.wav", "glissando_calosc.wav"]


def drop(view, paths) -> None:
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    view.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))


def names(view) -> list[str]:
    return [p.name for p in view.get_files()]


@pytest.fixture
def view(tmp_path):
    v = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    assert v.combo_sort.currentData() == "manual"
    return v


@pytest.fixture
def folder(tmp_path) -> Path:
    for n in NAMES:
        write_wav(tmp_path / "zrodla" / n)
    return tmp_path / "zrodla"


def test_the_selection_explorer_turned_round_comes_in_name_order(view, folder):
    """The author's step 4, after step 3: the batch is sorted, the two files before it keep their place."""
    drop(view, [folder / "1_mono_440Hz.wav", folder / "3_mono_550Hz.wav"])
    turned = [folder / n for n in NAMES[4:] + NAMES[:4]]  # grabbed by 4_glissando_czesc_2
    drop(view, turned)
    wait_for_merge_files(view)
    assert names(view) == ["1_mono_440Hz.wav", "3_mono_550Hz.wav", *NAMES]


def test_the_folder_itself_comes_in_name_order(view, folder):
    drop(view, [folder])
    wait_for_merge_files(view)
    assert names(view) == NAMES


def test_numbers_are_read_as_numbers_and_capitals_as_small_letters(view, tmp_path):
    files = [write_wav(tmp_path / "n" / n) for n in ("track10.wav", "Track3.wav", "track2.wav", "track1.wav", "TRACK20.wav")]
    drop(view, files)
    wait_for_merge_files(view)
    assert names(view) == ["track1.wav", "track2.wav", "Track3.wav", "track10.wav", "TRACK20.wav"]
    other = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg2"))
    drop(other, [tmp_path / "n"])
    wait_for_merge_files(other)
    assert names(other) == ["track1.wav", "track2.wav", "Track3.wav", "track10.wav", "TRACK20.wav"]


def test_several_folders_and_files_in_one_drop_follow_their_paths(view, tmp_path):
    b = [write_wav(tmp_path / "b_folder" / n) for n in ("x10.wav", "x2.wav")]
    a = [write_wav(tmp_path / "a_folder" / n) for n in ("y2.wav", "y1.wav")]
    loose = write_wav(tmp_path / "c_loose.wav")
    drop(view, [tmp_path / "b_folder", loose, tmp_path / "a_folder"])
    wait_for_merge_files(view)
    assert view.get_files() == [a[1], a[0], b[1], b[0], loose]


def test_a_single_file_still_goes_to_the_end(view, folder):
    drop(view, [folder / "7_dziesiec_tonow.wav"])
    drop(view, [folder / "1_mono_440Hz.wav"])
    wait_for_merge_files(view)
    assert names(view) == ["7_dziesiec_tonow.wav", "1_mono_440Hz.wav"]


def test_add_files_and_add_folder_sort_their_batch_too(view, folder, monkeypatch, tmp_path):
    turned = [str(folder / n) for n in NAMES[6:] + NAMES[:6]]
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: (turned, "")))
    view._on_add_files_clicked()
    wait_for_merge_files(view)
    assert names(view) == NAMES
    for n in ("track10.wav", "track2.wav"):
        write_wav(tmp_path / "t" / n)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(tmp_path / "t")))
    view._on_add_folder_clicked()
    wait_for_merge_files(view)
    assert names(view)[-2:] == ["track2.wav", "track10.wav"]


def test_alphabetical_order_uses_the_same_rule(view, tmp_path):
    files = [write_wav(tmp_path / "s" / n) for n in ("b10.wav", "B2.wav", "a1.wav")]
    view.set_files(files)
    view.combo_sort.setCurrentIndex(view.combo_sort.findData("alpha"))
    assert names(view) == ["a1.wav", "B2.wav", "b10.wav"]
    assert sorted(["b10", "B2", "a1"], key=natural_key) == ["a1", "B2", "b10"]


# Names whose order is the same in File Explorer of every language: Polish puts Ś after S, so
# "Sowa" and "Śnieg" would depend on the language of Windows, and they are left out.
POLISH_NAMES = ["Ala.wav", "Ćma.wav", "Dom.wav", "Éclair.wav", "Fala.wav", "Łódź.wav", "Mazury.wav",
                "Śnieg.wav", "Tama.wav", "track2.wav", "track10.wav", "Żaba.wav"]


@pytest.mark.parametrize("explorer", [True, False], ids=["explorer", "without_explorer"])
def test_letters_with_marks_stand_next_to_their_base_letter(view, tmp_path, monkeypatch, explorer):
    """Redteam 3, A-04: Ć, Ł, Ś, Ż and É came after Z, both for files added together and "Alphabetical".
    Explorer's own comparison on Windows, and the key used where it is missing, give the same order."""
    if explorer:
        if getattr(filename_utils, "_STR_CMP_LOGICAL", None) is None:
            pytest.skip("Windows only")
    else:
        monkeypatch.setattr(filename_utils, "_STR_CMP_LOGICAL", None, raising=False)
    files = [write_wav(tmp_path / "pl" / n) for n in reversed(POLISH_NAMES)]
    drop(view, [tmp_path / "pl"])
    wait_for_merge_files(view)
    assert names(view) == POLISH_NAMES
    other = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg2"))
    other.set_files(files)
    other.combo_sort.setCurrentIndex(other.combo_sort.findData("alpha"))
    assert names(other) == POLISH_NAMES
    assert sorted(["b10", "B2", "a1", "A1"], key=natural_key) == ["A1", "a1", "B2", "b10"]


@pytest.mark.parametrize(("mode", "expected"), [
    # The batch goes after the file already there, in name order.
    ("manual", ["z_existing.wav", "track2.wav", "track3.wav", "track10.wav"]),
    # The other modes put the whole list in order again.
    ("alpha", ["track2.wav", "track3.wav", "track10.wav", "z_existing.wav"]),
    # No date in these names: the modification time decides (track3 oldest, track2 newest).
    ("date", ["z_existing.wav", "track3.wav", "track10.wav", "track2.wav"]),
    ("mtime", ["z_existing.wav", "track3.wav", "track10.wav", "track2.wav"]),
])
def test_each_sort_mode_places_a_batch_as_the_readme_says(view, tmp_path, mode, expected):
    """Redteam 3, D-01: README and the guide said every batch goes after the files already there."""
    existing = write_wav(tmp_path / "m" / "z_existing.wav")
    batch = [write_wav(tmp_path / "m" / n) for n in ("track10.wav", "track2.wav", "track3.wav")]
    for seconds, f in ((1_000_000, existing), (3_000_000, batch[0]), (4_000_000, batch[1]), (2_000_000, batch[2])):
        os.utime(f, (seconds, seconds))
    view.combo_sort.setCurrentIndex(view.combo_sort.findData(mode))
    drop(view, [existing])
    drop(view, batch)
    wait_for_merge_files(view)
    assert names(view) == expected


def test_cut_takes_the_file_the_mouse_held(tmp_path):
    """Cutting works on one file: the first one Windows gives, the one under the mouse, and it says so."""
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    held, other = write_wav(tmp_path / "zz_held.wav", seconds=1.0), write_wav(tmp_path / "aa_other.wav", seconds=1.0)
    drop(view, [held, other])
    wait_for_cut_source(view)
    assert view._source_path == held.resolve()
    assert "zz_held.wav" in view.lbl_status.text()
