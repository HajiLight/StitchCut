"""Asynchronous QProcess runner for FFmpeg execution.

Features:
- Never uses shell=True.
- Emits progress updates parsed from FFmpeg's -progress pipe:1.
- Guarantees transactional writes: writes to a hidden temporary file (.tmp_*)
  and performs an atomic os.replace only after validation passes.
- Thorough cleanup of temporary files on error, failure to start, or user cancellation.
- Connects QProcess.errorOccurred for instant failure notification.
- Uses resolve_filename_collision to prevent silent overwriting.
- Zero silent exception swallowing (no except Exception: pass).
"""

from __future__ import annotations

from datetime import datetime
import errno
from enum import Enum
from functools import partial
import logging
import os
from pathlib import Path
import re
import subprocess
import time
import uuid

from PySide6.QtCore import QCoreApplication, QObject, QProcess, Signal

from stitchcut.core.error_text import describe_os_error
from stitchcut.core.filename_utils import (
    resolve_filename_collision,
    temporary_output_name,
    validation_failed_name,
    write_check_name,
)
from stitchcut.core.models import TaskType
from stitchcut.core.paths import is_link
from stitchcut.core.process_utils import AsyncJob, CancelToken, run_with_cancel_token, tie_child_to_this_program
from stitchcut.core.time_utils import parse_time_to_seconds
from stitchcut.services.audio_validator import (
    ValidationResult,
    validate_cut_length,
    validate_cut_result,
    validate_merge_result,
    validate_output_file,
)
from stitchcut.services.ffmpeg_builder import FFmpegCommand, encoder_format_name

logger = logging.getLogger(__name__)


# The progress bar is held at 99 % until the (potentially slow) post-processing
# validation of the produced file has finished.  Users must never see "100 %/done"
# while the application is still probing the output and every input file.
_PRE_COMPLETION_PROGRESS_CAP = 0.99

# The first line of a task's error message is the sentence shown to the user; the lines
# after it are the technical details (see stitchcut.ui.error_display).
_TEXT_CANNOT_START = {
    "pl": "Nie można uruchomić FFmpeg. Zainstaluj go albo wskaż jego plik w zakładce Ustawienia.",
    "en": "FFmpeg could not be started. Install it or set its path in the Settings tab.",
}
_TEXT_FFMPEG_FAILED = {
    "pl": "FFmpeg nie mógł przetworzyć plików i nic nie zostało zapisane. Przyczyna jest w szczegółach.",
    "en": "FFmpeg could not process the files and nothing was saved. The cause is in the details.",
}
_TEXT_NO_OUTPUT = {
    "pl": "FFmpeg zakończył pracę, ale nie utworzył pliku wynikowego.",
    "en": "FFmpeg finished but did not create an output file.",
}
_TEXT_CHECK_CRASHED = {
    "pl": "Nie udało się sprawdzić gotowego pliku, więc nie wiadomo, czy jest poprawny. Został zachowany jako {0}.",
    "en": "The finished file could not be checked, so it is not known to be correct. It was kept as {0}.",
}
_TEXT_FOLDER_IS_FILE = {
    "pl": "Folder docelowy {0} jest plikiem, a nie folderem. Wybierz inny folder.",
    "en": "The output folder {0} is a file, not a folder. Choose another folder.",
}
_TEXT_NO_FREE_NAME = {
    "pl": "Nie udało się zapisać pliku wynikowego {0}: w folderze {1} pod każdą kolejną nazwą pojawiał się inny plik. Nic nie zostało nadpisane.",
    "en": "The result {0} could not be saved: in the folder {1} another file appeared under each next name. Nothing was overwritten.",
}
# How many next names (name_2, name_3, ...) are tried when files keep appearing under them.
_MAX_NAME_ATTEMPTS = 100
# FFmpeg without the encoder of the chosen format (a build without libmp3lame, say). The
# sentence is in the translation catalog (stitchcut/i18n/catalog.py); {0} is the format.
# Short: the status line shows at most 220 characters, together with the name of the result.
TEXT_NO_ENCODER = (
    "This FFmpeg has no {0} encoder, so nothing was saved. "
    "Install the full FFmpeg ('winget install Gyan.FFmpeg --source winget') or set its path in Settings."
)
# The exact lines of FFmpeg 9 (fftools): "[aost#0:0 @ ...] Unknown encoder 'libmp3lame'"
# and "Error opening output files: Encoder not found".  Only these two are recognised.
_UNKNOWN_ENCODER = re.compile(r"Unknown encoder '([^'\r\n]+)'")
_ENCODER_NOT_FOUND = "Encoder not found"


