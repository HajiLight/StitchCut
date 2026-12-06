"""Process execution utilities with hidden console flags on Windows and invocation tracking.

Guarantees:
- Console window flashing is completely eliminated on Windows (CREATE_NO_WINDOW + SW_HIDE).
- Cross-platform transparency (zero side effects on Linux / macOS).
- DEBUG logging for every process launch with exact caller file and line.
- Global process invocation counter for monitoring and testing.
- Blocking I/O (ffprobe) can be dispatched to a Qt worker thread and observed
  asynchronously through signals; the GUI thread never has to wait for it.
"""

from __future__ import annotations

import ctypes
import inspect
import logging
import subprocess
import sys
import threading
import time
from typing import Any, Callable, TypeVar

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QRunnable, QThreadPool, QTimer, Signal
from shiboken6 import Shiboken

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

_PROCESS_COUNTER = 0


def get_process_count() -> int:
    """Returns the total number of processes launched via process_utils."""
    return _PROCESS_COUNTER


def hidden_run_kwargs() -> dict[str, Any]:
    """Returns kwargs ensuring child processes do not display a console window on Windows."""
    if sys.platform != "win32":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": si,
    }


def _log_process_launch(cmd: Any) -> None:
    global _PROCESS_COUNTER
    _PROCESS_COUNTER += 1

    caller_str = "unknown"
    frame = inspect.currentframe()
    if frame and frame.f_back and frame.f_back.f_back:
        caller = frame.f_back.f_back
        caller_str = f"{caller.f_code.co_filename}:{caller.f_lineno} in {caller.f_code.co_name}"
    elif frame and frame.f_back:
        caller = frame.f_back
        caller_str = f"{caller.f_code.co_filename}:{caller.f_lineno} in {caller.f_code.co_name}"

    logger.debug(
        "[Process #%d] Launching: %s | Caller: %s",
        _PROCESS_COUNTER,
        cmd,
        caller_str,
    )


class OperationCancelled(RuntimeError):
    """The work on this thread was cancelled; its result does not matter any more."""


class CancelToken:
    """Stops the work of one worker thread: its child processes at once, its loops at their next check."""

    def __init__(self) -> None:
        self._cancelled = threading.Event()
        self._lock = threading.Lock()
        self._processes: list[subprocess.Popen] = []

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def cancel(self) -> None:
        self._cancelled.set()
        with self._lock:
            processes = list(self._processes)
        for process in processes:
            _kill_quietly(process)

    def _watch(self, process: subprocess.Popen) -> None:
        with self._lock:
            self._processes.append(process)
        if self.is_cancelled:
            _kill_quietly(process)


def _kill_quietly(process: subprocess.Popen) -> None:
    try:
        process.kill()
    except OSError as e:
        logger.debug("Process %s could not be stopped, it has probably ended: %s", process.pid, e)


_THREAD_STATE = threading.local()


def run_with_cancel_token(token: CancelToken, func: Callable[[], _T]) -> _T:
    """Runs ``func`` with processes and loops on this thread answering to ``token``."""
    _THREAD_STATE.token = token
    try:
        return func()
    finally:
        _THREAD_STATE.token = None


def _current_token() -> CancelToken | None:
    return getattr(_THREAD_STATE, "token", None)


def raise_if_cancelled() -> None:
    """For long loops that start no process."""
    token = _current_token()
    if token is not None and token.is_cancelled:
        raise OperationCancelled("cancelled")


