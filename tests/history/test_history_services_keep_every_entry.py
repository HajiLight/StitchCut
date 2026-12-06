"""History services do not lose entries."""

from __future__ import annotations

import json
from pathlib import Path

from stitchcut.core.models import (
    TaskStatus,
    TaskType,
)
from stitchcut.services.history_service import HistoryEntry, HistoryService


def test_two_history_services_do_not_lose_each_others_entries(tmp_path: Path):
    """Two history services do not lose each others entries.

    Earlier: Two instances modifying history.json concurrently."""
    config_dir = tmp_path / "shared_config"
    config_dir.mkdir()

    hist_service_a = HistoryService(config_dir=config_dir)
    hist_service_b = HistoryService(config_dir=config_dir)

    entry_a = HistoryEntry(
        id="task_from_instance_A",
        timestamp="2026-10-29T00:00:00",
        task_type=TaskType.MERGE,
        input_paths=[tmp_path / "in1.wav"],
        output_path=tmp_path / "outA.wav",
        output_format="wav",
        status=TaskStatus.COMPLETED,
        execution_time_sec=1.5,
        command=["ffmpeg", "-i"],
    )
    hist_service_a.add_entry(entry_a)

    with open(hist_service_a.history_file, "r", encoding="utf-8") as f:
        data_after_a = json.load(f)
    assert any(e["id"] == "task_from_instance_A" for e in data_after_a)

    entry_b = HistoryEntry(
        id="task_from_instance_B",
        timestamp="2026-10-29T00:01:00",
        task_type=TaskType.CUT,
        input_paths=[tmp_path / "in2.wav"],
        output_path=tmp_path / "outB.wav",
        output_format="wav",
        status=TaskStatus.COMPLETED,
        execution_time_sec=0.8,
        command=["ffmpeg", "-i"],
    )
    hist_service_b.add_entry(entry_b)

    with open(hist_service_b.history_file, "r", encoding="utf-8") as f:
        final_disk_data = json.load(f)

    entry_ids_on_disk = [e["id"] for e in final_disk_data]
    assert "task_from_instance_A" in entry_ids_on_disk, (
        f"Data loss! Instance B overwrote history.json with stale state. "
        f"Entries on disk: {entry_ids_on_disk}"
    )


def test_one_history_service_keeps_every_entry(tmp_path: Path):
    """Single instance accumulates all entries correctly without loss."""
    config_dir = tmp_path / "single_config"
    config_dir.mkdir()
    hist = HistoryService(config_dir=config_dir)

    e1 = HistoryEntry("e1", "2026-10-29", TaskType.CUT, [], None, "wav", TaskStatus.COMPLETED, 1.0, [])
    e2 = HistoryEntry("e2", "2026-10-29", TaskType.CUT, [], None, "wav", TaskStatus.COMPLETED, 1.0, [])
    hist.add_entry(e1)
    hist.add_entry(e2)

    with open(hist.history_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    ids = [e["id"] for e in data]
    assert ids == ["e2", "e1"], f"Single instance failed to accumulate: {ids}"
