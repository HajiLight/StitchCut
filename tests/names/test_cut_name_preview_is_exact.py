"""Names shown before cutting are the names of the files that appear, on real FFmpeg."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest
from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtWidgets import QApplication

from stitchcut.core.filename_utils import render_merge_filename_template
from stitchcut.core.models import TaskStatus
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from tests.qt_wait import pump_until, wait_for_cut_source

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe"
)


def _audio(path: Path) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(path)],
        check=True, timeout=60,
    )
    return path


def _view(tmp_path: Path, name: str = "song.wav", label: str = "Intro") -> tuple[CutView, QueueManager]:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    view.set_source(_audio(tmp_path / name))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(out))
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:02")
    view.txt_label.setText(label)
    return view, qm


def _cut_and_list(view: CutView, qm: QueueManager, tmp_path: Path) -> list[str]:
    view.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and not view._batch_active(), 60)
    assert all(t.status is TaskStatus.COMPLETED for t in qm.get_tasks()), [t.error_message for t in qm.get_tasks()]
    return sorted(p.name for p in (tmp_path / "out").iterdir() if not p.name.startswith("."))


@pytest.mark.parametrize("label", ["Intro", ""])
@pytest.mark.parametrize("index", [0, 1, 2, 3])
def test_every_cut_template_gives_the_previewed_file_and_no_placeholder(tmp_path, index, label):
    view, qm = _view(tmp_path, label=label)
    view.combo_cut_template.setCurrentIndex(index)
    preview = view.lbl_filename_preview.text()

    files = _cut_and_list(view, qm, tmp_path)

    assert files == [preview]
    assert "{" not in preview and "}" not in preview


def test_the_default_name_ends_with_the_label(tmp_path):
    """The label typed next to the times was left out of the name, without a word."""
    view, qm = _view(tmp_path, label="Mój opis")
    assert view.combo_cut_template.currentData() == "{source}_{start}-{end}"
    assert view.lbl_filename_preview.text() == "song_00h00m01s-00h00m02s_Mój_opis.wav"
    assert _cut_and_list(view, qm, tmp_path) == ["song_00h00m01s-00h00m02s_Mój_opis.wav"]


def test_the_default_name_without_a_label_is_source_start_end(tmp_path):
    view, qm = _view(tmp_path, label="")
    assert _cut_and_list(view, qm, tmp_path) == ["song_00h00m01s-00h00m02s.wav"]


def test_preview_shows_the_extension_of_the_chosen_format(tmp_path):
    view, qm = _view(tmp_path)
    view.chk_fmt_original.setChecked(False)
    view.chk_fmt_mp3.setChecked(True)
    preview = view.lbl_filename_preview.text()
    assert preview.endswith(".mp3")
    assert _cut_and_list(view, qm, tmp_path) == [preview]


def test_preview_shows_every_file_when_several_formats_are_chosen(tmp_path):
    view, qm = _view(tmp_path)
    view.chk_fmt_mp3.setChecked(True)
    view.chk_fmt_flac.setChecked(True)
    previewed = sorted(view.lbl_filename_preview.text().split(", "))
    assert len(previewed) == 3
    assert _cut_and_list(view, qm, tmp_path) == previewed


def test_preview_knows_about_a_file_already_in_the_folder(tmp_path):
    view, qm = _view(tmp_path, label="")
    assert view.lbl_filename_preview.text() == "song_00h00m01s-00h00m02s.wav"
    assert _cut_and_list(view, qm, tmp_path) == ["song_00h00m01s-00h00m02s.wav"]
    QCoreApplication.processEvents()
    assert view.lbl_filename_preview.text() == "song_00h00m01s-00h00m02s_2.wav"


def test_preview_follows_the_output_folder(tmp_path):
    view, _ = _view(tmp_path, label="")
    other = tmp_path / "other"
    other.mkdir()
    (other / "song_00h00m01s-00h00m02s.wav").write_bytes(b"x")
    view.txt_output_dir.setText(str(other))
    assert view.lbl_filename_preview.text() == "song_00h00m01s-00h00m02s_2.wav"


def test_preview_with_a_wrong_range_promises_nothing(tmp_path):
    view, _ = _view(tmp_path)
    view.txt_end_time.setText("00:00:00")
    assert not view.btn_cut_now.isEnabled()
    assert view.lbl_filename_preview.text() == "-"


# --- paste window ---------------------------------------------------------------------


def _preview_names(dialog: PasteRangesDialog) -> list[str]:
    names: list[str] = []
    for row in range(dialog.table_preview.rowCount()):
        names.extend(dialog.table_preview.item(row, 5).text().split(", "))
    return names


def _cut_from_paste_window(view: CutView, qm: QueueManager, tmp_path: Path, choose) -> tuple[list[str], list[str]]:
    """Clicks through the real window: fills it, reads the preview, presses Add & Cut Now."""
    seen: list[list[str]] = []

    def in_dialog() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, PasteRangesDialog)
        dialog.txt_ranges_input.setPlainText("00:00:01 - 00:00:02 Intro\n00:00:02 - 00:00:03\n00:00:03 - 00:00:04 Outro")
        choose(dialog)
        seen.append(_preview_names(dialog))
        dialog.btn_cut_now.click()

    QTimer.singleShot(0, in_dialog)
    view.btn_paste_ranges.click()
    assert pump_until(lambda: not qm.is_running and not view._batch_active(), 60)
    files = sorted(p.name for p in (tmp_path / "out").iterdir() if not p.name.startswith("."))
    return sorted(seen[0]), files


PASTE_TEMPLATES = [
    "auto",
    "{index}_{label}_{start}-{end}",
    "{label}_{start}-{end}",
    "{source}_{index}",
]


@pytest.mark.parametrize("template", PASTE_TEMPLATES)
def test_every_paste_template_gives_the_previewed_files(tmp_path, template):
    view, qm = _view(tmp_path, label="")

    def choose(dialog: PasteRangesDialog) -> None:
        assert dialog.combo_template.findData(template) >= 0
        dialog.combo_template.setCurrentIndex(dialog.combo_template.findData(template))

    previewed, files = _cut_from_paste_window(view, qm, tmp_path, choose)

    assert previewed == files
    assert not any("{" in f for f in files)


def test_custom_paste_template_gives_the_previewed_files(tmp_path):
    view, qm = _view(tmp_path, label="")

    def choose(dialog: PasteRangesDialog) -> None:
        dialog.combo_template.setCurrentIndex(dialog.combo_template.findData("custom"))
        dialog.txt_custom_template.setText("{idx}-{source}")

    previewed, files = _cut_from_paste_window(view, qm, tmp_path, choose)

    assert files == ["01-song.wav", "02-song.wav", "03-song.wav"]
    assert previewed == files


def test_paste_window_shows_all_chosen_formats(tmp_path):
    view, qm = _view(tmp_path, label="")
    view.chk_fmt_mp3.setChecked(True)

    previewed, files = _cut_from_paste_window(view, qm, tmp_path, lambda dialog: None)

    assert len(files) == 6
    assert previewed == files


def test_paste_window_starts_with_the_template_chosen_in_the_view(tmp_path):
    view, qm = _view(tmp_path, label="")
    view.combo_cut_template.setCurrentIndex(view.combo_cut_template.findData("{label}_{start}-{end}"))
    chosen: list[str] = []

    previewed, files = _cut_from_paste_window(
        view, qm, tmp_path, lambda dialog: chosen.append(dialog.get_selected_template())
    )

    assert chosen == ["{label}_{start}-{end}"]
    assert previewed == files


def test_paste_window_keeps_a_view_template_missing_from_its_list(tmp_path):
    dialog = PasteRangesDialog(
        source_path=Path("src.wav"), total_duration=60.0,
        template="{source}_{idx}_{start}-{end}_{label}", target_ext="wav",
    )
    assert dialog.get_selected_template() == "{source}_{idx}_{start}-{end}_{label}"
    dialog.txt_ranges_input.setPlainText("00:00:01 - 00:00:02 Intro")
    QCoreApplication.processEvents()
    assert dialog.table_preview.item(0, 5).text() == "src_01_00h00m01s-00h00m02s_Intro.wav"


def test_default_paste_view_template_keeps_labels_in_names():
    dialog = PasteRangesDialog(
        source_path=Path("src.wav"), total_duration=60.0, template="{source}_{start}-{end}", target_ext="wav",
    )
    assert dialog.get_selected_template() == "auto"
    dialog.txt_ranges_input.setPlainText("00:00:01 - 00:00:02 Intro")
    QCoreApplication.processEvents()
    assert dialog.table_preview.item(0, 5).text() == "src_00h00m01s-00h00m02s_Intro.wav"
    dialog.txt_ranges_input.setPlainText("00:00:01 - 00:00:02")
    QCoreApplication.processEvents()
    assert dialog.table_preview.item(0, 5).text() == "src_00h00m01s-00h00m02s.wav"


def test_a_typed_pattern_without_a_label_stays_without_it():
    dialog = PasteRangesDialog(source_path=Path("src.wav"), total_duration=60.0, target_ext="wav")
    dialog.combo_template.setCurrentIndex(dialog.combo_template.findData("custom"))
    dialog.txt_ranges_input.setPlainText("00:00:01 - 00:00:02 Intro")
    QCoreApplication.processEvents()
    assert dialog.table_preview.item(0, 5).text() == "src_00h00m01s-00h00m02s_Intro.wav"  # nothing typed yet
    dialog.txt_custom_template.setText("{source}_{start}-{end}")
    assert dialog.table_preview.item(0, 5).text() == "src_00h00m01s-00h00m02s.wav"


def test_the_paste_window_says_what_a_label_is():
    dialog = PasteRangesDialog(source_path=Path("src.wav"), total_duration=60.0, target_ext="wav")
    assert "label" in dialog.lbl_help.text() and "file name" in dialog.lbl_help.text()


def test_the_paste_window_keeps_headers_whole_and_the_end_of_names_in_sight():
    dialog = PasteRangesDialog(source_path=Path("src.wav"), total_duration=60.0, target_ext="wav")
    dialog.show()
    QCoreApplication.processEvents()
    header = dialog.table_preview.horizontalHeader()
    for column in range(header.count() - 1):  # the last one takes what is left, which depends on the font
        assert header.sectionSize(column) >= header.sectionSizeFromContents(column).width(), column
    # A name with spaces keeps its end (times and label) in sight, not only its first words.
    assert not dialog.table_preview.wordWrap()
    assert dialog.table_preview.textElideMode() is Qt.TextElideMode.ElideMiddle
    # A wider window gives its room to the names.
    before = header.sectionSize(5), header.sectionSize(6)
    dialog.resize(dialog.width() + 300, dialog.height())
    QCoreApplication.processEvents()
    assert (header.sectionSize(5), header.sectionSize(6)) == (before[0] + 300, before[1])
    dialog.close()


def test_every_merge_template_is_filled_in(tmp_path):
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    files = [Path("2024-01-02_a.wav"), Path("2024-01-03_b.wav")]
    for i in range(view.combo_template.count()):
        template = view.combo_template.itemData(i)
        if template != "custom":
            assert "{" not in render_merge_filename_template(template, files, "wav")