# FFmpeg 9 when the drive of the result fills up while it writes: "Error submitting a packet to
# the muxer: No space left on device", "... return code -28 (No space left on device)", and it
# ends with code -28 (AVERROR(ENOSPC)).  Seen on a real full drive in Stage 9.
_NO_SPACE_LEFT = "No space left on device"


# How much of FFmpeg's output goes into the message of a failed task (whole lines only).
_DETAILS_CHARS = 1000
# The longest cause taken into the sentence: the sentence stays one line the window shows whole.
_CAUSE_CHARS = 110
# Lines that only pass an error on ("Conversion failed!"): never the cause itself.
_PASSED_ON = re.compile(
    r"Task finished with error code|Terminating thread|Error sending frames to consumers|"
    r"Could not open encoder before EOF|Nothing was written into output file|Conversion failed|"
    r"Error while opening encoder - maybe incorrect parameters"
)
_SAYS_WHAT_FAILED = re.compile(
    r"\b(?:error|invalid|cannot|could not|failed|not found|no such|denied|unable|unsupported)\b", re.IGNORECASE
)
_OBJECT_ADDRESS = re.compile(r" @ (?:0x)?[0-9a-fA-F]{6,}\]")


def log_tail(text: str, limit: int = _DETAILS_CHARS) -> str:
    """The end of a log, about ``limit`` characters, starting at the beginning of a line.

    Cutting at a fixed number of characters left the details starting with "?] for help" or
    the middle of a path.
    """
    if len(text) <= limit:
        return text
    cut = text.find("\n", len(text) - limit)
    if cut == -1 or cut + 1 >= len(text):
        return text[text.rfind("\n", 0, len(text) - 1) + 1:]  # one long last line: whole
    return text[cut + 1:]


def ffmpeg_cause(stderr: str) -> str | None:
    """FFmpeg's own line that says what went wrong ("[wavpack] invalid block size: 4"), if any.

    The first such line after the start of the work: the lines after it only pass it on.
    """
    lines = stderr.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("Press [q]"):
            lines = lines[i + 1:]
            break
    for line in lines:
        text = line.strip()
        if text and _SAYS_WHAT_FAILED.search(text) and not _PASSED_ON.search(text):
            text = _OBJECT_ADDRESS.sub("]", text)
            return text if len(text) <= _CAUSE_CHARS else text[: _CAUSE_CHARS - 1].rstrip() + "…"
    return None


def disk_was_full(stderr: str, exit_code: int) -> bool:
    """True when FFmpeg stopped because the drive of the result had no more room."""
    return _NO_SPACE_LEFT in stderr or exit_code == -errno.ENOSPC


def missing_encoder(stderr: str, command_args: list[str]) -> str | None:
    """The encoder FFmpeg did not have, from its error output; None for any other error.

    With only "Encoder not found" the name comes from the last -c:a after the last input.
    """
    match = _UNKNOWN_ENCODER.search(stderr)
    if match:
        return match.group(1)
    if _ENCODER_NOT_FOUND not in stderr:
        return None
    last_input = max((i for i, arg in enumerate(command_args) if arg == "-i"), default=-1)
    output_args = command_args[last_input + 2:]
    codecs = [value for option, value in zip(output_args, output_args[1:]) if option == "-c:a" and value != "copy"]
    return codecs[-1] if codecs else None


class RunnerState(Enum):
    """Lifecycle of the single task a runner executes.

    IDLE -> FFMPEG_RUNNING -> VALIDATING -> FINISHED   (normal path)
    IDLE -> FFMPEG_RUNNING -> FINISHED                 (FFmpeg failed / cancelled)
    VALIDATING -> FINISHED                             (verdict applied / cancelled)

    Validation is part of the task: the runner is busy (``is_running``) in both
    FFMPEG_RUNNING and VALIDATING, so nobody can start a new task until the verdict of
    the current one has been applied.  The state switches to FINISHED *before* the
    terminal signal is emitted, so a receiver may start the next task from its slot.
    """

    IDLE = "idle"
    FFMPEG_RUNNING = "ffmpeg_running"
    VALIDATING = "validating"
    FINISHED = "finished"



class MonotonicProgressSignal(QObject):
    """Signal wrapper enforcing monotonic progress and suppressing duplicate ticks."""
    _signal = Signal(float)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._last_progress: float = 0.0
        self._last_raw: float | None = None
        self._has_emitted_100: bool = False

    def connect(self, slot: object) -> object:
        return self._signal.connect(slot)

    def disconnect(self, slot: object = None) -> object:
        if slot:
            return self._signal.disconnect(slot)
        return self._signal.disconnect()

    def reset(self) -> None:
        self._last_progress = 0.0
        self._last_raw = None
        self._has_emitted_100 = False

    def emit(self, val: float) -> None:
        # Deduplication on identical raw input tick
        if self._last_raw is not None and abs(val - self._last_raw) < 1e-9:
            return
        self._last_raw = val

        # Monotonicity enforcement: clamp backwards updates
        target = max(self._last_progress, min(1.0, max(0.0, float(val))))

        # 100% (1.0) must be emitted at most once
        if target >= 1.0:
            if self._has_emitted_100:
                return
            self._has_emitted_100 = True

        self._last_progress = target
        self._signal.emit(target)


