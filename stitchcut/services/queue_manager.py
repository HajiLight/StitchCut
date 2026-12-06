"""FIFO task queue management and background execution orchestration.

Features:
- Task snapshotting for full state isolation from subsequent UI changes.
- Immediate execution mode ("Merge Now" / "Cut Now").
- Guaranteed recording of every completed, failed, or cancelled task into HistoryService.
- Safe persistence in queue_state.json with detection of interrupted tasks across sessions.
- Zero hardcoded English UI strings.
- Complete queue manipulation (reorder, cancel, retry, remove, clear).
"""

from __future__ import annotations

import errno
from datetime import datetime
from functools import partial
import json
import logging
import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any
import uuid

from PySide6.QtCore import QObject, QTimer, Signal

from stitchcut.core.filename_utils import folder_name_windows_shortens, paths_written_for, reserved_folder_name
from stitchcut.core.paths import get_app_data_dir, is_network_path, path_length_limit, quick_exists, quick_resolve, resolve_output_path

from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MergeTaskConfig,
    MP3Config,
    AACConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.core.process_utils import AsyncJob
from stitchcut.core.audio_metadata import (
    FFprobeNotFoundError,
    check_for_damaged_samples,
    check_for_incomplete_files,
    find_ffprobe_executable,
)
from stitchcut.core.error_text import describe_os_error
from stitchcut.core.ffmpeg_version import check_ffmpeg_version
from stitchcut.services.disk_space import InsufficientDiskSpaceError, check_free_space, estimate_output_bytes
from stitchcut.services.ffmpeg_builder import FFmpegCommand, build_cut_command, build_merge_command
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.services.process_runner import FFmpegProcessRunner
from stitchcut.services.saved_state import finite_seconds, keep_copy_of_damaged_file, number_or, text_or_none
from stitchcut.services.workspace import OWN_TEMP_LIST as _OWN_TEMP_LIST, AppSettings, WorkspaceService

logger = logging.getLogger(__name__)

_STATE_SAVE_RETRY_MS = 2000
# The names the runner and the command builder give their temporary files.
_OWN_TEMP_OUTPUT = re.compile(r"\.tmp_[0-9a-f]{8}_.+")


class _PreparingCancelled(Exception):
    """The task was cancelled while its command was being built."""


