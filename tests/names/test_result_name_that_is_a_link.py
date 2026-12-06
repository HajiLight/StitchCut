"""A result name that is a symbolic link, and an output folder that is a junction.

Redteam 3, C-07: the path of the result was resolved as a whole, which follows a link that has the
result's name.  "wyniki/sym.wav" (a link to "zrodla/t2.wav") made the result "zrodla/t2_2.wav",
beside the source; "wyniki/wiszacy.wav" (a link to a missing file) made "poza/nie_ma.wav", in a
folder the user never chose.  Now only the folder is resolved: a link is a taken name, and the
result is "wyniki/sym_2.wav".  A junction for the folder is the same folder on disk; the result's
path names the real folder.

Real links (a file link needs the developer mode or the right to create links, otherwise those
tests are skipped; a junction never needs it) and real FFmpeg.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from stitchcut.core.filename_utils import resolve_filename_collision
from stitchcut.core.models import CutTaskConfig, MergeTaskConfig, TaskItem, TaskStatus, TaskType, TimeRange
from stitchcut.services.queue_manager import QueueManager
from tests.media_files import write_wav
from tests.qt_wait import pump_until

pytestmark = [
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available"),
    pytest.mark.skipif(sys.platform != "win32", reason="Windows links and junctions"),
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


@pytest.fixture
def folders(tmp_path):
    src, out, outside = tmp_path / "zrodla", tmp_path / "wyniki", tmp_path / "poza"
    for d in (src, out, outside):
        d.mkdir()
    source = write_wav(src / "t2.wav", seconds=2.0)
    try:
        os.symlink(source, out / "sym.wav")
        os.symlink(outside / "nie_ma.wav", out / "wiszacy.wav")
    except OSError as e:  # no right to create file links on this computer
        pytest.skip(f"cannot create a symbolic link here: {e}")
    return source, out, outside


def run(tmp_path, task: TaskItem) -> TaskItem:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    qm.add_task(task)
    qm.start_queue()
    done = qm.get_task(task.task_id)
    assert pump_until(lambda: done.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.has_live_process, 60)
    assert done.status is TaskStatus.COMPLETED, done.error_message
    return done


def cut(source: Path, output: Path) -> TaskItem:
    return TaskItem("c1", TaskType.CUT, "t2", output.name,
                    cut_config=CutTaskConfig(source_path=source, time_range=TimeRange(0.5, 1.5), output_path=output))


@pytest.mark.parametrize("name, expected", [("sym.wav", "sym_2.wav"), ("wiszacy.wav", "wiszacy_2.wav")])
def test_a_cut_named_like_a_link_stays_in_the_chosen_folder(tmp_path, folders, name, expected):
    source, out, outside = folders
    before = md5(source)
    done = run(tmp_path, cut(source, out / name))
    assert done.output_path == (out / expected).resolve()
    assert done.output_path.is_file() and not done.output_path.is_symlink()
    assert (out / name).is_symlink(), "the user's link stays a link"
    assert sorted(p.name for p in source.parent.iterdir()) == ["t2.wav"] and md5(source) == before
    assert list(outside.iterdir()) == []


def test_a_merge_named_like_a_link_stays_in_the_chosen_folder(tmp_path, folders):
    source, out, outside = folders
    other = write_wav(tmp_path / "b.wav", seconds=0.5)
    done = run(tmp_path, TaskItem("m1", TaskType.MERGE, "[2]", "sym.wav",
                                  merge_config=MergeTaskConfig(input_paths=(source, other), output_path=out / "sym.wav")))
    assert done.output_path == (out / "sym_2.wav").resolve()
    assert sorted(p.name for p in source.parent.iterdir()) == ["t2.wav"]


def test_the_preview_of_names_counts_a_link_as_taken(folders):
    _, out, _ = folders
    assert resolve_filename_collision(out / "wiszacy.wav").name == "wiszacy_2.wav"
    assert resolve_filename_collision(out / "sym.wav").name == "sym_2.wav"


def test_a_junction_folder_gives_the_real_folder(tmp_path):
    real = tmp_path / "prawdziwy"
    real.mkdir()
    junction = tmp_path / "skrot"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(real)], check=True, capture_output=True)
    try:
        source = write_wav(tmp_path / "src.wav", seconds=2.0)
        done = run(tmp_path, cut(source, junction / "j.wav"))
        assert done.output_path == (real / "j.wav").resolve(), "the path names the folder the file is in"
        assert (real / "j.wav").is_file()
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(junction)], check=True)  # the junction only
    assert (real / "j.wav").is_file()
