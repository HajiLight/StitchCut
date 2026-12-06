"""A name typed by the user is kept as typed."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from stitchcut.core.models import (
    MergeTaskConfig,
    TaskItem,
    TaskType,
)
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import run_now, wait_for_queue

AudioFactory = Callable[..., Path]


class TestPreserveCustomNameFragment:
    """A name typed by the user is always kept as typed, also the word "fragment"."""


    def test_merge_execution_with_custom_name_fragment(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Queueing a merge task with output filename 'fragment.wav' must create 'fragment.wav'."""
        f1 = make_synthetic_audio("p1.wav", duration_sec=1.5)
        f2 = make_synthetic_audio("p2.wav", duration_sec=1.5)
        out = tmp_path / "fragment.wav"

        qm = QueueManager(config_dir=tmp_path)
        task = TaskItem(
            task_id="fragment-test",
            task_type=TaskType.MERGE,
            source_description="p1 + p2",
            target_description="fragment.wav",
            merge_config=MergeTaskConfig(input_paths=(f1, f2), output_path=out),
        )

        run_now(qm, task)
        assert wait_for_queue(qm, timeout_ms=15000)

        assert out.exists(), "Output file 'fragment.wav' was not created!"
        assert out.name == "fragment.wav"
        stored_task = qm.get_task("fragment-test")
        assert stored_task is not None
        assert stored_task.output_path == out
