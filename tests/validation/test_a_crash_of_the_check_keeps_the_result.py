"""A crash of the check keeps the result."""

from __future__ import annotations

from PySide6.QtCore import QProcess

import stitchcut.services.process_runner as process_runner_module
from stitchcut.core.models import (
    TaskType,
)


def test_a_crash_of_the_check_keeps_the_result(tmp_path, monkeypatch):
    """An exception in the validation worker must not destroy the rendered audio.

    _on_validation_failed() calls _cleanup_temp_files(), so the finished output is
    deleted without the BLAD_WALIDACJI_ name that the specification requires for a
    failed verification. The encode may be perfectly good - the user just loses it.
    """
    from stitchcut.services.process_runner import FFmpegProcessRunner, RunnerState

    def exploding_validator(*args, **kwargs):
        raise RuntimeError("simulated crash inside the validation worker")

    monkeypatch.setattr(process_runner_module, "validate_output_file", exploding_validator)

    temp_out = tmp_path / ".tmp_rt17_out.wav"
    temp_out.write_bytes(b"RIFF" + b"\x00" * 256)
    runner = FFmpegProcessRunner()
    runner._task_type = TaskType.CUT
    runner._input_paths = ()
    runner._final_output_path = tmp_path / "out.wav"
    runner._temp_output_path = temp_out
    runner._expected_duration = 1.0
    runner._state = RunnerState.FFMPEG_RUNNING

    failures: list[str] = []
    runner.task_failed.connect(failures.append)
    runner._on_process_finished(0, QProcess.ExitStatus.NormalExit)
    runner.wait_for_validation_jobs(5000)

    preserved = list(tmp_path.glob("BLAD_WALIDACJI_*"))
    assert failures, "the validation crash was not reported at all"
    assert preserved, (
        "the produced file was deleted after a validation crash; no BLAD_WALIDACJI_* "
        f"copy kept (folder={[p.name for p in tmp_path.iterdir()]})"
    )
