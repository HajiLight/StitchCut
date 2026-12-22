"""Audit log and operational history service for StitchCut.

Records all completed, failed, or cancelled merge and cut tasks.
Provides atomic persistence, corrupted file recovery, text searching,
and multi-field filtering.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import json
import logging
import os
from pathlib import Path
from typing import Any
import uuid


from stitchcut.core.paths import get_app_data_dir

from stitchcut.core.models import TaskStatus, TaskType, TimeRange
from stitchcut.services.saved_state import keep_copy_of_damaged_file, number_or, text_or_none

logger = logging.getLogger(__name__)


class HistoryUnavailableError(OSError):
    """history.json exists but cannot be read right now (e.g. locked by another program)."""


@dataclass
class HistoryEntry:
    """Historical audit record for an executed media operation."""
    id: str
    timestamp: str  # ISO 8601 string
    task_type: TaskType
    input_paths: list[Path]
    output_path: Path | None
    output_format: str
    status: TaskStatus
    execution_time_sec: float
    command: list[str]
    time_range: TimeRange | None = None
    label: str | None = None
    validation_details: dict[str, Any] | None = None
    stderr_log: str = ""
    error_message: str | None = None
    conversion_plan_text: str | None = None
    verification_level: str | None = None


class HistoryService:
    """Service providing persistence and query capabilities for execution history."""

    MAX_ENTRIES: int = 1000

    def __init__(self, config_dir: Path | None = None) -> None:
        if config_dir is not None:
            self.config_dir = Path(config_dir).resolve()
        else:
            self.config_dir = get_app_data_dir()

        self.history_file = self.config_dir / "history.json"
        self._entries: list[HistoryEntry] = []
        # Entries recorded while history.json could not be read (e.g. locked for a
        # moment by an antivirus or sync tool).  They are written together with the
        # file's real content on the next successful read - never instead of it.
        self._pending: list[HistoryEntry] = []
        # history.json is there but its last read failed (held by another program).
        self.file_unread = False
        # The copy kept when history.json was found damaged (the history then starts empty).
        self.damaged_copy: Path | None = None
        self._load()


    def add_entry(self, entry: HistoryEntry) -> None:
        """Appends a new historical entry and saves to disk, merging with on-disk state.

        If history.json cannot be read right now, the entry is kept in memory and
        written on the next successful read; the file is not touched, because writing
        without its current content would erase the history.
        """
        self._pending = [e for e in self._pending if not self._same_attempt(e, entry)] + [entry]
        if not self._load():
            self._merge_into_entries([entry])
            logger.warning(
                "History file %s is temporarily unreadable; entry %s kept in memory and will be saved later",
                self.history_file, entry.id,
            )
            return
        self._save()
        self._pending.clear()

    @property
    def has_unsaved_entries(self) -> bool:
        """True while some entries are only in memory, because the file could not be written."""
        return bool(self._pending)

    def save_pending(self) -> None:
        """Writes the entries still in memory.  Raises OSError when the file is still not writable."""
        if self._pending and self._load():
            self._save()
            self._pending.clear()

    @staticmethod
    def _same_attempt(a: HistoryEntry, b: HistoryEntry) -> bool:
        """A retried task keeps its id, so one id can have many attempts; each has its own time."""
        return a.id == b.id and a.timestamp == b.timestamp

    def _merge_into_entries(self, new_entries: list[HistoryEntry]) -> None:
        """Puts ``new_entries`` (oldest first) on top of the list, replacing the same attempts."""
        for entry in new_entries:
            self._entries = [e for e in self._entries if not self._same_attempt(e, entry)]
            self._entries.insert(0, entry)
        if len(self._entries) > self.MAX_ENTRIES:
            self._entries = self._entries[:self.MAX_ENTRIES]

    def get_entries(self) -> list[HistoryEntry]:
        """Returns all history entries (newest first)."""
        return list(self._entries)

    def filter_entries(
        self,
        status: TaskStatus | None = None,
        task_type: TaskType | None = None,
        search_query: str | None = None,
        shown_text: Callable[[HistoryEntry], str] = lambda _: "",
    ) -> list[HistoryEntry]:
        """Filters entries by status, task_type, and substring search.

        ``shown_text``: what the window writes for an entry besides its stored texts, searched too.
        """
        results = self._entries

        if status is not None:
            results = [e for e in results if e.status == status]

        if task_type is not None:
            results = [e for e in results if e.task_type == task_type]

        if search_query and search_query.strip():
            query = search_query.strip().lower()
            typed_range = query.replace("-", "–")  # keyboards have no such dash
            matched: list[HistoryEntry] = []
            for e in results:
                # Search in input filenames
                in_inputs = any(query in p.name.lower() or query in str(p).lower() for p in e.input_paths)
                in_output = query in e.output_path.name.lower() or query in str(e.output_path).lower() if e.output_path else False
                in_label = query in e.label.lower() if e.label else False
                in_cmd = any(query in c.lower() for c in e.command)
                in_err = query in e.error_message.lower() if e.error_message else False

                if in_inputs or in_output or in_label or in_cmd or in_err or typed_range in shown_text(e).lower().replace("-", "–"):
                    matched.append(e)
            results = matched

        return results


    def clear_history(self) -> None:
        """Purges all entries from history and commits to disk."""
        self._entries.clear()
        self._pending.clear()
        self._save()

    def _save(self) -> None:
        """Atomically saves the entries list to history.json."""
        self.config_dir.mkdir(parents=True, exist_ok=True)
        temp_file = self.config_dir / f".tmp_{uuid.uuid4().hex[:8]}_history.json"

        data = [self._entry_to_dict(e) for e in self._entries]

        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())

            os.replace(temp_file, self.history_file)
            logger.debug("Successfully saved %d history entries to %s", len(self._entries), self.history_file)
        except OSError as e:
            logger.error("Failed to save history to %s: %s", self.history_file, e)
            if temp_file.exists():
                try:
                    temp_file.unlink()
                except OSError as cleanup_err:
                    logger.warning("Could not delete temp history file %s: %s", temp_file, cleanup_err)
            raise

    def _load(self) -> bool:
        """Loads entries from history.json, backing up corrupted files if needed.

        Returns False when the file exists but cannot be read (I/O error); the
        in-memory entries are then left as they are.  Pending entries are merged in
        after every successful read.
        """
        if not self.history_file.exists():
            self.file_unread = False
            self._entries = []
            self._merge_into_entries(self._pending)
            return True

        try:
            with open(self.history_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, list):
                raise ValueError(f"History file content must be a JSON array, got {type(data)}")

            entries: list[HistoryEntry] = []
            for item in data:
                if not isinstance(item, dict):
                    raise ValueError(f"History entry item must be a JSON object, got {type(item)}")
                entry = self._dict_to_entry(item)
                entries.append(entry)

            self._entries = entries
            logger.debug("Loaded %d history entries from %s", len(self._entries), self.history_file)

        except (json.JSONDecodeError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError) as e:
            logger.warning(
                "History file at %s is corrupted (%s). Preserving copy as .corrupted and resetting.",
                self.history_file,
                e,
            )
            self._preserve_corrupted_file()
            self._entries = []
        except OSError as e:
            # Not "empty": the content is just unreadable right now (locked file).
            logger.error("I/O error loading history file at %s: %s", self.history_file, e)
            self.file_unread = True
            return False
        self.file_unread = False
        self._merge_into_entries(self._pending)
        return True

    def read_again(self) -> bool:
        """Reads history.json again if its last read failed; True once it has been read."""
        return not self.file_unread or self._load()

    def _preserve_corrupted_file(self) -> None:
        """Keeps one copy of the damaged history.json (history.json.corrupted, .2 ...) and remembers it."""
        self.damaged_copy = keep_copy_of_damaged_file(self.history_file)

    def _entry_to_dict(self, entry: HistoryEntry) -> dict[str, Any]:
        """Serializes a HistoryEntry to a dictionary."""
        tr_dict = None
        if entry.time_range is not None:
            tr_dict = {
                "start_seconds": entry.time_range.start_seconds,
                "end_seconds": entry.time_range.end_seconds,
                "is_to_end": entry.time_range.is_to_end,
                "label": entry.time_range.label,
            }

        return {
            "id": entry.id,
            "timestamp": entry.timestamp,
            "task_type": entry.task_type.value,
            "input_paths": [str(p) for p in entry.input_paths],
            "output_path": str(entry.output_path) if entry.output_path else None,
            "output_format": entry.output_format,
            "status": entry.status.value,
            "execution_time_sec": entry.execution_time_sec,
            "command": entry.command,
            "time_range": tr_dict,
            "label": entry.label,
            "validation_details": entry.validation_details,
            "stderr_log": entry.stderr_log,
            "error_message": entry.error_message,
            "conversion_plan_text": entry.conversion_plan_text,
            "verification_level": entry.verification_level,
        }

    def _dict_to_entry(self, data: dict[str, Any]) -> HistoryEntry:
        """Deserializes a dictionary into HistoryEntry, raising ValueError/KeyError on invalid data."""
        entry_id = str(data["id"])
        ts = str(data.get("timestamp", datetime.now().isoformat()))
        task_type = TaskType(data["task_type"])
        input_paths = [Path(p) for p in data.get("input_paths", []) if isinstance(p, str)]
        out_p_raw = data.get("output_path")
        output_path = Path(out_p_raw) if out_p_raw else None
        output_format = str(data.get("output_format", "unknown"))
        status = TaskStatus(data.get("status", TaskStatus.COMPLETED.value))
        exec_time = number_or(data.get("execution_time_sec"), 0.0)
        cmd = [str(c) for c in data.get("command", [])]

        tr_data = data.get("time_range")
        time_range: TimeRange | None = None
        if isinstance(tr_data, dict):
            time_range = TimeRange(
                # Only shown: a time that is not a finite number is shown as none.
                start_seconds=number_or(tr_data.get("start_seconds"), 0.0),
                end_seconds=number_or(tr_data.get("end_seconds"), None),
                is_to_end=bool(tr_data.get("is_to_end", False)),
                label=text_or_none(tr_data.get("label")),
            )

        return HistoryEntry(
            id=entry_id,
            timestamp=ts,
            task_type=task_type,
            input_paths=input_paths,
            output_path=output_path,
            output_format=output_format,
            status=status,
            execution_time_sec=exec_time,
            command=cmd,
            time_range=time_range,
            label=text_or_none(data.get("label")),
            validation_details=data.get("validation_details") if isinstance(data.get("validation_details"), dict) else None,
            stderr_log=str(data.get("stderr_log", "")),
            error_message=text_or_none(data.get("error_message")),
            conversion_plan_text=text_or_none(data.get("conversion_plan_text")),
            verification_level=text_or_none(data.get("verification_level")),
        )