class QueueManager(QObject):
    """Orchestrates sequential FIFO task execution via FFmpegProcessRunner."""

    task_added = Signal(TaskItem)
    task_removed = Signal(str)           # task_id
    task_started = Signal(TaskItem)
    task_progress = Signal(str, float)   # task_id, progress
    task_finished = Signal(TaskItem)
    task_error = Signal(str, str)        # task_id, error_message
    queue_state_changed = Signal()
    queue_completed = Signal()
    # queue_state.json could not be written (the system's text); said once until a save works.
    state_save_failed = Signal(str)
    # A finished task's history entry could not be written (the sentence for the user).
    history_save_failed = Signal(str)

    def __init__(
        self,
        config_dir: Path | None = None,
        history_service: HistoryService | None = None,
        process_runner: FFmpegProcessRunner | None = None,
        parent: QObject | None = None,
        settings: AppSettings | None = None,
    ) -> None:
        super().__init__(parent)

        if config_dir is not None:
            self.config_dir = Path(config_dir).resolve()
        else:
            self.config_dir = get_app_data_dir()

        # Tool paths come from the application settings.  MainWindow passes its live
        # settings object (the one the Settings tab edits), so a changed path applies
        # to the next task without a restart.  A standalone manager reads the saved
        # settings once here instead of re-reading workspace.json for every task.
        if settings is None:
            settings = WorkspaceService(config_dir=self.config_dir).load().settings
        self.settings = settings

        self.queue_file = self.config_dir / "queue_state.json"
        self.history_service = history_service or HistoryService(config_dir=self.config_dir)
        self._process_runner = process_runner or FFmpegProcessRunner(self)

        self._process_runner.progress_changed.connect(self._on_runner_progress)
        self._process_runner.task_completed.connect(self._on_runner_completed)
        self._process_runner.task_failed.connect(self._on_runner_failed)
        self._process_runner.task_cancelled.connect(self._on_runner_cancelled)
        if hasattr(self._process_runner, "temp_files_chosen"):
            self._process_runner.temp_files_chosen.connect(self._on_temp_files_chosen)
        if hasattr(self._process_runner, "result_name_chosen"):
            self._process_runner.result_name_chosen.connect(self._on_result_name_chosen)

        self._tasks: list[TaskItem] = []
        self._current_task: TaskItem | None = None
        self._is_queue_running = False
        # None: the whole queue runs (Queue tab "Start").  A set: only these tasks run
        # ("Merge now" / "Cut now"); other pending tasks keep waiting for the user.
        self._run_only_ids: set[str] | None = None
        # Worker job building the current task's command (phase before FFmpeg starts).
        self._preparing_job: AsyncJob | None = None
        self._preparing_cancelled = threading.Event()
        self._task_start_time: datetime | None = None

        self._state_save_failing = False
        self._last_save_error: BaseException | None = None  # why the queue or the history was not saved
        self._state_save_retry = QTimer(self)
        self._state_save_retry.setSingleShot(True)
        self._state_save_retry.setInterval(_STATE_SAVE_RETRY_MS)
        self._state_save_retry.timeout.connect(self._retry_saves)

        # queue_state.json was there at start but could not be read (held by another program).
        self._queue_file_unread = False
        # The copy kept when queue_state.json was found damaged (the queue then starts empty).
        self.damaged_copy: Path | None = None
        self._load_queue_state()

    @property
    def is_running(self) -> bool:
        """Returns True if the queue is currently actively processing tasks."""
        return self._is_queue_running and self._current_task is not None

    @property
    def has_live_process(self) -> bool:
        """Returns True while a task is in progress, even when the queue is paused.

        "In progress" covers every phase of a task: building its command (preparing),
        the FFmpeg child process running *and* the validation of its output that
        follows.  ``is_running`` describes the
        *queue state machine* (paused / active); pausing does not stop the current
        task, so only this predicate may be used to decide whether a task still has to
        be stopped (window close) or can be cancelled by the user ('Cancel Current').
        """
        return bool(self._process_runner.is_running) or self._is_preparing()

    def is_task_active(self, task_id: str | None) -> bool:
        """Returns True when the given task is still queued (PENDING) or executing (RUNNING).

        Views must derive their "busy" state from the manager instead of from a local
        identifier cache: a task that already failed synchronously is no longer active
        even though its id is still remembered for status reporting.
        """
        if not task_id:
            return False
        task = self.get_task(task_id)
        if task is None:
            return False
        return task.status in (TaskStatus.PENDING, TaskStatus.RUNNING)

    def get_tasks(self) -> list[TaskItem]:
        """Returns a snapshot list of current tasks in the queue."""
        return list(self._tasks)

    def get_task(self, task_id: str) -> TaskItem | None:
        """Finds a task by its task_id."""
        for t in self._tasks:
            if t.task_id == task_id:
                return t
        return None


    def _get_ffmpeg_bin(self) -> str:
        """The ffmpeg executable from settings; only an empty setting means the system PATH.

        A path the user chose is used as given: when it is wrong the task says so (see
        _check_tool_path) instead of quietly running another copy of FFmpeg.
        """
        custom = self.settings.custom_ffmpeg_path
        return str(custom) if custom else "ffmpeg"

    def ffmpeg_executable(self) -> str:
        """The FFmpeg the tasks run with (Settings, else the system PATH)."""
        return self._get_ffmpeg_bin()

    def add_task(self, task: TaskItem, run_now: bool = False) -> str:
        """Adds an immutable task snapshot to the queue.

        If run_now is True, immediately initiates queue execution.
        """
        isolated_task = self._snapshot_task(task)
        self._tasks.append(isolated_task)
        self._persist_state()

        self.task_added.emit(isolated_task)
        self.queue_state_changed.emit()

        if run_now:
            self.start_queue()

        return isolated_task.task_id


    def run_tasks_now(self, task_ids: list[str]) -> None:
        """Runs the given (already added) tasks without starting anything else.

        Other PENDING tasks that the user only queued stay PENDING.  If the whole
        queue is already running (Queue tab "Start"), the tasks simply run in turn.
        A task running at the moment is not interrupted; these tasks start after it.
        """
        if self._is_queue_running and self._run_only_ids is None:
            self._process_next_task()
            return
        if self._run_only_ids is None:
            self._run_only_ids = set()
        self._run_only_ids.update(task_ids)
        self._is_queue_running = True
        self.queue_state_changed.emit()
        self._process_next_task()

    def start_queue(self) -> None:
        """Starts FIFO execution of all pending tasks."""
        self._run_only_ids = None
        self._is_queue_running = True
        self.queue_state_changed.emit()
        self._process_next_task()

    def pause_queue(self) -> None:
        """Pauses queue processing after the currently active task completes."""
        self._is_queue_running = False
        self._run_only_ids = None
        self.queue_state_changed.emit()


    def cancel_current_task(self) -> None:
        """Cancels the currently running task, removing temporary files."""
        if self._is_preparing():
            self._cancel_preparing_task()
        elif self._current_task is not None and self._process_runner.is_running:
            self._process_runner.cancel()

    def cancel_task(self, task_id: str) -> bool:
        """Cancels a specific task by ID. If running, cancels runner. If pending, marks CANCELLED."""
        if self._is_preparing(task_id):
            self._cancel_preparing_task()
            return True
        if self._current_task is not None and self._current_task.task_id == task_id:
            if self._process_runner.is_running:
                self._process_runner.cancel()
                return True
        for t in self._tasks:
            if t.task_id == task_id and t.status == TaskStatus.PENDING:
                t.status = TaskStatus.CANCELLED
                t.completed_at = datetime.now()
                self._persist_state()
                self.task_finished.emit(t)
                self.queue_state_changed.emit()
                return True
        return False

    def retry_task(self, task_id: str) -> bool:
        """Resets a failed, cancelled, or interrupted task back to PENDING status."""
        task = self.get_task(task_id)
        if not task:
            return False

        if task.status in (TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.INTERRUPTED):
            task.status = TaskStatus.PENDING
            task.progress = 0.0
            task.error_message = None
            self._persist_state()
            self.queue_state_changed.emit()
            if self._is_queue_running and self._current_task is None:
                self._process_next_task()
            return True
        return False

    def remove_task(self, task_id: str) -> bool:
        """Removes a task from the queue if it is not currently executing."""
        for i, t in enumerate(self._tasks):
            if t.task_id == task_id:
                if t == self._current_task and (self._process_runner.is_running or self._is_preparing()):
                    logger.warning("Cannot remove actively executing task %s without cancelling first", task_id)
                    return False
                del self._tasks[i]
                self._persist_state()
                self.task_removed.emit(task_id)
                self.queue_state_changed.emit()
                return True
        return False

    def move_task_up(self, task_id: str) -> bool:
        """Moves a task one position earlier in the FIFO queue."""
        for i, t in enumerate(self._tasks):
            if t.task_id == task_id:
                if i == 0:
                    return False
                prev_task = self._tasks[i - 1]
                if t == self._current_task or prev_task == self._current_task:
                    return False
                self._tasks[i - 1], self._tasks[i] = self._tasks[i], self._tasks[i - 1]
                self._persist_state()
                self.queue_state_changed.emit()
                return True
        return False

    def move_task_down(self, task_id: str) -> bool:
        """Moves a task one position later in the FIFO queue."""
        for i, t in enumerate(self._tasks):
            if t.task_id == task_id:
                if i >= len(self._tasks) - 1:
                    return False
                next_task = self._tasks[i + 1]
                if t == self._current_task or next_task == self._current_task:
                    return False
                self._tasks[i], self._tasks[i + 1] = self._tasks[i + 1], self._tasks[i]
                self._persist_state()
                self.queue_state_changed.emit()
                return True
        return False

    def clear_finished_tasks(self) -> None:
        """Purges all COMPLETED and CANCELLED tasks from the queue."""
        self._tasks = [
            t for t in self._tasks
            if t.status in (TaskStatus.PENDING, TaskStatus.RUNNING, TaskStatus.INTERRUPTED, TaskStatus.FAILED)
        ]
        self._persist_state()
        self.queue_state_changed.emit()


    def shutdown(self) -> None:
        """Stops the queue and synchronously terminates any live child process.

        Used by ``MainWindow.closeEvent`` so that closing the window can never leave an
        orphaned ``ffmpeg.exe`` behind, even when the queue was paused.
        """
        self._is_queue_running = False
        if self._is_preparing():
            self._cancel_preparing_task()
        elif self._process_runner.is_running:
            # Cancels in either phase (FFmpeg or validation); the task is recorded as
            # CANCELLED in the queue state and in the history before the app exits.
            self._process_runner.cancel()
        self._wait_for_process_exit()

    def _wait_for_process_exit(self, timeout_ms: int = 10000) -> bool:
        """Blocks (bounded) until the child process terminated and validation workers ended.

        Validation runs on a worker thread that may still hold the temp output open; it
        is awaited so the temp file of a cancelled task can be removed before exit.
        """
        done = True
        if self._process_runner.is_running:
            wait_fn = getattr(self._process_runner, "wait_for_finished", None)
            if callable(wait_fn):
                done = bool(wait_fn(timeout_ms))
            else:
                done = not self._process_runner.is_running
        drain_fn = getattr(self._process_runner, "wait_for_validation_jobs", None)
        if callable(drain_fn) and not drain_fn(timeout_ms):
            logger.warning("Validation of a cancelled task did not finish within %d ms", timeout_ms)
            done = False
        return done

    def _process_next_task(self) -> None:
        """Picks the next PENDING task in FIFO order and starts execution."""
        if not self._is_queue_running:
            return

        if self._process_runner.is_running or self._is_preparing():
            # The current task (preparing, FFmpeg *or* the validation of its output) is
            # not over yet; the next task is started from its terminal signal.
            return

        # Find next pending task (only among the selected ones after "Merge/Cut now")
        next_task = None
        for t in self._tasks:
            if t.status == TaskStatus.PENDING and (
                self._run_only_ids is None or t.task_id in self._run_only_ids
            ):
                next_task = t
                break

        if next_task is None:
            self._is_queue_running = False
            self._run_only_ids = None
            self._current_task = None
            self.queue_state_changed.emit()
            self.queue_completed.emit()
            return

        self._current_task = next_task
        self._current_task.status = TaskStatus.RUNNING
        self._current_task.progress = 0.0
        self._task_start_time = datetime.now()
        self._persist_state()

        self.task_started.emit(self._current_task)
        self.queue_state_changed.emit()

        # Phase "preparing": building the command probes every input with ffprobe
        # (51 processes for a 50-file merge), so it runs on a worker thread.  FFmpeg is
        # started from _on_command_built once the command is ready.
        # Set when the task is cancelled (or the window closes) while this job runs: the worker
        # then stops early and removes the list it wrote, even after the window is gone.
        self._preparing_cancelled = threading.Event()
        job = AsyncJob(
            self._build_command, next_task, self._get_ffmpeg_bin(), self.config_dir, self._preparing_cancelled,
            parent=self,
        )
        job.finished.connect(partial(self._on_command_built, job, next_task.task_id))
        job.failed.connect(partial(self._on_command_build_failed, job, next_task.task_id))
        self._preparing_job = job
        job.start()

    @staticmethod
    def _build_command(
        task: TaskItem, ffmpeg_bin: str, temp_dir: Path, cancelled: threading.Event | None = None,
    ) -> tuple[FFmpegCommand, Path]:
        """Builds the FFmpeg command of ``task`` and checks free disk space for it.

        Runs on a worker thread: no Qt objects touched.  When ``cancelled`` is set the work stops
        and nothing is left behind: the result would only be thrown away.
        """
        QueueManager._check_tool_path(ffmpeg_bin)
        QueueManager._check_output_folder(task)
        if shutil.which(ffmpeg_bin):  # without FFmpeg itself, its own message says more
            find_ffprobe_executable()  # without this the result could not be checked: nothing starts
        # A version known to be too old stops the task with one sentence; an unreadable one only warns.
        check_ffmpeg_version(ffmpeg_bin)
        # Also a task from an earlier session, or one whose file changed after it was added:
        # damaged samples would make a broken result (or crash FFmpeg), so nothing starts.
        sources = (
            task.merge_config.input_paths if task.task_type == TaskType.MERGE and task.merge_config
            else (task.cut_config.source_path,) if task.task_type == TaskType.CUT and task.cut_config else ()
        )
        for source in dict.fromkeys(sources):
            QueueManager._stop_if_cancelled(cancelled)
            check_for_damaged_samples(source, ffmpeg_bin)
        QueueManager._stop_if_cancelled(cancelled)
        # A file cut off in the middle: joined, its header made a hole in the result.
        check_for_incomplete_files(sources)
        if task.task_type == TaskType.MERGE:
            if not task.merge_config:
                raise ValueError(f"Task {task.task_id} is missing merge_config")
            cmd = build_merge_command(task.merge_config, temp_dir=temp_dir, ffmpeg_bin=ffmpeg_bin)
            output_path = task.merge_config.output_path
        elif task.task_type == TaskType.CUT:
            if not task.cut_config:
                raise ValueError(f"Task {task.task_id} is missing cut_config")
            cmd = build_cut_command(task.cut_config, ffmpeg_bin=ffmpeg_bin, temp_dir=temp_dir)
            output_path = task.cut_config.output_path
        else:
            raise ValueError(f"Unknown task type: {task.task_type}")

        plan = cmd.conversion_plan
        needed = estimate_output_bytes(
            cmd.args, output_path, cmd.input_paths, cmd.expected_duration,
            target_sample_rate=plan.target_sample_rate if plan else None,
            target_channels=plan.target_channels if plan else None,
        )
        try:
            check_free_space(output_path, needed)
            # The concat list is on disk now: after a cancel nobody else would remove it once
            # the window is closed (its signal never arrives).
            QueueManager._stop_if_cancelled(cancelled)
        except (InsufficientDiskSpaceError, _PreparingCancelled):
            QueueManager._discard_built_command((cmd, output_path))
            raise
        return cmd, output_path

    @staticmethod
    def _stop_if_cancelled(cancelled: threading.Event | None) -> None:
        if cancelled is not None and cancelled.is_set():
            raise _PreparingCancelled()

    @staticmethod
    def _check_tool_path(ffmpeg_bin: str) -> None:
        """Stops a task whose FFmpeg path from Settings points at nothing, naming that path.

        Plain "ffmpeg" is not checked: without it on PATH the runner reports its own message.
        """
        if ffmpeg_bin != "ffmpeg" and not (Path(ffmpeg_bin).is_file() or shutil.which(ffmpeg_bin)):
            from stitchcut.i18n.catalog import get_application_language

            sentence = (
                f"Plik FFmpeg wskazany w Ustawieniach nie istnieje: {ffmpeg_bin}. Popraw ścieżkę albo wyczyść pole, żeby użyć FFmpeg z systemu."
                if get_application_language() == "pl"
                else f"The FFmpeg file set in Settings does not exist: {ffmpeg_bin}. Correct the path or clear the field to use FFmpeg from the system."
            )
            raise ValueError(sentence)

    @staticmethod
    def _check_output_folder(task: TaskItem) -> None:
        """A task restored from an earlier session did not pass through the field in the view."""
        config = task.merge_config or task.cut_config
        reserved = reserved_folder_name(config.output_path.parent) if config else None
        if reserved:
            from stitchcut.i18n.catalog import get_application_language

            raise ValueError(
                f"Windows rezerwuje nazwę '{reserved}', więc nie może to być folder. Wybierz inny folder."
                if get_application_language() == "pl"
                else f"Windows reserves the name '{reserved}', so it cannot be a folder. Choose another folder."
            )
        shortened = folder_name_windows_shortens(config.output_path.parent) if config else None
        if shortened:
            from stitchcut.i18n.catalog import get_application_language

            raise ValueError(
                f"Windows usuwa kropkę lub spację z końca nazwy folderu '{shortened}', więc wynik trafiłby do innego folderu. Usuń ją z końca nazwy."
                if get_application_language() == "pl"
                else f"Windows removes the dot or the space at the end of the folder name '{shortened}', so the result would be saved in another folder. Remove it from the end of the name."
            )
        # A task from an earlier session, or saved on a computer with long paths turned on: the
        # system would refuse the path only after FFmpeg did all the work.
        limit = path_length_limit()
        if config and limit is not None:
            inputs = config.input_paths if task.merge_config else (config.source_path,)
            for path in (*inputs, *paths_written_for(config.output_path)):
                if len(str(path)) > limit:
                    raise OSError(errno.ENAMETOOLONG, f"Path longer than {limit} characters, long paths are off in Windows", str(path))
        # Asked here, on a worker thread: a folder on a server that does not answer takes
        # about 21 s, and the runner later asks the same on the window's thread.
        if config and is_network_path(config.output_path):
            config.output_path.parent.mkdir(parents=True, exist_ok=True)

    def _is_preparing(self, task_id: str | None = None) -> bool:
        if self._preparing_job is None or self._current_task is None:
            return False
        return task_id is None or self._current_task.task_id == task_id

    def _on_command_built(self, job: AsyncJob, task_id: str, result: object) -> None:
        if job is not self._preparing_job:
            # The task was cancelled (or the queue cleared) while its command was built.
            self._discard_built_command(result)
            return
        self._preparing_job = None
        task = self._current_task
        if task is None or task.task_id != task_id or task.status != TaskStatus.RUNNING:
            self._discard_built_command(result)
            return
        cmd, output_path = result  # type: ignore[misc]
        task.ffmpeg_command = list(cmd.args)
        task.output_path = output_path
        try:
            self._process_runner.start(cmd, output_path)
        except Exception as e:  # reported as the task's failure, never swallowed
            logger.error("Failed to start processing task %s: %s", task_id, e)
            self._on_runner_failed(self._start_failure_text(e, task), from_runner=False)

    def _on_command_build_failed(self, job: AsyncJob, task_id: str, error: object) -> None:
        if job is not self._preparing_job:
            return
        self._preparing_job = None
        task = self._current_task
        if task is None or task.task_id != task_id:
            return
        logger.error("Failed to start processing task %s: %s", task_id, error)
        self._on_runner_failed(self._start_failure_text(error, task), from_runner=False)

    @staticmethod
    def _start_failure_text(error: object, task: TaskItem) -> str:
        """Message of a task that could not start: a sentence first, the system's text below it."""
        if isinstance(error, OSError) and not isinstance(error, (FFprobeNotFoundError, InsufficientDiskSpaceError)):
            folder = task.output_path.parent if task.output_path else None
            return f"{describe_os_error(error, folder)}\n{error}"
        return str(error)

    @staticmethod
    def _discard_built_command(result: object) -> None:
        """Removes the concat list of a command that will never run."""
        cmd = result[0] if isinstance(result, tuple) and result else None
        concat = getattr(cmd, "concat_file_path", None)
        if concat is not None:
            try:
                Path(concat).unlink(missing_ok=True)
            except OSError as e:
                logger.warning("Could not remove unused concat file %s: %s", concat, e)

    def _cancel_preparing_task(self) -> None:
        """Cancels the current task while its command is still being built."""
        task = self._current_task
        self._preparing_job = None  # its result will be discarded on arrival
        self._preparing_cancelled.set()
        if task is None:
            return
        task.status = TaskStatus.CANCELLED
        task.completed_at = datetime.now()
        task.stderr_log = ""
        try:
            self._record_history_entry(task, from_runner=False)
        except Exception as e:
            logger.error("Failed to record cancelled task %s to history: %s", task.task_id, e)
        self._persist_state()
        self.task_finished.emit(task)
        self.queue_state_changed.emit()
        self._current_task = None
        self._process_next_task()

    def _active_task_for_runner_signal(self) -> TaskItem | None:
        """Returns the task a terminal runner signal belongs to, or None to ignore it.

        The runner executes exactly one task at a time and discards verdicts of runs that
        are over, so a terminal signal belongs to the task started last.  A task that is
        no longer RUNNING already received its terminal signal; a second one (e.g. a
        duplicate failure notification) must not touch it or the next task.
        """
        task = self._current_task
        if task is None:
            return None
        if task.status != TaskStatus.RUNNING:
            logger.warning("Ignoring runner signal for task %s in state %s", task.task_id, task.status.value)
            return None
        return task

    def _on_temp_files_chosen(self, paths: list) -> None:
        """On disk before FFmpeg starts: if the program is killed now, a later start knows these."""
        if self._current_task is not None:
            self._current_task.temp_files = [*self._current_task.temp_files, *paths]
            self._persist_state()

    def _on_result_name_chosen(self, path: str, size: int) -> None:
        """Saved before the result is renamed: a kill right after must not make a finished task look cut off."""
        task = self._current_task
        if task is None:
            return
        validation = self._process_runner.last_validation
        task.result_being_saved = {
            "path": path,
            "size": size,
            "verification_level": validation.verification_level if validation else None,
        }
        self._persist_state()

    def _on_runner_progress(self, progress: float) -> None:
        """Relays progress updates from FFmpegProcessRunner to queue subscribers."""
        if self._current_task is not None:
            self._current_task.progress = progress
            self.task_progress.emit(self._current_task.task_id, progress)

    def _on_runner_completed(self, output_path: str) -> None:
        """Handles successful task completion and logs to history."""
        task = self._active_task_for_runner_signal()
        if task is None:
            return
        task.status = TaskStatus.COMPLETED
        task.progress = 1.0
        task.output_path = Path(output_path)
        task.completed_at = datetime.now()
        task.stderr_log = self._process_runner.stderr_output
        if self._process_runner.last_validation and self._process_runner.last_validation.verification_level:
            task.verification_level = self._process_runner.last_validation.verification_level
        if task.merge_config and task.merge_config.conversion_plan_text and not task.conversion_plan_text:
            task.conversion_plan_text = task.merge_config.conversion_plan_text

        task.temp_files = []  # renamed to the result, or removed
        task.result_being_saved = None
        history_error: Exception | None = None
        try:
            self._record_history_entry(task)
        except Exception as e:
            logger.error("Task %s completed but its history entry could not be saved: %s", task.task_id, e)
            history_error = e

        self._persist_state()

        if history_error is not None:
            # The file is finished and validated, so the task is complete: a retry would only
            # make a duplicate.  The entry stays in memory and is saved as soon as possible.
            from stitchcut.i18n.catalog import get_application_language

            sentence = (
                "Plik jest gotowy, ale nie udało się zapisać wpisu w historii."
                if get_application_language() == "pl"
                else "The file is ready, but the history entry could not be saved."
            )
            self._state_save_retry.start()
            self.history_save_failed.emit(sentence)
            self.task_error.emit(task.task_id, f"{sentence}\nFailed to record task history: {history_error}")

        self.task_finished.emit(task)
        self.queue_state_changed.emit()

        self._current_task = None
        self._process_next_task()

    def _on_runner_failed(self, error_message: str, from_runner: bool = True) -> None:
        """Handles task failure, logs to history, and continues with remaining queue items.

        `from_runner=False`: the task failed before FFmpeg started (command could not be
        built / started), so the runner's stderr and validation belong to another task.
        """
        task = self._active_task_for_runner_signal()
        if task is None:
            return
        task.status = TaskStatus.FAILED
        task.error_message = error_message
        task.completed_at = datetime.now()
        task.stderr_log = self._process_runner.stderr_output if from_runner else ""
        task.temp_files = []  # removed, or kept under a BLAD_WALIDACJI_ / VALIDATION_FAILED_ name for the user
        task.result_being_saved = None

        try:
            self._record_history_entry(task, from_runner=from_runner)
        except Exception as e:
            logger.error("Failed to record failed task %s to history: %s", task.task_id, e)

        self._persist_state()

        self.task_error.emit(task.task_id, error_message)
        self.task_finished.emit(task)
        self.queue_state_changed.emit()

        self._current_task = None
        self._process_next_task()

    def _on_runner_cancelled(self) -> None:
        """Handles task cancellation by user."""
        task = self._active_task_for_runner_signal()
        if task is None:
            return
        task.status = TaskStatus.CANCELLED
        task.completed_at = datetime.now()
        task.stderr_log = self._process_runner.stderr_output

        try:
            self._record_history_entry(task)
        except Exception as e:
            logger.error("Failed to record cancelled task %s to history: %s", task.task_id, e)

        self._persist_state()

        self.task_finished.emit(task)
        self.queue_state_changed.emit()

        self._current_task = None
        self._process_next_task()

    def _record_history_entry(self, task: TaskItem, from_runner: bool = True) -> None:
        """Creates a comprehensive audit record in HistoryService.

        `from_runner=False`: the task never reached the runner (cancelled or failed while
        its command was built), so the runner's last validation belongs to another task.
        """
        exec_time = 0.0
        if self._task_start_time:
            exec_time = round((datetime.now() - self._task_start_time).total_seconds(), 3)

        input_paths: list[Path] = []
        out_format = "unknown"
        time_range: TimeRange | None = None
        label: str | None = None

        if task.task_type == TaskType.MERGE and task.merge_config:
            input_paths = list(task.merge_config.input_paths)
            out_format = task.merge_config.output_path.suffix.lstrip(".").lower()
        elif task.task_type == TaskType.CUT and task.cut_config:
            input_paths = [task.cut_config.source_path]
            out_format = task.cut_config.output_path.suffix.lstrip(".").lower()
            time_range = task.cut_config.time_range
            label = task.cut_config.time_range.label

        last_validation = self._process_runner.last_validation if from_runner else None
        validation_details = None
        if last_validation is not None:
            v = last_validation
            validation_details = {
                "is_valid": v.is_valid,
                "duration": v.duration,
                "size_bytes": v.size_bytes,
                "sample_count": v.sample_count,
                "error_message": v.error_message,
            }

        conversion_plan_text = task.conversion_plan_text or (
            task.merge_config.conversion_plan_text if task.merge_config else None
        )
        verification_level = task.verification_level or (
            last_validation.verification_level if last_validation else None
        )

        entry = HistoryEntry(
            id=task.task_id,
            timestamp=datetime.now().isoformat(),
            task_type=task.task_type,
            input_paths=input_paths,
            output_path=task.output_path or (task.merge_config.output_path if task.merge_config else (task.cut_config.output_path if task.cut_config else None)),
            output_format=out_format,
            status=task.status,
            execution_time_sec=exec_time,
            command=list(task.ffmpeg_command),
            time_range=time_range,
            label=label,
            validation_details=validation_details,
            stderr_log=task.stderr_log,
            error_message=task.error_message,
            conversion_plan_text=conversion_plan_text,
            verification_level=verification_level,
        )

        try:
            self.history_service.add_entry(entry)
        except Exception as e:
            logger.error("Failed to record history entry for task %s: %s", task.task_id, e)
            raise
        finally:
            if self.history_service.has_unsaved_entries:
                self._state_save_retry.start()

    def _snapshot_task(self, task: TaskItem) -> TaskItem:
        """Creates an immutable, fully isolated deep copy of the task and its configurations."""
        isolated_merge = None
        if task.merge_config:
            isolated_merge = MergeTaskConfig(
                input_paths=tuple(quick_resolve(p) for p in task.merge_config.input_paths),
                output_path=resolve_output_path(task.merge_config.output_path),
                reencode_flac=task.merge_config.reencode_flac,
                target_format=getattr(task.merge_config, "target_format", "auto"),
                use_filter_complex=getattr(task.merge_config, "use_filter_complex", False),
                conversion_plan_text=getattr(task.merge_config, "conversion_plan_text", None),
            )

        isolated_cut = None
        if task.cut_config:
            tr = task.cut_config.time_range
            isolated_tr = TimeRange(
                start_seconds=tr.start_seconds,
                end_seconds=tr.end_seconds,
                is_to_end=tr.is_to_end,
                label=tr.label,
            )
            out_cfg = task.cut_config.output_config
            isolated_cut = CutTaskConfig(
                source_path=quick_resolve(task.cut_config.source_path),
                time_range=isolated_tr,
                output_path=resolve_output_path(task.cut_config.output_path),
                cut_mode=task.cut_config.cut_mode,
                output_config=AudioOutputConfig(
                    format=out_cfg.format,
                    mp3_config=MP3Config(
                        bitrate_kbps=out_cfg.mp3_config.bitrate_kbps,
                        vbr=out_cfg.mp3_config.vbr,
                        channels=out_cfg.mp3_config.channels,
                        sample_rate=out_cfg.mp3_config.sample_rate,
                    ),
                    aac_config=AACConfig(
                        bitrate_kbps=out_cfg.aac_config.bitrate_kbps
                    ),
                ),
            )

        out_p = task.output_path
        if out_p is None:
            if isolated_merge:
                out_p = isolated_merge.output_path
            elif isolated_cut:
                out_p = isolated_cut.output_path

        return TaskItem(
            task_id=task.task_id or uuid.uuid4().hex[:8],
            task_type=task.task_type,
            source_description=task.source_description,
            target_description=task.target_description,
            status=TaskStatus.PENDING,
            merge_config=isolated_merge,
            cut_config=isolated_cut,
            progress=0.0,
            error_message=None,
            output_path=out_p,
            created_at=datetime.now(),
            completed_at=None,
            ffmpeg_command=list(task.ffmpeg_command),
            stderr_log="",
            conversion_plan_text=task.conversion_plan_text or (isolated_merge.conversion_plan_text if isolated_merge else None),
            verification_level=task.verification_level,
        )

    def _persist_state(self) -> None:
        """Saves the queue, and when that fails keeps working from memory and tries again later.

        Antivirus, OneDrive or a backup tool can hold queue_state.json for a moment.  The
        operation the user asked for must not fail because of that.
        """
        try:
            self._save_queue_state()
        except OSError as e:
            self._last_save_error = e
            self._state_save_retry.start()
            if not self._state_save_failing:
                self._state_save_failing = True
                self.state_save_failed.emit(str(e))
        else:
            self._state_save_failing = False

    @property
    def save_problem_is_a_full_disk(self) -> bool:
        """True when the last save of the queue or the history failed for lack of room on the disk.

        Otherwise the file is taken to be held by another program (antivirus, OneDrive), the usual cause.
        """
        e = self._last_save_error
        return isinstance(e, OSError) and (e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112))

    def save_everything_now(self) -> bool:
        """One more attempt at whatever is not on disk yet; True when nothing is left unsaved."""
        self._retry_saves()
        # A file still unread with nothing added since start: the file itself holds everything.
        queue_unsaved = self._state_save_failing and not (self._queue_file_unread and not self._tasks)
        return not queue_unsaved and not self.history_service.has_unsaved_entries

    def _retry_saves(self) -> None:
        """Another attempt at what could not be written: the queue state and history entries."""
        if self._state_save_failing:
            self._persist_state()
        if self.history_service.has_unsaved_entries:
            try:
                self.history_service.save_pending()
            except OSError as e:
                self._last_save_error = e
                logger.warning("History entries still cannot be saved: %s", e)
            if self.history_service.has_unsaved_entries:
                self._state_save_retry.start()

    def _save_queue_state(self) -> None:
        """Atomically saves the persistent queue state to queue_state.json."""
        if self._queue_file_unread:
            # Writing now would replace the saved tasks with only those added since start.
            self._read_unread_queue_file()
        self.config_dir.mkdir(parents=True, exist_ok=True)
        temp_file = self.config_dir / f".tmp_{uuid.uuid4().hex[:8]}_queue_state.json"

        data = [self._task_to_dict(t) for t in self._tasks]

        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())

            os.replace(temp_file, self.queue_file)
            logger.debug("Successfully saved %d queue tasks to %s", len(self._tasks), self.queue_file)
        except OSError as e:
            logger.error("Failed to save queue state to %s: %s", self.queue_file, e)
            if temp_file.exists():
                try:
                    temp_file.unlink()
                except OSError as cleanup_err:
                    logger.warning("Could not delete temp queue file %s: %s", temp_file, cleanup_err)
            raise

    @property
    def queue_file_unread(self) -> bool:
        """True while queue_state.json exists but could not be read yet (held by another program)."""
        return self._queue_file_unread

    def _load_queue_state(self) -> None:
        """Loads queue state, gracefully marking interrupted tasks and preserving corruptions."""
        self._tasks = []
        try:
            saved = self._read_saved_tasks()
        except OSError as e:
            # Not "empty": the content is just unreadable right now (antivirus, OneDrive).  The
            # file is never written before it has been read, so its tasks cannot be lost; it is
            # read again on every save and by the retry timer.
            logger.error("I/O error loading queue state at %s: %s", self.queue_file, e)
            self._queue_file_unread = True
            self._state_save_failing = True
            self._last_save_error = e
            self._state_save_retry.start()
            return
        if self._take_saved_tasks(saved):
            self._persist_state()
        logger.info("Loaded %d tasks from queue state at %s", len(self._tasks), self.queue_file)

    def _read_saved_tasks(self) -> list[TaskItem]:
        """The tasks in queue_state.json: none when it is missing or damaged (a copy is kept).

        Raises OSError when the file is there but cannot be read now.
        """
        if not self.queue_file.exists():
            return []
        try:
            with open(self.queue_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, list):
                raise ValueError(f"Queue file must be a JSON array, got {type(data)}")

            tasks: list[TaskItem] = []
            for item in data:
                if not isinstance(item, dict):
                    raise ValueError(f"Queue task item must be a JSON object, got {type(item)}")
                tasks.append(self._dict_to_task(item))
            return tasks
        except (json.JSONDecodeError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError) as e:
            logger.warning(
                "Queue state file at %s is corrupted (%s). Preserving copy as .corrupted and resetting queue.",
                self.queue_file,
                e,
            )
            self._preserve_corrupted_queue_file()
            return []

    def _take_saved_tasks(self, saved: list[TaskItem]) -> bool:
        """Puts the saved tasks before those added since start, cleaning up after a cut-off run.

        Returns True when the saved state changed (a task cut off, files removed).
        """
        interrupted: list[TaskItem] = []
        finished: list[TaskItem] = []
        left_behind: list[TaskItem] = []
        for task in saved:
            # Cut off right after its checked result got its final name: the task is done.
            if task.status == TaskStatus.RUNNING and self._saved_result_is_there(task):
                logger.warning("Task %s was cut off after its result %s was saved. Marking as COMPLETED.",
                               task.task_id, task.output_path)
                finished.append(task)
            # A task still marked as running was cut off when the program last ended.
            elif task.status == TaskStatus.RUNNING:
                logger.warning(
                    "Task %s was interrupted during previous session shutdown. Marking as INTERRUPTED.",
                    task.task_id,
                )
                task.status = TaskStatus.INTERRUPTED
                task.error_message = None  # the views name the state in the user's language
                interrupted.append(task)
            if task.temp_files:
                left_behind.append(task)

        self._tasks = [*saved, *self._tasks]
        for task in left_behind:
            self._remove_left_behind_files(task)
        for task in interrupted:
            self._record_interrupted_task(task)
        for task in finished:
            self._record_task_finished_before_a_kill(task)
        return bool(interrupted or finished or left_behind)

    @staticmethod
    def _saved_result_is_there(task: TaskItem) -> bool:
        """True (and the task made COMPLETED) when the result it was saving is on disk, whole.

        The name was free when it was chosen and the size is that of the checked file, so a file
        with this name and size is that result.  Anything else leaves the task cut off.
        """
        saved = task.result_being_saved
        task.result_being_saved = None
        if not isinstance(saved, dict) or not isinstance(saved.get("path"), str):
            return False
        size = saved.get("size")
        if isinstance(size, bool) or not isinstance(size, int):
            return False
        path = Path(saved["path"])
        try:
            # A server that does not answer must not hold the start of the program.
            if not quick_exists(path, if_unknown=False) or not path.is_file() or path.stat().st_size != size:
                return False
            finished_at = datetime.fromtimestamp(path.stat().st_mtime)
        except (OSError, ValueError):
            return False
        task.status = TaskStatus.COMPLETED
        task.progress = 1.0
        task.error_message = None
        task.output_path = path
        task.completed_at = finished_at
        task.verification_level = text_or_none(saved.get("verification_level")) or task.verification_level
        return True

    def _record_task_finished_before_a_kill(self, task: TaskItem) -> None:
        """Its history entry, unless it was written just before the kill."""
        if any(
            e.id == task.task_id and e.status == TaskStatus.COMPLETED and e.output_path == task.output_path
            for e in self.history_service.get_entries()
        ):
            return
        try:
            self._record_history_entry(task, from_runner=False)
        except Exception as e:
            logger.error("Failed to record finished task %s to history: %s", task.task_id, e)

    def _read_unread_queue_file(self) -> None:
        """Reads the file that was held at start; raises OSError while it still is."""
        saved = self._read_saved_tasks()
        self._queue_file_unread = False
        self._take_saved_tasks(saved)
        logger.info("Read %d saved tasks from %s after it was freed", len(saved), self.queue_file)
        self.queue_state_changed.emit()

    def _remove_left_behind_files(self, task: TaskItem) -> None:
        """Removes what this task recorded before FFmpeg started, once it is certain it is its own.

        Only one copy of the program runs per data folder, so nothing is using these files.  The
        record alone is not enough, as the file can be edited or damaged: the name and the folder
        have to be what the program itself creates.  Anything else stays untouched.
        """
        recorded, task.temp_files = task.temp_files, []
        config = task.merge_config or task.cut_config
        output_folder = config.output_path.parent if config else None
        for text in recorded:
            path = Path(text)
            own_output = output_folder is not None and path.parent == output_folder and _OWN_TEMP_OUTPUT.fullmatch(path.name)
            own_list = path.parent == self.config_dir and _OWN_TEMP_LIST.fullmatch(path.name)
            if not (own_output or own_list):
                logger.warning("Not removing %s: not a temporary file of this program", path)
                continue
            if is_network_path(path):
                # A server that does not answer would hold the start of the program for 21 s.
                threading.Thread(target=self._remove_file, args=(path,), daemon=True).start()
            else:
                self._remove_file(path)

    @staticmethod
    def _remove_file(path: Path) -> None:
        try:
            if path.is_file() and not path.is_symlink():
                path.unlink()
                logger.info("Removed the temporary file of an interrupted task: %s", path)
        except OSError as e:
            logger.warning("Could not remove the temporary file %s: %s", path, e)

    def _record_interrupted_task(self, task: TaskItem) -> None:
        """A task cut off by a kill or a crash also belongs in the history."""
        try:
            self._record_history_entry(task, from_runner=False)
        except Exception as e:
            logger.error("Failed to record interrupted task %s to history: %s", task.task_id, e)

    def _preserve_corrupted_queue_file(self) -> None:
        """Keeps one copy of the damaged queue_state.json (.corrupted, .corrupted.2 ...) and remembers it."""
        self.damaged_copy = keep_copy_of_damaged_file(self.queue_file)

    def _task_to_dict(self, task: TaskItem) -> dict[str, Any]:
        """Serializes a TaskItem to dictionary."""
        merge_dict = None
        if task.merge_config:
            merge_dict = {
                "input_paths": [str(p) for p in task.merge_config.input_paths],
                "output_path": str(task.merge_config.output_path),
                "reencode_flac": task.merge_config.reencode_flac,
                "target_format": getattr(task.merge_config, "target_format", "auto"),
                "use_filter_complex": getattr(task.merge_config, "use_filter_complex", False),
                "conversion_plan_text": getattr(task.merge_config, "conversion_plan_text", None),
            }

        cut_dict = None
        if task.cut_config:
            tr = task.cut_config.time_range
            out_cfg = task.cut_config.output_config
            cut_dict = {
                "source_path": str(task.cut_config.source_path),
                "time_range": {
                    "start_seconds": tr.start_seconds,
                    "end_seconds": tr.end_seconds,
                    "is_to_end": tr.is_to_end,
                    "label": tr.label,
                },
                "output_path": str(task.cut_config.output_path),
                "cut_mode": task.cut_config.cut_mode.value,
                "output_config": {
                    "format": out_cfg.format.value,
                    "mp3_config": {
                        "bitrate_kbps": out_cfg.mp3_config.bitrate_kbps,
                        "vbr": out_cfg.mp3_config.vbr,
                        "channels": out_cfg.mp3_config.channels,
                        "sample_rate": out_cfg.mp3_config.sample_rate,
                    },
                    "aac_config": {
                        "bitrate_kbps": out_cfg.aac_config.bitrate_kbps,
                    },
                },
            }

        return {
            "task_id": task.task_id,
            "task_type": task.task_type.value,
            "source_description": task.source_description,
            "target_description": task.target_description,
            "status": task.status.value,
            "merge_config": merge_dict,
            "cut_config": cut_dict,
            "progress": task.progress,
            "error_message": task.error_message,
            "output_path": str(task.output_path) if task.output_path else None,
            "created_at": task.created_at.isoformat(),
            "completed_at": task.completed_at.isoformat() if task.completed_at else None,
            "ffmpeg_command": task.ffmpeg_command,
            "stderr_log": task.stderr_log,
            "conversion_plan_text": task.conversion_plan_text,
            "verification_level": task.verification_level,
            "temp_files": list(task.temp_files),
            "result_being_saved": task.result_being_saved,
        }

    def _dict_to_task(self, data: dict[str, Any]) -> TaskItem:
        """Deserializes a dictionary into TaskItem, raising on malformed or missing data."""
        task_id = str(data["task_id"])
        task_type = TaskType(data["task_type"])
        source_desc = str(data.get("source_description", ""))
        target_desc = str(data.get("target_description", ""))
        status = TaskStatus(data.get("status", TaskStatus.PENDING.value))

        merge_config = None
        merge_data = data.get("merge_config")
        if isinstance(merge_data, dict):
            in_paths = tuple(Path(p) for p in merge_data.get("input_paths", []) if isinstance(p, str))
            out_p = Path(merge_data["output_path"])
            reencode = bool(merge_data.get("reencode_flac", True))
            merge_config = MergeTaskConfig(
                input_paths=in_paths,
                output_path=out_p,
                reencode_flac=reencode,
                target_format=merge_data.get("target_format", "auto"),
                use_filter_complex=bool(merge_data.get("use_filter_complex", False)),
                conversion_plan_text=text_or_none(merge_data.get("conversion_plan_text")),
            )

        cut_config = None
        cut_data = data.get("cut_config")
        if isinstance(cut_data, dict):
            src_p = Path(cut_data["source_path"])
            tr_data = cut_data["time_range"]
            time_range = TimeRange(
                # The task cuts by these times: one that is not a number is damage.
                start_seconds=finite_seconds(tr_data.get("start_seconds", 0.0)),
                end_seconds=finite_seconds(tr_data["end_seconds"]) if tr_data.get("end_seconds") is not None else None,
                is_to_end=bool(tr_data.get("is_to_end", False)),
                label=text_or_none(tr_data.get("label")),
            )
            out_p = Path(cut_data["output_path"])
            cut_mode = CutMode.from_saved(cut_data.get("cut_mode", CutMode.ORIGINAL.value))

            out_cfg_data = cut_data.get("output_config", {})
            fmt = AudioOutputFormat(out_cfg_data.get("format", AudioOutputFormat.ORIGINAL.value))
            mp3_data = out_cfg_data.get("mp3_config", {})
            aac_data = out_cfg_data.get("aac_config", {})

            mp3_cfg = MP3Config(
                bitrate_kbps=int(mp3_data.get("bitrate_kbps", 192)),
                vbr=bool(mp3_data.get("vbr", False)),
                channels=mp3_data.get("channels", "original"),
                sample_rate=int(mp3_data["sample_rate"]) if mp3_data.get("sample_rate") else None,
            )
            aac_cfg = AACConfig(
                bitrate_kbps=int(aac_data.get("bitrate_kbps", 192))
            )

            cut_config = CutTaskConfig(
                source_path=src_p,
                time_range=time_range,
                output_path=out_p,
                cut_mode=cut_mode,
                output_config=AudioOutputConfig(
                    format=fmt,
                    mp3_config=mp3_cfg,
                    aac_config=aac_cfg,
                ),
            )

        created_at = datetime.fromisoformat(data["created_at"]) if "created_at" in data else datetime.now()
        completed_at = datetime.fromisoformat(data["completed_at"]) if data.get("completed_at") else None
        out_path = Path(data["output_path"]) if data.get("output_path") else None

        return TaskItem(
            task_id=task_id,
            task_type=task_type,
            source_description=source_desc,
            target_description=target_desc,
            status=status,
            merge_config=merge_config,
            cut_config=cut_config,
            progress=min(1.0, max(0.0, number_or(data.get("progress"), 0.0))),
            error_message=text_or_none(data.get("error_message")),
            output_path=out_path,
            created_at=created_at,
            completed_at=completed_at,
            ffmpeg_command=[str(c) for c in data.get("ffmpeg_command", [])],
            stderr_log=str(data.get("stderr_log", "")),
            conversion_plan_text=text_or_none(data.get("conversion_plan_text")) or (merge_config.conversion_plan_text if merge_config else None),
            verification_level=text_or_none(data.get("verification_level")),
            temp_files=[str(p) for p in data.get("temp_files", []) if isinstance(p, str)],
            result_being_saved=data.get("result_being_saved") if isinstance(data.get("result_being_saved"), dict) else None,
        )