# A helper process must not outlive the program, also when the program is killed: Windows then
# closes this job's handle and ends everything in it.  GUI programs the user opens are not put in it.
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001
_job_handle: int | None = None
_job_lock = threading.Lock()


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        "read_operations", "write_operations", "other_operations", "read_bytes", "write_bytes", "other_bytes",
    )]


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("per_process_user_time", ctypes.c_longlong),
        ("per_job_user_time", ctypes.c_longlong),
        ("limit_flags", ctypes.c_uint32),
        ("minimum_working_set", ctypes.c_size_t),
        ("maximum_working_set", ctypes.c_size_t),
        ("active_process_limit", ctypes.c_uint32),
        ("affinity", ctypes.c_size_t),
        ("priority_class", ctypes.c_uint32),
        ("scheduling_class", ctypes.c_uint32),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits),
        ("io", _IoCounters),
        ("process_memory_limit", ctypes.c_size_t),
        ("job_memory_limit", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


def _kernel32() -> ctypes.WinDLL:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
    kernel32.SetInformationJobObject.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    kernel32.AssignProcessToJobObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    return kernel32


def _kill_on_exit_job(kernel32: ctypes.WinDLL) -> int | None:
    """The one job of this program.  Its handle stays open until the process ends, on purpose."""
    global _job_handle
    with _job_lock:
        if _job_handle is None:
            job = kernel32.CreateJobObjectW(None, None)
            if not job:
                logger.warning("No job object for child processes: error %d", ctypes.get_last_error())
                return None
            limits = _ExtendedLimits()
            limits.basic.limit_flags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(
                job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                logger.warning("The job object could not be set up: error %d", ctypes.get_last_error())
                kernel32.CloseHandle(job)
                return None
            _job_handle = job
        return _job_handle


def tie_child_to_this_program(pid: int) -> None:
    """Makes a child process die with this program.  Failing is not an error for the child's work."""
    if sys.platform != "win32" or pid <= 0:
        return
    kernel32 = _kernel32()
    job = _kill_on_exit_job(kernel32)
    if job is None:
        return
    handle = kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
    if not handle:
        logger.debug("Process %d has already ended: error %d", pid, ctypes.get_last_error())
        return
    if not kernel32.AssignProcessToJobObject(job, handle):
        logger.warning("Process %d will not die with this program: error %d", pid, ctypes.get_last_error())
    kernel32.CloseHandle(handle)


_CANCEL_CHECK_SEC = 0.1


def run_process(cmd: Any, **kwargs: Any) -> subprocess.CompletedProcess:
    """Like subprocess.run, with hidden window flags on Windows, logging and tracking.

    The process dies with this program, and with the cancel token of its thread if there is one.
    """
    _log_process_launch(cmd)
    merged_kwargs = {**hidden_run_kwargs(), **kwargs}
    timeout = merged_kwargs.pop("timeout", None)
    check = merged_kwargs.pop("check", False)
    stdin_data = merged_kwargs.pop("input", None)
    if merged_kwargs.pop("capture_output", False):
        merged_kwargs["stdout"] = subprocess.PIPE
        merged_kwargs["stderr"] = subprocess.PIPE
    if stdin_data is not None:
        merged_kwargs["stdin"] = subprocess.PIPE

    token = _current_token()
    deadline = None if timeout is None else time.monotonic() + timeout
    with subprocess.Popen(cmd, **merged_kwargs) as process:
        tie_child_to_this_program(process.pid)
        if token is not None:
            token._watch(process)
        pending_input = stdin_data
        while True:
            left = None if deadline is None else deadline - time.monotonic()
            step = _CANCEL_CHECK_SEC if token is not None else left
            if left is not None:
                step = min(step, left)
            try:
                stdout, stderr = process.communicate(pending_input, timeout=step)
                break
            except subprocess.TimeoutExpired:
                pending_input = None
                if deadline is not None and time.monotonic() >= deadline:
                    process.kill()
                    stdout, stderr = process.communicate()
                    raise subprocess.TimeoutExpired(cmd, timeout, output=stdout, stderr=stderr) from None
            except BaseException:
                process.kill()
                raise
        code = process.poll()
    if token is not None and token.is_cancelled:
        raise OperationCancelled("cancelled")
    if check and code:
        raise subprocess.CalledProcessError(code, cmd, output=stdout, stderr=stderr)
    return subprocess.CompletedProcess(cmd, code, stdout, stderr)


def popen_process(cmd: Any, **kwargs: Any) -> subprocess.Popen:
    """Spawns an asynchronous subprocess with hidden window flags on Windows."""
    _log_process_launch(cmd)
    merged_kwargs = {**hidden_run_kwargs(), **kwargs}
    process = subprocess.Popen(cmd, **merged_kwargs)
    tie_child_to_this_program(process.pid)
    token = _current_token()
    if token is not None:
        token._watch(process)
    return process


def launch_gui(cmd: Any, **kwargs: Any) -> subprocess.Popen:
    """Launches a graphical user-facing program WITHOUT hidden window flags."""
    _log_process_launch(cmd)
    # Explicitly do NOT merge hidden_run_kwargs()
    return subprocess.Popen(cmd, **kwargs)


# Marks Qt pool threads that are currently executing an off-GUI-thread job, so a
# nested call runs inline instead of waiting for a pool slot (deadlock safety).
_POOL_THREAD_STATE = threading.local()


_ACTIVE_JOBS: set[AsyncJob] = set()


class AsyncJob(QObject):
    """One-shot asynchronous execution of a blocking callable on a Qt pool thread.

    The job is started with :meth:`start` and reports back through signals:

    * ``finished(object)`` — the callable returned; payload is its return value,
    * ``failed(object)`` — the callable raised; payload is the exception instance.

    Signals are emitted from the worker thread, so receivers living in the GUI thread
    get them through the event loop (queued connection) and never block on the work.
    """

    finished = Signal(object)
    failed = Signal(object)

    def __init__(
        self,
        func: Callable[..., Any],
        /,
        *args: Any,
        parent: QObject | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(parent)
        self._func = func
        self._args = args
        self._kwargs = kwargs
        self._started = threading.Event()
        self._done = threading.Event()
        self._outcome: Any = None
        self._error: BaseException | None = None
        self._runnable: _PoolJob | None = None

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> "AsyncJob":
        """Queues the work on the global Qt thread pool and returns self."""
        if self._runnable is not None:
            raise RuntimeError("AsyncJob already started")
        _job_remover()  # created here, on the thread that owns the jobs
        _ACTIVE_JOBS.add(self)
        self._runnable = _PoolJob(self)
        QThreadPool.globalInstance().start(self._runnable)
        return self

    def wait_started(self, timeout: float = 5.0) -> bool:
        """Waits until the worker has begun executing (bounded)."""
        return self._started.wait(timeout)

    def join(self, timeout: float | None = None) -> None:
        """Blocks until the worker finished (used by synchronous callers/tests).

        If invoked on the Qt GUI/main thread, pumps a local QEventLoop so child process
        pipes and Windows messages keep flowing, avoiding CRT pipe deadlocks.
        """
        if self._done.is_set():
            return
        if threading.current_thread() is threading.main_thread() and QCoreApplication.instance() is not None:
            loop = QEventLoop()
            self.finished.connect(loop.quit)
            self.failed.connect(loop.quit)
            if self._done.is_set():
                return
            timer = None
            if timeout is not None:
                timer = QTimer()
                timer.setSingleShot(True)
                timer.timeout.connect(loop.quit)
                timer.start(int(timeout * 1000))
            loop.exec()
            if timer is not None:
                timer.stop()
        else:
            self._done.wait(timeout)

    # -- results -----------------------------------------------------------
    @property
    def is_finished(self) -> bool:
        return self._done.is_set()

    @property
    def outcome(self) -> Any:
        return self._outcome

    @property
    def error(self) -> BaseException | None:
        return self._error


class _JobRemover(QObject):
    """Deletes finished jobs on the thread that owns them, once their result has been sent.

    Queued after the result, so the receivers get the result first.  The Python object keeps
    outcome and error for whoever still holds it.
    """

    remove = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.remove.connect(self._delete_job)

    def _delete_job(self, job: AsyncJob) -> None:
        """Connections first: one may hold the last reference to the job's parent.

        Released inside the job's own destructor, that would delete the parent, and with it this
        job a second time (a real abort: a view dropped right after reading its files).
        """
        if not Shiboken.isValid(job):  # the parent may be gone by now, and the job with it
            return
        # The signals are looked up in the class, not through QMetaMethod.fromSignal(job.finished):
        # in PySide6 6.12 that call keeps a hidden reference to the job, so no job (with its
        # events, cancel token and finished child processes) was ever freed.
        for signal, method in ((job.finished, _FINISHED_SIGNAL), (job.failed, _FAILED_SIGNAL)):
            if job.isSignalConnected(method):
                signal.disconnect()
        job.deleteLater()


_FINISHED_SIGNAL = AsyncJob.staticMetaObject.method(AsyncJob.staticMetaObject.indexOfSignal("finished(PyObject)"))
_FAILED_SIGNAL = AsyncJob.staticMetaObject.method(AsyncJob.staticMetaObject.indexOfSignal("failed(PyObject)"))

_REMOVER: _JobRemover | None = None
_REMOVER_LOCK = threading.Lock()


def _job_remover() -> _JobRemover:
    global _REMOVER
    with _REMOVER_LOCK:
        if _REMOVER is None:
            _REMOVER = _JobRemover()
        return _REMOVER


class _PoolJob(QRunnable):
    """Glue runnable executed by Qt's thread pool on behalf of :class:`AsyncJob`."""

    def __init__(self, owner: AsyncJob) -> None:
        super().__init__()
        # The pool deletes the runnable after run(), and only then PySide lets go of it.  With
        # auto delete off, PySide kept every runnable, and through it its job, until the end.
        self.setAutoDelete(True)
        self._owner = owner

    def run(self) -> None:  # noqa: D102 - QRunnable API
        owner = self._owner
        _POOL_THREAD_STATE.active = True
        owner._started.set()
        try:
            owner._outcome = owner._func(*owner._args, **owner._kwargs)
        except BaseException as exc:  # noqa: BLE001 - delivered through ``failed``
            owner._error = exc
        finally:
            _POOL_THREAD_STATE.active = False
            owner._done.set()
            _ACTIVE_JOBS.discard(owner)
        try:
            if owner._error is not None:
                owner.failed.emit(owner._error)
            else:
                owner.finished.emit(owner._outcome)
        except RuntimeError:
            return  # Underlying C++ QObject deleted by caller/test before job completed
        # Only now: Qt objects must not be deleted while another thread is emitting from them.
        try:
            _job_remover().remove.emit(owner)
        except RuntimeError:
            return  # the cleanup object may be gone already when the program is closing


def run_off_gui_thread(func: Callable[..., _T], /, *args: Any, **kwargs: Any) -> _T:
    """Executes a blocking callable on a Qt worker thread and *awaits* its result.

    Use this only where the caller genuinely needs the value immediately (e.g. bulk
    project loading or a headless helper).  Interactive paths must use :class:`AsyncJob`
    so the event loop keeps running; blocking the GUI thread on a semaphore is exactly
    the freeze this module exists to prevent.
    """
    if getattr(_POOL_THREAD_STATE, "active", False):
        # Nested call from inside an off-thread job: run inline, never deadlock.
        return func(*args, **kwargs)

    job = AsyncJob(func, *args, **kwargs)
    job.start()
    job.join()
    if job.error is not None:
        raise job.error
    return job.outcome