class ProgressDescriptor:
    """Descriptor providing per-instance MonotonicProgressSignal."""

    def __get__(self, instance: FFmpegProcessRunner | None, owner: type[FFmpegProcessRunner]) -> object:
        if instance is None:
            return self
        if not hasattr(instance, "_progress_signal_instance"):
            instance._progress_signal_instance = MonotonicProgressSignal(instance)
        return instance._progress_signal_instance


class FFmpegProcessRunner(QObject):
    """Asynchronously executes FFmpeg commands via QProcess."""

    progress_changed = ProgressDescriptor()
    task_completed = Signal(str)           # Path to final output file
    task_failed = Signal(str)              # Error description
    task_cancelled = Signal()              # Notification of cancellation
    log_received = Signal(str)             # Raw stderr log snippet
    # Sent before FFmpeg starts: the temporary files this run will make (paths as text).
    temp_files_chosen = Signal(list)
    # Sent just before the checked result gets its final name: (that name, its size in bytes).
    # If the program is killed right after, a later start can tell the task was finished.
    # The size goes as a Python object: a Qt int has 32 bits, and a size over 2 GiB ended the program.
    result_name_chosen = Signal(str, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._process = QProcess(self)
        self._process.readyReadStandardOutput.connect(self._on_stdout_ready)
        self._process.readyReadStandardError.connect(self._on_stderr_ready)
        self._process.finished.connect(self._on_process_finished)
        self._process.errorOccurred.connect(self._on_process_error_occurred)

        self._cancelled = False
        self._final_output_path: Path | None = None
        self._temp_output_path: Path | None = None
        self._concat_file_path: Path | None = None
        self._expected_duration: float | None = None
        self._stream_copied = False
        self._cut_start_seconds: float | None = None
        self._ffmpeg_bin: str | None = None
        self._task_type: TaskType | None = None
        self._input_paths: tuple[Path, ...] = ()
        self._stderr_buffer: list[str] = []
        self._stderr_total_bytes: int = 0
        self._stdout_remainder: str = ""
        self._last_validation: ValidationResult | None = None
        self._full_command_args: list[str] = []

        # Explicit task lifecycle (see RunnerState).  ``_run_token`` increases with every
        # start(); a validation verdict carries the token of the run that produced it and
        # is discarded when it does not belong to the current run.
        self._state = RunnerState.IDLE
        self._run_token = 0

        # Post-processing state: validation runs on a worker thread and its verdict is
        # applied later (never by blocking the GUI thread).
        self._validation_job: AsyncJob | None = None
        self._validation_token: CancelToken | None = None
        # Validation jobs still executing on a worker thread (also those of cancelled
        # runs) and the temp files they may still hold open.
        self._pending_jobs: dict[int, tuple[AsyncJob, Path | None, Path | None]] = {}
        self._post_exit_code = 0
        self._post_temp_size = 0
        self._post_is_pl = False

    @property
    def state(self) -> RunnerState:
        return self._state

    @property
    def is_running(self) -> bool:
        """True while a task is in progress: FFmpeg is running *or* its output is validated."""
        return self._state in (RunnerState.FFMPEG_RUNNING, RunnerState.VALIDATING)

    @property
    def is_process_alive(self) -> bool:
        """True while the FFmpeg child process itself exists."""
        return self._process.state() != QProcess.ProcessState.NotRunning

    @property
    def is_validating(self) -> bool:
        """True while post-processing validation of the finished output is in flight."""
        return self._state == RunnerState.VALIDATING

    @property
    def stderr_output(self) -> str:
        text = "".join(self._stderr_buffer)
        if len(text) > 512 * 1024:
            return text[-512 * 1024:]
        return text

    @property
    def last_validation(self) -> ValidationResult | None:
        return self._last_validation

    def start(
        self,
        command: FFmpegCommand,
        final_output_path: Path,
    ) -> None:
        """Starts the FFmpeg process with the specified command.

        Raises RuntimeError while the previous task is still in progress, including
        while its output is being validated.
        """
        if self.is_running or self.is_process_alive:
            raise RuntimeError("Process runner is already executing a task")

        if final_output_path.parent.exists() and not final_output_path.parent.is_dir():
            raise ValueError(
                f"{self._user_text(_TEXT_FOLDER_IS_FILE).format(final_output_path.parent)}\n"
                f"Destination folder is an existing file, not a directory: {final_output_path.parent}"
            )

        self._run_token += 1
        self._validation_job = None
        self._cancelled = False
        # The folder resolved, not the name: a name that is a link is a taken name, not a way out.
        self._final_output_path = final_output_path.parent.resolve() / final_output_path.name
        self._concat_file_path = command.concat_file_path
        self._expected_duration = command.expected_duration
        self._task_type = command.task_type
        self._input_paths = tuple(command.input_paths)
        self._stream_copied = command.stream_copied
        self._cut_start_seconds = command.cut_start_seconds
        self._ffmpeg_bin = command.args[0] if command.args else None
        self._stderr_buffer.clear()
        self._stderr_total_bytes = 0
        self._stdout_remainder = ""
        self._last_validation = None
        self.progress_changed.reset()

        # Ensure target directory exists and takes files: asked here, the system answers with
        # a reason.  FFmpeg would only fail later with a log about its output file.
        self._final_output_path.parent.mkdir(parents=True, exist_ok=True)
        write_check = self._final_output_path.parent / write_check_name(uuid.uuid4().hex[:8])
        write_check.touch()
        write_check.unlink()

        # Build unique temporary output path in the same directory for atomic replace
        # (shortened if the final name is already close to the 255-character limit)
        self._temp_output_path = self._final_output_path.parent / temporary_output_name(
            self._final_output_path.name, uuid.uuid4().hex[:8]
        )

        # Update command args to write to the temporary output file
        cmd_args = list(command.args)
        if len(cmd_args) < 2:
            raise ValueError(f"Invalid FFmpeg command line: {cmd_args}")

        # Replace the last argument (output path) with our transactional temp file
        cmd_args[-1] = str(self._temp_output_path)
        self._full_command_args = list(cmd_args)

        executable = cmd_args[0]
        args = cmd_args[1:]

        self.temp_files_chosen.emit(
            [str(p) for p in (self._temp_output_path, self._concat_file_path) if p is not None]
        )

        logger.info("Launching FFmpeg: %s with args: %s", executable, args)
        self._state = RunnerState.FFMPEG_RUNNING
        self._process.start(executable, args)
        tie_child_to_this_program(self._process.processId())

    def cancel(self) -> None:
        """Cancels the current task (FFmpeg phase or validation phase) and removes artifacts."""
        if not self.is_running:
            return

        phase = self._state
        logger.info("Cancelling active task (phase: %s)...", phase.value)
        self._cancelled = True
        if self._validation_token is not None:
            # Stops the comparison of a big file now, so its worker lets go of the temp file.
            self._validation_token.cancel()
        # Leave the busy states first: the 'finished' signal delivered by
        # waitForFinished() below, and a late validation verdict, are then recognised
        # as belonging to a run that is already over.
        self._state = RunnerState.FINISHED
        if self.is_process_alive:
            self._process.kill()
            self._process.waitForFinished(1500)
        # During validation the worker may still hold the temp file open (Windows
        # refuses to delete it then); the job's completion handler retries the cleanup.
        self._cleanup_temp_files()
        self.task_cancelled.emit()

    @staticmethod
    def _user_text(text_by_language: dict[str, str]) -> str:
        from stitchcut.i18n.catalog import get_application_language

        return text_by_language["pl" if get_application_language() == "pl" else "en"]

    @staticmethod
    def _catalog_text(source: str) -> str:
        from stitchcut.i18n.catalog import POLISH_TRANSLATIONS, get_application_language

        return POLISH_TRANSLATIONS.get(source, source) if get_application_language() == "pl" else source

    def wait_for_finished(self, msecs: int = 30000) -> bool:
        """Blocks until the process and the check of its result have ended (used when closing)."""
        res = self._process.waitForFinished(msecs)
        if not res and self.is_process_alive:
            return False
        # Dispatch QProcess finished signal so _on_process_finished starts validation
        QCoreApplication.processEvents()
        self.wait_for_validation_jobs(msecs)
        return True

    def wait_for_validation_jobs(self, msecs: int = 30000) -> bool:
        """Blocks (bounded, pumping a local event loop) until no validation job is in flight.

        Includes jobs of cancelled runs: after they finish, their temp files are removed.
        Returns True when every job finished within the timeout.
        """
        deadline = time.monotonic() + msecs / 1000.0
        for token in list(self._pending_jobs):
            entry = self._pending_jobs.get(token)
            if entry is None:
                continue
            remaining = max(0.0, deadline - time.monotonic())
            entry[0].join(timeout=remaining)
            # Deliver the job's queued result signal to its handler.
            QCoreApplication.processEvents()
            job = entry[0]
            if token in self._pending_jobs and job.is_finished:
                # The worker marks the job done just before it emits the result, so the
                # signal may not be here yet.  The verdict is applied now; when the signal
                # arrives later, it finds the run over and is ignored.
                if job.error is not None:
                    self._on_validation_failed(token, job.error)
                else:
                    self._on_validation_finished(token, job.outcome)
        return not self._pending_jobs

    def _on_process_error_occurred(self, error: QProcess.ProcessError) -> None:
        """Reacts to QProcess errors.

        Only ``FailedToStart`` ends a task here: in that case QProcess never emits
        ``finished``.  A ``Crashed`` process *is* followed by ``finished`` (CrashExit),
        which is where the task is failed exactly once.  Timeouts and read/write errors
        do not mean the process ended, so they are only logged.
        """
        if error == QProcess.ProcessError.FailedToStart:
            if self._state != RunnerState.FFMPEG_RUNNING:
                return
            logger.error("FFmpeg failed to start: %s", self._process.errorString())
            self._cleanup_temp_files()
            self._state = RunnerState.FINISHED
            self.task_failed.emit(
                f"{self._user_text(_TEXT_CANNOT_START)}\n"
                f"FFmpeg process error: {error} ({self._process.errorString()})"
            )
            return
        logger.warning("FFmpeg QProcess reported %s (state: %s); waiting for 'finished'", error, self._state.value)

    def _on_stdout_ready(self) -> None:
        """Parses FFmpeg's machine-readable -progress output."""
        raw_data = self._process.readAllStandardOutput().data().decode("utf-8", errors="replace")
        self._parse_stdout_data(raw_data)

    def _parse_stdout_data(self, raw_data: str, final: bool = False) -> None:
        """Parses a chunk of FFmpeg ``-progress pipe:1`` output.

        ``final=True`` (process finished) also parses an incomplete last line.
        """
        combined = self._stdout_remainder + raw_data
        lines = combined.splitlines(keepends=True)

        if not final and lines and not lines[-1].endswith(("\n", "\r")):
            self._stdout_remainder = lines.pop()
        else:
            self._stdout_remainder = ""

        for line in lines:
            line_str = line.strip()
            if not line_str or "=" not in line_str:
                continue

            key, _, val = line_str.partition("=")
            key = key.strip()
            val = val.strip()

            if key == "out_time_us":
                try:
                    us = int(val)
                    cur_sec = us / 1_000_000.0
                    if self._expected_duration and self._expected_duration > 0:
                        ratio = min(_PRE_COMPLETION_PROGRESS_CAP, max(0.0, cur_sec / self._expected_duration))
                        self.progress_changed.emit(ratio)
                except ValueError as e:
                    logger.debug("Failed parsing out_time_us '%s': %s", val, e)

            elif key == "out_time":
                # Fallback format: HH:MM:SS.micro
                try:
                    cur_sec = parse_time_to_seconds(val)
                    if self._expected_duration and self._expected_duration > 0:
                        ratio = min(_PRE_COMPLETION_PROGRESS_CAP, max(0.0, cur_sec / self._expected_duration))
                        self.progress_changed.emit(ratio)
                except ValueError as e:
                    logger.debug("Failed parsing out_time '%s': %s", val, e)

            elif key == "progress" and val == "end":
                self.progress_changed.emit(_PRE_COMPLETION_PROGRESS_CAP)


    def _on_stderr_ready(self) -> None:
        """Captures standard error logs from FFmpeg."""
        err_data = self._process.readAllStandardError().data().decode("utf-8", errors="replace")
        if err_data:
            self._stderr_buffer.append(err_data)
            self._stderr_total_bytes += len(err_data)
            while self._stderr_total_bytes > 512 * 1024 and len(self._stderr_buffer) > 1:
                dropped = self._stderr_buffer.pop(0)
                self._stderr_total_bytes -= len(dropped)
            self.log_received.emit(err_data)

    def _preserve_failed_temp_file(self) -> Path | None:
        """Renames temporary output file to indicate validation error and preserves it for user inspection."""
        if not self._temp_output_path or not self._temp_output_path.exists():
            return None

        name = self._final_output_path.name if self._final_output_path else f"output{self._temp_output_path.suffix}"
        parent = self._final_output_path.parent if self._final_output_path else self._temp_output_path.parent

        from stitchcut.i18n.catalog import get_application_language

        failed_filename = validation_failed_name(name, get_application_language(), uuid.uuid4().hex[:6])
        failed_path = parent / failed_filename

        try:
            os.replace(self._temp_output_path, failed_path)
            logger.warning("Preserved corrupted output file at: %s", failed_path)
            return failed_path
        except OSError as e:
            logger.error(
                "Could not rename corrupted temporary file %s to %s: %s",
                self._temp_output_path,
                failed_path,
                e,
            )
            return self._temp_output_path

    def _on_process_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        """Handles completion, validation, atomic rename, and cleanup."""
        if self._state in (RunnerState.FINISHED, RunnerState.VALIDATING):
            # The run already ended (cancelled, or failed to start) or this is a
            # duplicate notification: it must not be applied a second time.
            logger.debug("Ignoring QProcess 'finished' in state %s", self._state.value)
            if self._cancelled:
                self._cleanup_temp_files()
            return

        # 1. Drain all remaining stdout and stderr from QProcess before running validation
        extra_stdout = self._process.readAllStandardOutput().data().decode("utf-8", errors="replace")
        if extra_stdout or self._stdout_remainder:
            self._parse_stdout_data(extra_stdout, final=True)

        try:
            extra_stderr = self._process.readAllStandardError().data().decode("utf-8", errors="replace")
            if extra_stderr:
                self._stderr_buffer.append(extra_stderr)
                self._stderr_total_bytes += len(extra_stderr)
                self.log_received.emit(extra_stderr)
        except Exception as e:
            logger.debug("Error draining remaining stderr: %s", e)

        full_stderr = self.stderr_output.strip()

        # 2. Inspect temporary output file size at the exact moment of process completion
        temp_size = 0
        if self._temp_output_path and self._temp_output_path.exists():
            try:
                temp_size = self._temp_output_path.stat().st_size
            except OSError:
                temp_size = 0

        finished_time = datetime.now().isoformat()
        cmd_args = getattr(self, "_full_command_args", [])
        cmd_str = subprocess.list2cmdline(cmd_args) if cmd_args else "No command recorded"

        # 3. The full command and the exit code in the log
        logger.info(
            "FFmpeg process finished. Exit code: %d, Exit status: %s. "
            "Finished at: %s. Starting output validation. "
            "Temporary file size: %d bytes (%.2f MiB). "
            "Full FFmpeg command: %s",
            exit_code,
            exit_status,
            finished_time,
            temp_size,
            temp_size / (1024 * 1024),
            cmd_str,
        )

        demux_errors = [
            line for line in full_stderr.splitlines()
            if any(k in line for k in ("Error during demuxing", "Impossible to open", "Invalid data found"))
        ]
        if demux_errors:
            logger.warning("FFmpeg stderr reported potential demuxing errors: %s", " | ".join(demux_errors[:3]))

        if exit_code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
            self._cleanup_temp_files()
            encoder = missing_encoder(full_stderr, cmd_args)
            if encoder:
                sentence = self._catalog_text(TEXT_NO_ENCODER).format(encoder_format_name(encoder))
            elif disk_was_full(full_stderr, exit_code):
                # The same sentence as for a full drive anywhere else in the program.
                folder = self._final_output_path.parent if self._final_output_path else None
                sentence = describe_os_error(OSError(errno.ENOSPC, _NO_SPACE_LEFT), folder)
            else:
                sentence = self._user_text(_TEXT_FFMPEG_FAILED)
                # The cause in the sentence itself: the window shows only this line at first.
                cause = ffmpeg_cause(full_stderr)
                if cause:
                    sentence = f"{sentence} FFmpeg: {cause}"
            err_msg = (
                f"{sentence}\n"
                f"FFmpeg process failed with exit code {exit_code}.\n"
                f"Details: {log_tail(full_stderr) if full_stderr else 'No stderr log available'}"
            )
            logger.error(err_msg)
            self._state = RunnerState.FINISHED
            self.task_failed.emit(err_msg)
            return

        if not self._temp_output_path or not self._temp_output_path.exists():
            self._cleanup_temp_files()
            err_msg = (
                f"{self._user_text(_TEXT_NO_OUTPUT)}\n"
                "FFmpeg finished with code 0 but temporary output file is missing"
            )
            logger.error(err_msg)
            self._state = RunnerState.FINISHED
            self.task_failed.emit(err_msg)
            return

        # Post-processing validation re-probes the produced file *and every input* with
        # ffprobe.  It is dispatched to a worker thread and NOT awaited here: the
        # finished handler must return immediately so the Qt event loop keeps running
        # (a 50-file merge would otherwise freeze the window for 51 sequential probes).
        self._start_validation(exit_code, temp_size)

    def _start_validation(self, exit_code: int, temp_size: int) -> None:
        """Dispatches output validation to a worker thread and returns at once."""
        from stitchcut.i18n.catalog import get_application_language

        app_lang = get_application_language()
        self._post_exit_code = exit_code
        self._post_temp_size = temp_size
        self._post_is_pl = app_lang == "pl"
        self._state = RunnerState.VALIDATING
        token = self._run_token

        # The same checks as validate_merge_result / validate_cut_result, the content included.
        if self._task_type == TaskType.MERGE and self._input_paths:
            call = partial(
                validate_merge_result,
                self._temp_output_path,
                self._input_paths,
                stream_copied=self._stream_copied,
                ffmpeg_bin=self._ffmpeg_bin,
                language=app_lang,
            )
        elif self._input_paths and self._cut_start_seconds is not None:
            # A cut: the tolerance follows the codec of its source (two of its frames at least).
            call = partial(
                validate_cut_result,
                self._temp_output_path,
                self._input_paths[0],
                self._cut_start_seconds,
                expected_duration=self._expected_duration,
                stream_copied=self._stream_copied,
                ffmpeg_bin=self._ffmpeg_bin,
                language=app_lang,
            )
        elif self._input_paths:
            call = partial(
                validate_cut_length, self._temp_output_path, self._input_paths[0],
                expected_duration=self._expected_duration, language=app_lang,
            )
        else:
            call = partial(validate_output_file, self._temp_output_path, expected_duration=self._expected_duration, language=app_lang)
        self._validation_token = CancelToken()

        job = AsyncJob(run_with_cancel_token, self._validation_token, call, parent=self)
        # The verdict is bound to the run that produced it (token), never to "whatever
        # runs now".
        job.finished.connect(partial(self._on_validation_finished, token))
        job.failed.connect(partial(self._on_validation_failed, token))
        self._validation_job = job
        self._pending_jobs[token] = (job, self._temp_output_path, self._concat_file_path)
        job.start()
        # Ensure the worker really started before we return (bounded): callers can rely
        # on validation being in flight once the finished handler has run.
        job.wait_started(5.0)

    def _retire_job(self, token: int) -> bool:
        """Forgets a finished validation job.

        Returns True when the verdict belongs to the current, still-validating run and
        must be applied.  A verdict of a cancelled/superseded run is discarded and the
        temp files that run left behind are removed now that the worker released them.
        """
        entry = self._pending_jobs.pop(token, None)
        if token == self._run_token and self._state == RunnerState.VALIDATING:
            self._validation_job = None
            return True
        if entry is not None:
            _, temp_path, concat_path = entry
            for leftover in (temp_path, concat_path):
                if leftover is not None and leftover.exists():
                    try:
                        leftover.unlink()
                        logger.debug("Removed temp file of a cancelled run: %s", leftover)
                    except OSError as e:
                        logger.warning("Could not delete temp file of a cancelled run %s: %s", leftover, e)
        logger.debug("Discarding validation verdict of run %d (current run %d, state %s)",
                     token, self._run_token, self._state.value)
        return False

    def _on_validation_failed(self, token: int, error: BaseException) -> None:
        """Handles a crash inside the validation worker."""
        if not self._retire_job(token):
            return
        logger.error("Output validation crashed: %s", error)
        # The file may be perfectly good, only the check broke: it stays for the user.
        preserved = self._preserve_failed_temp_file()
        self._cleanup_concat_file()
        self.progress_changed.emit(1.0)
        self._state = RunnerState.FINISHED
        sentence = self._user_text(_TEXT_CHECK_CRASHED).format(preserved.name if preserved else "-")
        self.task_failed.emit(f"{sentence}\nOutput validation error: {error}\nPreserved file: {preserved}")

    def _on_validation_finished(self, token: int, validation: ValidationResult) -> None:
        """Applies the validation verdict: preserves failures or commits the output."""
        if not self._retire_job(token):
            return

        exit_code = self._post_exit_code
        temp_size = self._post_temp_size
        is_pl = self._post_is_pl

        self._last_validation = validation

        # The child process finished and post-processing is over: this task is complete
        # even if validation rejects the produced file.  This is the single 100 %
        # emission per task (the success path below is de-duplicated by the monotonic
        # progress wrapper).
        self.progress_changed.emit(1.0)

        if not validation.is_valid:
            # The damaged or partial result is kept under a name that says it failed.
            corrupted_path = self._preserve_failed_temp_file()
            self._cleanup_concat_file()

            tech_details = (
                f"Validation error: {validation.error_message}. "
                f"FFmpeg exit code: {exit_code}, Temp size: {temp_size} bytes. "
                f"Preserved file: {corrupted_path}"
            )
            logger.error("Output validation failed: %s", tech_details)

            # User-friendly message in Polish or English without raw sample count numbers
            # Neutral message without claiming file is incomplete until cause is confirmed
            user_msg = validation.user_message or (
                "Wynik scalania nie przeszedł weryfikacji. Szczegóły w logu."
                if is_pl
                else "Merge output failed validation. Details in log."
            )
            if corrupted_path and corrupted_path.exists():
                try:
                    c_size = corrupted_path.stat().st_size
                    if c_size < 1024 * 1024:
                        size_str = f"{c_size / 1024:.1f} KB"
                    else:
                        size_str = f"{c_size / (1024 * 1024):.2f} MB"
                except OSError:
                    size_str = "nieznany" if is_pl else "unknown"

                if is_pl:
                    display_msg = (
                        f"Błąd walidacji: {user_msg}\n"
                        f"Zachowano plik roboczy do analizy: {corrupted_path.name} (rozmiar: {size_str}, folder: {corrupted_path.parent}).\n"
                        f"Wskazówka: Plik ten można bezpiecznie usunąć ręcznie (np. klawiszem Delete w Eksploratorze plików), jeśli nie jest potrzebny."
                    )
                else:
                    display_msg = (
                        f"Validation error: {user_msg}\n"
                        f"Preserved working file for diagnostics: {corrupted_path.name} (size: {size_str}, folder: {corrupted_path.parent}).\n"
                        f"Tip: This file can be safely deleted manually (e.g. Delete key in File Explorer) if not needed."
                    )
            else:
                prefix = "Błąd walidacji:" if is_pl else "Validation error:"
                display_msg = f"{prefix} {user_msg}"

            self._state = RunnerState.FINISHED
            self.task_failed.emit(display_msg)
            return

        # Collision-safe atomic replacement (prevent TOCTOU overwrite).  A file appearing under
        # every next name (another program writing there) must end the task, not loop forever.
        assert self._final_output_path is not None
        try:
            target_destination = resolve_filename_collision(self._final_output_path)
            attempts = 1
            while target_destination.exists() or is_link(target_destination):
                if attempts >= _MAX_NAME_ATTEMPTS:
                    raise FileExistsError(target_destination)
                target_destination = resolve_filename_collision(target_destination)
                attempts += 1
        except OSError as e:
            self._cleanup_temp_files()
            if isinstance(e, FileExistsError):  # the limit above: a new file under every next name
                err_msg = (
                    f"{self._user_text(_TEXT_NO_FREE_NAME).format(self._final_output_path.name, self._final_output_path.parent)}\n"
                    f"No free name for '{self._final_output_path}' after {_MAX_NAME_ATTEMPTS} attempts: {e!r}"
                )
            else:  # the folder itself (access, drive, name): said like any other failed save of the result
                err_msg = (
                    f"{describe_os_error(e, self._final_output_path.parent)}\n"
                    f"Failed to find a free name for '{self._final_output_path}': {e}"
                )
            logger.error(err_msg)
            self._state = RunnerState.FINISHED
            self.task_failed.emit(err_msg)
            return

        try:
            self.result_name_chosen.emit(str(target_destination), self._temp_output_path.stat().st_size)
            os.replace(self._temp_output_path, target_destination)
            logger.info("Atomically committed %s -> %s", self._temp_output_path, target_destination)
        except OSError as e:
            self._cleanup_temp_files()
            err_msg = (
                f"{describe_os_error(e, target_destination.parent)}\n"
                f"Failed to commit output file to destination '{target_destination}': {e}"
            )
            logger.error(err_msg)
            self._state = RunnerState.FINISHED
            self.task_failed.emit(err_msg)
            return

        # Clean up concat demuxer helper file
        self._cleanup_concat_file()

        # Emit completion
        self.progress_changed.emit(1.0)
        self._state = RunnerState.FINISHED
        self.task_completed.emit(str(target_destination))

    def _cleanup_temp_files(self) -> None:
        """Removes temporary output file if present."""
        if self._temp_output_path and self._temp_output_path.exists():
            try:
                self._temp_output_path.unlink()
                logger.debug("Removed temporary output %s", self._temp_output_path)
            except OSError as e:
                logger.warning("Could not delete temporary output %s: %s", self._temp_output_path, e)

        self._cleanup_concat_file()

    def _cleanup_concat_file(self) -> None:
        """Removes concat demuxer file if present."""
        if self._concat_file_path and self._concat_file_path.exists():
            try:
                self._concat_file_path.unlink()
                logger.debug("Removed temporary concat file %s", self._concat_file_path)
            except OSError as e:
                logger.warning("Could not delete temporary concat file %s: %s", self._concat_file_path, e)
