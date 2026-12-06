"""Remaining defects.

Real FFmpeg / ffprobe, real QueueManager + runner, real Qt.  Dialogs that would block
the test run (QDialog.exec) are answered by monkeypatching exec only.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication, QDialog

from stitchcut.core.audio_metadata import probe_media_file, probe_wav_fast
from stitchcut.core.models import (
    CutMode,
    CutTaskConfig,
    MergeTaskConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import run_now


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(["stitchcut_test", "-platform", "offscreen"])


def _pump_until(predicate, timeout_s: float = 120.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def _ffmpeg(*args: str) -> None:
    res = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def _wav(path: Path, seconds: float = 1.0, rate: int = 44100, freq: int = 440) -> Path:
    _ffmpeg("-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate={rate}:duration={seconds}",
            "-c:a", "pcm_s16le", str(path))
    return path


def _run(qm: QueueManager, task: TaskItem, timeout_s: float = 180.0) -> TaskItem:
    task_id = run_now(qm, task)
    t = qm.get_task(task_id)
    assert _pump_until(lambda: t.status not in (TaskStatus.PENDING, TaskStatus.RUNNING), timeout_s), t.status
    return t


def _merge_task(inputs: list[Path], out: Path, target: str, use_filter: bool = False) -> TaskItem:
    return TaskItem(
        task_id="", task_type=TaskType.MERGE, source_description=f"[{len(inputs)}]", target_description=out.name,
        output_path=out, merge_config=MergeTaskConfig(input_paths=tuple(inputs), output_path=out,
                                                     target_format=target, use_filter_complex=use_filter),
    )


def _cut_task(src: Path, out: Path, tr: TimeRange) -> TaskItem:
    return TaskItem(
        task_id="", task_type=TaskType.CUT, source_description=src.name, target_description=out.name,
        output_path=out, cut_config=CutTaskConfig(source_path=src, time_range=tr, output_path=out,
                                                  cut_mode=CutMode.ORIGINAL),
    )


# --------------------------------------------------------------------------- #
# 1. probe_wav_fast: WAV written to a pipe (header sizes unknown)
# --------------------------------------------------------------------------- #

@pytest.fixture
def piped_wav(tmp_path) -> Path:
    """A 2 s WAV that FFmpeg streamed to stdout: RIFF/data sizes are 0xFFFFFFFF."""
    path = tmp_path / "from_pipe.wav"
    with open(path, "wb") as f:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2:sample_rate=48000",
                        "-c:a", "pcm_s16le", "-f", "wav", "pipe:1"], stdout=f, check=True)
    return path


def test_probe_wav_fast_reports_real_duration_of_piped_wav(piped_wav):
    meta = probe_wav_fast(piped_wav)
    assert meta is not None
    assert meta.duration == pytest.approx(2.0, abs=0.01), f"piped 2 s WAV reported as {meta.duration:.0f} s"
    assert meta.primary_audio.duration_ts == pytest.approx(96000, abs=1)


def test_builders_use_real_duration_of_piped_wav(piped_wav, tmp_path):
    cut = build_cut_command(CutTaskConfig(
        source_path=piped_wav, time_range=TimeRange(start_seconds=0.5, is_to_end=True),
        output_path=tmp_path / "cut.wav", cut_mode=CutMode.ORIGINAL))
    assert cut.expected_duration == pytest.approx(1.5, abs=0.01), cut.expected_duration

    second = _wav(tmp_path / "second.wav", 1.0, rate=48000)
    merge = build_merge_command(MergeTaskConfig(input_paths=(piped_wav, second), output_path=tmp_path / "m.wav"),
                                temp_dir=tmp_path)
    assert merge.expected_duration == pytest.approx(3.0, abs=0.01), merge.expected_duration


# --------------------------------------------------------------------------- #
# 2. Paste dialog: a range past the end of the file is blocked
# --------------------------------------------------------------------------- #

def test_paste_dialog_blocks_range_beyond_end(qapp):
    from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog

    dlg = PasteRangesDialog(source_path=Path("rec.wav"), total_duration=60.0)
    try:
        dlg.txt_ranges_input.setPlainText("00:00:01 - 00:00:10 A\n00:00:50 - 00:01:30 B")
        assert not dlg.btn_cut_now.isEnabled(), "a range ending at 1:30 of a 1:00 file can be cut"
        assert not dlg.btn_add_to_queue.isEnabled()

        dlg.txt_ranges_input.setPlainText("00:00:01 - 00:00:10 A\n00:00:50 - 00:01:00 B")
        assert dlg.btn_cut_now.isEnabled(), "valid ranges must stay allowed"

        dlg.txt_ranges_input.setPlainText("00:01:10 - koniec C")
        assert not dlg.btn_cut_now.isEnabled(), "'to end' starting after the end of the file can be cut"
    finally:
        dlg.deleteLater()


# --------------------------------------------------------------------------- #
# 3. "Show command" in the Queue tab must not leave concat_*.txt behind
# --------------------------------------------------------------------------- #

def test_show_command_does_not_leak_concat_file(tmp_path, qapp, monkeypatch):
    from stitchcut.ui.queue_view import QueueView

    inputs = [_wav(tmp_path / f"s{i}.wav") for i in range(2)]
    qm = QueueManager(config_dir=tmp_path / "cfg")
    qm.add_task(_merge_task(inputs, tmp_path / "out.wav", "wav"), run_now=False)  # not started: no command yet
    view = QueueView(queue_manager=qm)
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)  # the details dialog is closed at once
    try:
        view.table_queue.selectRow(0)
        view._on_show_command_clicked()
        leftovers = list((tmp_path / "cfg").glob("concat_*.txt")) + list(tmp_path.glob("concat_*.txt"))
        assert leftovers == [], f"'Show command' left files behind: {leftovers}"
    finally:
        view.deleteLater()


# --------------------------------------------------------------------------- #
# 4. Long file names: the .tmp_ prefix must not push a name over 255 characters
# --------------------------------------------------------------------------- #

def test_cut_with_250_character_output_name(tmp_path, qapp):
    src = _wav(tmp_path / "src.wav", 2.0)
    out = tmp_path / (("nagranie_" + "x" * 237) + ".wav")  # 250 characters, valid on NTFS
    assert len(out.name) == 250
    qm = QueueManager(config_dir=tmp_path / "cfg")
    task = _run(qm, _cut_task(src, out, TimeRange(start_seconds=0.0, end_seconds=1.0)))
    assert task.status == TaskStatus.COMPLETED, task.error_message
    assert out.exists()


def test_failed_long_name_is_preserved_under_255_characters(tmp_path, qapp):
    src = _wav(tmp_path / "src.wav", 2.0)
    out = tmp_path / (("nagranie_" + "y" * 237) + ".wav")
    qm = QueueManager(config_dir=tmp_path / "cfg")
    task = _run(qm, _cut_task(src, out, TimeRange(start_seconds=100.0, end_seconds=101.0)))  # past the end
    assert task.status == TaskStatus.FAILED
    preserved = [p for p in tmp_path.iterdir() if p.name.startswith("BLAD_WALIDACJI_")]
    assert len(preserved) == 1, list(tmp_path.iterdir())
    assert len(preserved[0].name) <= 255
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".tmp_")]


# --------------------------------------------------------------------------- #
# 5. Windows command length limit for a large merge started from the queue
# --------------------------------------------------------------------------- #

_LONG_STEM = "Wyklad z historii sztuki nowoczesnej - nagranie z dyktafonu sala 12 (czesc"


def _many_inputs(tmp_path: Path, count: int, mixed_rates: bool) -> list[Path]:
    src_dir = tmp_path / "many"
    src_dir.mkdir()
    a = _wav(tmp_path / "base_a.wav", 0.2, rate=44100, freq=500)
    b = _wav(tmp_path / "base_b.wav", 0.2, rate=48000 if mixed_rates else 44100, freq=700)
    files = []
    for i in range(count):
        # names with characters that need escaping on an FFmpeg command / filter graph
        p = src_dir / f"{_LONG_STEM} {i:03d}) O'Brien [take, 1]; v2.wav"
        shutil.copyfile(a if i % 2 == 0 else b, p)
        files.append(p)
    return files


@pytest.mark.parametrize("mixed_rates", [False, True], ids=["compatible", "different_sample_rates"])
def test_large_merge_from_queue_exceeding_windows_command_limit(tmp_path, qapp, mixed_rates):
    files = _many_inputs(tmp_path, 200, mixed_rates)
    out = tmp_path / "merged.flac"
    naive = subprocess.list2cmdline(["ffmpeg"] + [arg for f in files for arg in ("-i", str(f))])
    assert len(naive) > 32767, "precondition: one -i per file exceeds the CreateProcess limit"

    qm = QueueManager(config_dir=tmp_path / "cfg")
    task = _run(qm, _merge_task(files, out, "flac", use_filter=True))
    assert task.status == TaskStatus.COMPLETED, task.error_message
    assert probe_media_file(out).duration == pytest.approx(200 * 0.2, abs=0.5)
    assert len(subprocess.list2cmdline(task.ffmpeg_command)) < 32767
    leftovers = [p.name for p in (tmp_path / "cfg").iterdir() if p.suffix == ".txt"]
    assert leftovers == [], f"temporary list files left behind: {leftovers}"


# --------------------------------------------------------------------------- #
# 6. OSError from saving the queue state when a task starts
# --------------------------------------------------------------------------- #

_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 0x00000001
_OPEN_EXISTING = 3


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing semantics")
def test_locked_queue_state_file_does_not_break_task_start(tmp_path, qapp):
    src = _wav(tmp_path / "src.wav", 2.0)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    task_id = qm.add_task(_cut_task(src, tmp_path / "out.wav", TimeRange(start_seconds=0.0, end_seconds=1.0)))

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # e.g. a backup / sync tool reading queue_state.json: it cannot be replaced meanwhile
    handle = kernel32.CreateFileW(str(qm.queue_file), _GENERIC_READ, _FILE_SHARE_READ, None, _OPEN_EXISTING, 0, None)
    assert handle and handle != ctypes.c_void_p(-1).value
    try:
        qm.start_queue()
        t = qm.get_task(task_id)
        assert _pump_until(lambda: t.status not in (TaskStatus.PENDING, TaskStatus.RUNNING), 60)
        assert t.status == TaskStatus.COMPLETED, t.error_message
    finally:
        kernel32.CloseHandle(handle)


# --------------------------------------------------------------------------- #
# 7. Final FFmpeg progress output is parsed (no call to a missing method)
# --------------------------------------------------------------------------- #

def test_final_stdout_is_parsed_without_error(tmp_path, qapp, caplog):
    caplog.set_level(logging.DEBUG, logger="stitchcut.services.process_runner")
    src = _wav(tmp_path / "src.wav", 0.5)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    for i in range(5):  # short runs: FFmpeg often exits before its last progress block is read
        task = _run(qm, _cut_task(src, tmp_path / f"o{i}.wav", TimeRange(start_seconds=0.0, end_seconds=0.4)))
        assert task.status == TaskStatus.COMPLETED, task.error_message
    drain_errors = [r.getMessage() for r in caplog.records if "draining remaining stdout" in r.getMessage()]
    assert drain_errors == [], drain_errors
