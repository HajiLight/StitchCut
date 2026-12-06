"""A result rejected by the check is named in the language of the program, and both names are kept.

Before, it was always BLAD_WALIDACJI_..., also in English.  Now English
VALIDATION_FAILED_..., Polish BLAD_WALIDACJI_..., and every place of the program must know both,
also after the language changes.  The rejection is made by the real check with its former tolerance:
WAV at 16 kHz merged to raw .aac, whose length it refused before the encoder's last frame was counted.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest

from stitchcut.core.filename_utils import VALIDATION_FAILED_PREFIXES
from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType
from stitchcut.i18n.catalog import set_application_language
import stitchcut.services.audio_validator as audio_validator
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import pump_until
from tests.merge.test_extreme_sample_rates import tone_wav

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")


def _rejected_merge(qm: QueueManager, folder: Path, name: str, monkeypatch) -> TaskItem:
    monkeypatch.setattr(audio_validator, "_encoder_padding", lambda meta: (0.0, 0.0))
    files = (tone_wav(folder / f"{name}_a.wav", 16000, 1, 64000), tone_wav(folder / f"{name}_b.wav", 16000, 2, 64000))
    out = folder / f"{name}.aac"
    task_id = qm.add_task(TaskItem(
        task_id="", task_type=TaskType.MERGE, source_description="[2]", target_description=out.name,
        output_path=out, merge_config=MergeTaskConfig(input_paths=files, output_path=out, target_format="aac"),
    ))
    task = qm.get_task(task_id)
    qm.start_queue()
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.is_running, 120)
    assert task.status is TaskStatus.FAILED, "this merge is expected to be rejected by the check"
    return task


def _kept(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.startswith(tuple(VALIDATION_FAILED_PREFIXES.values())))


@pytest.mark.parametrize(("language", "prefix"), [("en", "VALIDATION_FAILED_"), ("pl", "BLAD_WALIDACJI_")])
def test_the_rejected_result_is_named_in_the_language_of_the_program(tmp_path, language, prefix, monkeypatch):
    set_application_language(language)
    out = tmp_path / "out"
    out.mkdir()
    qm = QueueManager(config_dir=tmp_path / "cfg")
    task = _rejected_merge(qm, out, "wynik", monkeypatch)
    kept = _kept(out)
    assert len(kept) == 1 and kept[0].startswith(prefix) and kept[0].endswith(".aac"), kept
    assert kept[0] in task.error_message  # the message names the file the user will find
    assert not (out / "wynik.aac").exists()


def test_both_names_live_side_by_side_and_survive_a_restart(tmp_path, monkeypatch):
    """English first, then Polish in the same folder: nothing is overwritten, cleaned up or mistaken."""
    out = tmp_path / "out"
    out.mkdir()
    config = tmp_path / "cfg"
    set_application_language("en")
    _rejected_merge(QueueManager(config_dir=config), out, "wynik", monkeypatch)
    set_application_language("pl")
    _rejected_merge(QueueManager(config_dir=config), out, "wynik", monkeypatch)

    kept = _kept(out)
    assert [n.split("_")[0] for n in kept] == ["BLAD", "VALIDATION"], kept

    # The next start sweeps the leftovers of interrupted tasks: a kept result is never one.
    QueueManager(config_dir=config)
    assert _kept(out) == kept
    # A new merge of the same name gets the plain name, not one of the kept ones.
    assert not (out / "wynik.aac").exists()

