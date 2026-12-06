"""Another program keeps writing a file under every next name of the result.

The runner looked for a free name (name_2, name_3, ...) without a limit: the name grew until the
system refused it and an exception left the task neither finished nor failed, with its temp file
on disk.  Now it tries a limited number of names and the task fails with a clear sentence.
"""

from __future__ import annotations

import errno
from pathlib import Path
import shutil
import sys

import pytest

from stitchcut.core.models import MergeTaskConfig
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.ffmpeg_builder import build_merge_command
import stitchcut.services.process_runner as process_runner_module
from stitchcut.services.process_runner import FFmpegProcessRunner
from tests.media_files import write_wav
from tests.qt_wait import pump_until

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

OTHER_PROGRAM = b"plik innego programu"


@pytest.mark.parametrize(("language", "words"), [
    ("pl", ("Nie udało się zapisać pliku wynikowego wynik.wav", "Nic nie zostało nadpisane")),
    ("en", ("The result wynik.wav could not be saved", "Nothing was overwritten")),
])
def test_a_name_taken_every_time_ends_the_task_with_a_sentence(tmp_path, monkeypatch, language, words):
    set_application_language(language)
    inputs = (write_wav(tmp_path / "a.wav", seconds=0.5), write_wav(tmp_path / "b.wav", seconds=0.5))
    final = tmp_path / "wynik.wav"
    cmd = build_merge_command(MergeTaskConfig(input_paths=inputs, output_path=final), temp_dir=tmp_path)

    real_resolve = process_runner_module.resolve_filename_collision
    names_tried: list[Path] = []

    def another_program_writes_there(target: Path) -> Path:
        name = real_resolve(target)
        name.write_bytes(OTHER_PROGRAM)  # right after the check, as a backup tool might
        names_tried.append(name)
        return name

    monkeypatch.setattr(process_runner_module, "resolve_filename_collision", another_program_writes_there)
    unhandled: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, error, tb: unhandled.append(error))

    runner = FFmpegProcessRunner()
    failures: list[str] = []
    completed: list[str] = []
    runner.task_failed.connect(failures.append)
    runner.task_completed.connect(completed.append)
    runner.start(cmd, final)
    assert pump_until(lambda: failures or completed or unhandled, 60), "the task neither ended nor failed"

    assert unhandled == []
    assert completed == []
    for word in words:
        assert word in failures[0], failures[0]
    assert len(names_tried) == process_runner_module._MAX_NAME_ATTEMPTS
    assert all(p.read_bytes() == OTHER_PROGRAM for p in names_tried), "a file of the other program was overwritten"
    assert not list(tmp_path.glob(".tmp_*")), "the temp file of the task stayed"
    assert not runner.is_running


@pytest.mark.parametrize(("language", "said", "not_said"), [
    ("pl", "Brak uprawnień do zapisu w folderze", "pod każdą kolejną nazwą"),
    ("en", "No permission to write in the folder", "under each next name"),
])
def test_another_system_error_while_looking_for_a_name_is_said_as_it_is(tmp_path, monkeypatch, language, said, not_said):
    """The folder refuses access while the names are checked: not the sentence about files appearing."""
    set_application_language(language)
    inputs = (write_wav(tmp_path / "a.wav", seconds=0.5), write_wav(tmp_path / "b.wav", seconds=0.5))
    final = tmp_path / "wynik.wav"
    final.write_bytes(OTHER_PROGRAM)  # the first name is taken, so the next one is checked
    cmd = build_merge_command(MergeTaskConfig(input_paths=inputs, output_path=final), temp_dir=tmp_path)

    def the_folder_refuses_access(target: Path) -> Path:
        raise PermissionError(errno.EACCES, "Access is denied", str(target))

    monkeypatch.setattr(process_runner_module, "resolve_filename_collision", the_folder_refuses_access)
    unhandled: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, error, tb: unhandled.append(error))

    runner = FFmpegProcessRunner()
    failures: list[str] = []
    completed: list[str] = []
    runner.task_failed.connect(failures.append)
    runner.task_completed.connect(completed.append)
    runner.start(cmd, final)
    assert pump_until(lambda: failures or completed or unhandled, 60), "the task neither ended nor failed"

    assert unhandled == [] and completed == []
    sentence = failures[0].splitlines()[0]
    assert said in sentence and str(tmp_path) in sentence, sentence
    assert not_said not in failures[0]
    assert "Access is denied" in failures[0]  # the system's own text stays in the details
    assert final.read_bytes() == OTHER_PROGRAM
    assert not list(tmp_path.glob(".tmp_*")), "the temp file of the task stayed"
    assert not runner.is_running
