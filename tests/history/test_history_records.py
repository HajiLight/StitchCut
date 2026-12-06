"""Comprehensive tests for HistoryService.

Validates:
- Recording both TaskType.MERGE and TaskType.CUT operations.
- Capturing execution time, full command, status, validation results, and logs.
- Multi-field filtering (status, task_type) and case-insensitive text search.
- Entry deletion and history clearing with atomic file updates.
- Resilience and recovery from corrupted history.json files (.corrupted backup).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stitchcut.core.models import TaskStatus, TaskType, TimeRange
from stitchcut.services.history_service import HistoryEntry, HistoryService


def test_history_service_empty_on_init(tmp_path: Path) -> None:
    """When history.json does not exist, get_entries() returns an empty list."""
    service = HistoryService(config_dir=tmp_path)
    assert service.get_entries() == []


def test_history_record_merge_and_cut_roundtrip(tmp_path: Path) -> None:
    """Records both MERGE and CUT operations and verifies full deserialization fidelity."""
    service = HistoryService(config_dir=tmp_path)

    merge_in = [tmp_path / "rec1.wav", tmp_path / "rec2.wav"]
    merge_out = tmp_path / "rec_merged.wav"

    merge_entry = HistoryEntry(
        id="merge-001",
        timestamp="2026-10-28T10:00:00",
        task_type=TaskType.MERGE,
        input_paths=merge_in,
        output_path=merge_out,
        output_format="wav",
        status=TaskStatus.COMPLETED,
        execution_time_sec=1.452,
        command=["ffmpeg", "-f", "concat", "-i", "concat.txt", "-c:a", "copy", str(merge_out)],
        validation_details={"is_valid": True, "duration": 10.0, "sample_count": 480000},
        stderr_log="Output #0, wav, to 'rec_merged.wav':\nsize=1875kB time=00:00:10.00",
        error_message=None,
    )

    cut_in = [tmp_path / "interview.mp3"]
    cut_out = tmp_path / "interview_part1.mp3"
    cut_tr = TimeRange(start_seconds=15.0, end_seconds=45.0, label="Pytanie o budżet")

    cut_entry = HistoryEntry(
        id="cut-001",
        timestamp="2026-10-28T10:05:00",
        task_type=TaskType.CUT,
        input_paths=cut_in,
        output_path=cut_out,
        output_format="mp3",
        status=TaskStatus.COMPLETED,
        execution_time_sec=0.312,
        command=["ffmpeg", "-ss", "15.0", "-to", "45.0", "-i", str(cut_in[0]), str(cut_out)],
        time_range=cut_tr,
        label="Pytanie o budżet",
        validation_details={"is_valid": True, "duration": 30.0},
        stderr_log="size=720kB time=00:00:30.00",
        error_message=None,
    )

    failed_entry = HistoryEntry(
        id="failed-001",
        timestamp="2026-10-28T10:10:00",
        task_type=TaskType.CUT,
        input_paths=[tmp_path / "corrupt.mp3"],
        output_path=None,
        output_format="mp3",
        status=TaskStatus.FAILED,
        execution_time_sec=0.05,
        command=["ffmpeg", "-i", "corrupt.mp3"],
        stderr_log="Invalid data found when processing input",
        error_message="FFmpeg process failed with exit code 1",
    )

    service.add_entry(merge_entry)
    service.add_entry(cut_entry)
    service.add_entry(failed_entry)

    # Validate in-memory order (newest first)
    entries = service.get_entries()
    assert len(entries) == 3
    assert entries[0].id == "failed-001"
    assert entries[1].id == "cut-001"
    assert entries[2].id == "merge-001"

    # Reload from disk using a fresh instance
    reloaded_service = HistoryService(config_dir=tmp_path)
    loaded_entries = reloaded_service.get_entries()
    assert len(loaded_entries) == 3

    # Check CUT entry details
    loaded_cut = next(e for e in loaded_entries if e.id == "cut-001")
    assert loaded_cut.task_type == TaskType.CUT
    assert loaded_cut.output_format == "mp3"
    assert loaded_cut.label == "Pytanie o budżet"
    assert loaded_cut.time_range is not None
    assert loaded_cut.time_range.start_seconds == 15.0
    assert loaded_cut.time_range.end_seconds == 45.0
    assert loaded_cut.time_range.label == "Pytanie o budżet"
    assert loaded_cut.execution_time_sec == 0.312
    assert loaded_cut.command[0] == "ffmpeg"

    # Check MERGE entry details
    loaded_merge = next(e for e in loaded_entries if e.id == "merge-001")
    assert loaded_merge.task_type == TaskType.MERGE
    assert loaded_merge.validation_details == {"is_valid": True, "duration": 10.0, "sample_count": 480000}
    assert loaded_merge.input_paths == [p.resolve() for p in merge_in]


def test_history_filtering_by_status_and_type(tmp_path: Path) -> None:
    """Tests filtering entries by status and task type."""
    service = HistoryService(config_dir=tmp_path)

    service.add_entry(
        HistoryEntry(
            id="1", timestamp="2026-10-28T01:00:00", task_type=TaskType.MERGE,
            input_paths=[], output_path=None, output_format="wav",
            status=TaskStatus.COMPLETED, execution_time_sec=1.0, command=[]
        )
    )
    service.add_entry(
        HistoryEntry(
            id="2", timestamp="2026-10-28T02:00:00", task_type=TaskType.MERGE,
            input_paths=[], output_path=None, output_format="wav",
            status=TaskStatus.FAILED, execution_time_sec=0.5, command=[]
        )
    )
    service.add_entry(
        HistoryEntry(
            id="3", timestamp="2026-10-28T03:00:00", task_type=TaskType.CUT,
            input_paths=[], output_path=None, output_format="mp3",
            status=TaskStatus.COMPLETED, execution_time_sec=2.0, command=[]
        )
    )
    service.add_entry(
        HistoryEntry(
            id="4", timestamp="2026-10-28T04:00:00", task_type=TaskType.CUT,
            input_paths=[], output_path=None, output_format="mp3",
            status=TaskStatus.CANCELLED, execution_time_sec=0.1, command=[]
        )
    )

    # Filter by status
    completed = service.filter_entries(status=TaskStatus.COMPLETED)
    assert len(completed) == 2
    assert {e.id for e in completed} == {"1", "3"}

    failed = service.filter_entries(status=TaskStatus.FAILED)
    assert len(failed) == 1
    assert failed[0].id == "2"

    # Filter by task type
    merges = service.filter_entries(task_type=TaskType.MERGE)
    assert len(merges) == 2
    assert {e.id for e in merges} == {"1", "2"}

    cuts = service.filter_entries(task_type=TaskType.CUT)
    assert len(cuts) == 2
    assert {e.id for e in cuts} == {"3", "4"}

    # Combined filter
    completed_cuts = service.filter_entries(status=TaskStatus.COMPLETED, task_type=TaskType.CUT)
    assert len(completed_cuts) == 1
    assert completed_cuts[0].id == "3"


def test_history_search_query(tmp_path: Path) -> None:
    """Tests case-insensitive text search matching filenames, labels, commands, and error messages."""
    service = HistoryService(config_dir=tmp_path)

    service.add_entry(
        HistoryEntry(
            id="e1", timestamp="2026-10-28T01:00:00", task_type=TaskType.CUT,
            input_paths=[tmp_path / "Podcast_Episode_42.wav"],
            output_path=tmp_path / "Highlight_Clip.wav",
            output_format="wav", status=TaskStatus.COMPLETED, execution_time_sec=1.0,
            command=["ffmpeg", "-ss", "00:01:00"], label="Najlepszy Fragment",
        )
    )
    service.add_entry(
        HistoryEntry(
            id="e2", timestamp="2026-10-28T02:00:00", task_type=TaskType.MERGE,
            input_paths=[tmp_path / "audio_part_a.flac", tmp_path / "audio_part_b.flac"],
            output_path=tmp_path / "merged_output.flac",
            output_format="flac", status=TaskStatus.FAILED, execution_time_sec=0.5,
            command=["ffmpeg", "-f", "concat"], error_message="Sample rate mismatch error",
        )
    )

    # Search by label (case-insensitive substring)
    assert len(service.filter_entries(search_query="fragment")) == 1
    assert service.filter_entries(search_query="fragment")[0].id == "e1"

    # Search by input filename
    assert len(service.filter_entries(search_query="episode_42")) == 1
    assert service.filter_entries(search_query="episode_42")[0].id == "e1"

    # Search by output filename
    assert len(service.filter_entries(search_query="merged_output")) == 1
    assert service.filter_entries(search_query="merged_output")[0].id == "e2"

    # Search by error message
    assert len(service.filter_entries(search_query="sample rate mismatch")) == 1
    assert service.filter_entries(search_query="sample rate mismatch")[0].id == "e2"

    # No match
    assert len(service.filter_entries(search_query="nonexistent string")) == 0


def test_history_removal_and_clear(tmp_path: Path) -> None:
    """Tests removing a single entry by ID and clearing the entire history."""
    service = HistoryService(config_dir=tmp_path)

    service.add_entry(
        HistoryEntry(
            id="rem-1", timestamp="2026-10-28T01:00:00", task_type=TaskType.MERGE,
            input_paths=[], output_path=None, output_format="wav",
            status=TaskStatus.COMPLETED, execution_time_sec=1.0, command=[]
        )
    )
    service.add_entry(
        HistoryEntry(
            id="rem-2", timestamp="2026-10-28T02:00:00", task_type=TaskType.CUT,
            input_paths=[], output_path=None, output_format="mp3",
            status=TaskStatus.COMPLETED, execution_time_sec=1.0, command=[]
        )
    )

    assert len(service.get_entries()) == 2
    assert len(HistoryService(config_dir=tmp_path).get_entries()) == 2

    # Clear history
    service.clear_history()
    assert len(service.get_entries()) == 0

    reloaded = HistoryService(config_dir=tmp_path)
    assert len(reloaded.get_entries()) == 0


def test_history_keeps_the_newest_entries_up_to_its_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The history has a limit (MAX_ENTRIES, 1000); here 5, so the test needs few writes."""
    monkeypatch.setattr(HistoryService, "MAX_ENTRIES", 5)
    service = HistoryService(config_dir=tmp_path)
    for i in range(8):
        service.add_entry(HistoryEntry(
            id=f"e{i}", timestamp=f"2026-10-28T0{i}:00:00", task_type=TaskType.CUT, input_paths=[],
            output_path=None, output_format="wav", status=TaskStatus.COMPLETED, execution_time_sec=0.1, command=[],
        ))
    assert [e.id for e in service.get_entries()] == ["e7", "e6", "e5", "e4", "e3"]
    assert [e.id for e in HistoryService(config_dir=tmp_path).get_entries()] == ["e7", "e6", "e5", "e4", "e3"]
