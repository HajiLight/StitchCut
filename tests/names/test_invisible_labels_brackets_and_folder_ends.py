"""Small things of names, the range parser and the output folder.

Redteam 3, B-05 and B-12:
- a label of only invisible characters (a zero-width space pasted with the text) gave the word
  "output" in the name (01_output_00h00m00.500s-...wav);
- the minus sign U+2212 between the times was refused ("Invalid format"), though the parser
  already knows it as a minus;
- "(00:10 - 00:20)" gave the label "( - )" and "01. 00:10 - 00:20 Intro" the label "01. - Intro";
- an output folder ending with a dot or a space: Windows removes it, so "kropka." was shown while
  the files went to "kropka", and "x. . " ended with "folder not found" after an empty "x" was made.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.filename_utils import effective_cut_template, label_for_name, render_cut_filename_template
from stitchcut.core.models import CutTaskConfig, TaskItem, TaskType, TimeRange
from stitchcut.core.time_utils import parse_range_line
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.error_display import output_folder_problem
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


@pytest.mark.parametrize("label", ["\u200b", "\ufeff", "\u200b\u200c\u200d", " . "])
def test_a_label_with_nothing_to_see_is_no_label(label):
    assert label_for_name(label) == ""
    template = effective_cut_template("auto", bool(label_for_name(label)))
    name = render_cut_filename_template(template, Path("nagranie.wav"), 1, TimeRange(0.5, 1.5, label=label), "wav")
    assert name == "nagranie_00h00m00.500s-00h00m01.500s.wav"
    name = render_cut_filename_template("{label}_{start}-{end}", Path("nagranie.wav"), 1, TimeRange(0.5, 1.5, label=label), "wav")
    assert "output" not in name


@pytest.mark.parametrize("label, kept", [("Intro", "Intro"), ("a b", "a_b"), ("\U0001F3B5", "\U0001F3B5"), ("x\u200b", "x")])
def test_a_label_that_is_there_stays(label, kept):
    assert label_for_name(label) == kept


def test_the_cut_tab_names_it_like_a_range_without_a_label(tmp_path):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_source(write_wav(tmp_path / "nagranie.wav", seconds=2.0))
    wait_for_cut_source(view)
    # "auto": the template the paste window uses, chosen by whether the range has a label.
    [plain] = view._create_cut_task_items(TimeRange(0.5, 1.5), index=1, template="auto")
    [invisible] = view._create_cut_task_items(TimeRange(0.5, 1.5, label="\u200b"), index=1, template="auto")
    assert invisible.target_description == plain.target_description == "nagranie_00h00m00.500s-00h00m01.500s.wav"


@pytest.mark.parametrize(
    "line, label",
    [
        ("00:10 \u2212 00:20", None),
        ("00:10\u221200:20 Intro", "Intro"),
        ("(00:10 - 00:20)", None),
        ("(00:10 - 00:20) Intro", "Intro"),
        ("[00:10 - 00:20] Track", "Track"),
        ("Intro (00:10 - 00:20)", "Intro"),
        ("01. 00:10 - 00:20 Intro", "01. Intro"),
        ("3) 00:10 - 00:20 Outro", "3) Outro"),
        ("Intro 00:10 - 00:20 Live", "Intro - Live"),
        ("2024 00:10 - 00:20 Rok", "2024 - Rok"),
        ("00:10 - 00:20 (live)", "(live)"),
    ],
)
def test_range_lines(line, label):
    found, warning = parse_range_line(line)
    assert warning is None, warning
    assert (found.start_seconds, found.end_seconds, found.label) == (10.0, 20.0, label)


def test_a_minus_sign_in_front_of_a_time_is_still_a_negative_time():
    found, warning = parse_range_line("00:10 - \u221200:20")
    assert found is None and warning is not None


needs_windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows removes the dot or space")


@needs_windows
@pytest.mark.parametrize("end", ["kropka.", "x. . ", "a./b", "trzy...", "spacja /b"])
def test_a_folder_name_windows_would_change_is_refused(tmp_path, end):
    text = str(tmp_path / end)
    problem = output_folder_problem(text, lambda s: s)
    assert problem and "dot or the space" in problem


@needs_windows
@pytest.mark.parametrize("end", ["ok", "z.kropka", ".ukryty", "a/../b", "spacja "])
def test_other_folders_pass(tmp_path, end):
    # A space at the end of the whole field is only the end of the typed text: it is trimmed.
    assert output_folder_problem(str(tmp_path / end), lambda s: s) is None


@needs_windows
def test_the_cut_tab_refuses_it_before_anything_is_made(tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(write_wav(tmp_path / "src.wav", seconds=2.0))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "wyniki" / "x. . "))
    view.txt_start_time.setText("0.5")
    view.txt_end_time.setText("1.5")
    view.btn_cut_now.click()
    assert qm.get_tasks() == []
    assert "x. ." in view.lbl_status.text(), view.lbl_status.text()
    assert not (tmp_path / "wyniki").exists()


@needs_windows
def test_a_task_from_an_earlier_session_with_such_a_folder_says_so(tmp_path):
    task = TaskItem("t1", TaskType.CUT, cut_config=CutTaskConfig(
        source_path=tmp_path / "src.wav", time_range=TimeRange(0.0, 1.0),
        output_path=Path(str(tmp_path / "kropka.")) / "out.wav"))
    with pytest.raises(ValueError, match="kropka"):
        QueueManager._check_output_folder(task)
