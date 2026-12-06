"""Edge cases, race conditions, stream mismatches and cancelling tasks of a batch.

Each case was an earlier defect.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import time
from typing import Callable

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from stitchcut.core.models import (
    TaskItem,
    TaskStatus,
    TimeRange,
)
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import wait_for_cut_source


AudioFactory = Callable[[str, float, int, int, str], Path]


@pytest.fixture
def make_synthetic_media(tmp_path: Path) -> AudioFactory:
    """Helper creating real media files (audio or video) using FFmpeg."""

    def _create(
        filename: str,
        duration_sec: float = 1.0,
        sample_rate: int = 44100,
        channels: int = 2,
        codec: str = "pcm_s16le",
    ) -> Path:
        out_path = tmp_path / filename
        out_path.parent.mkdir(parents=True, exist_ok=True)
        ext = out_path.suffix.lower()

        if ext in (".mp4", ".mkv", ".mov", ".webm"):
            # Synthetic video
            if channels > 0:
                # Video with audio
                cmd = [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", f"testsrc=duration={duration_sec}:size=320x240:rate=30",
                    "-f", "lavfi", "-i", f"sine=frequency=1000:sample_rate={sample_rate}:duration={duration_sec}",
                    "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac",
                    str(out_path),
                ]
            else:
                # Silent video (NO audio stream)
                cmd = [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", f"testsrc=duration={duration_sec}:size=320x240:rate=30",
                    "-c:v", "libx264", "-preset", "ultrafast",
                    str(out_path),
                ]
        else:
            # Synthetic audio
            layout = "stereo" if channels == 2 else ("mono" if channels == 1 else f"{channels}c")
            cmd = [
                "ffmpeg", "-y",
                "-f", "lavfi",
                "-i", f"sine=frequency=1000:sample_rate={sample_rate}:duration={duration_sec}",
                "-ar", str(sample_rate),
                "-ac", str(channels),
            ]
            if ext == ".flac":
                cmd.extend(["-c:a", "flac"])
            elif ext == ".mp3":
                cmd.extend(["-c:a", "libmp3lame", "-b:a", "128k"])
            elif ext == ".m4a":
                cmd.extend(["-c:a", "aac", "-b:a", "128k"])
            else:
                cmd.extend(["-c:a", codec])
            cmd.append(str(out_path))

        res = subprocess.run(cmd, capture_output=True, text=True)
        assert res.returncode == 0, f"FFmpeg failed creating {filename}: {res.stderr}"
        return out_path

    return _create


# ==============================================================================
# WEKTOR 2: ILUZJA ANULOWANIA ZADANIA W CUTVIEW (Phantom Background Tasks Bug)
# ==============================================================================

class TestCutBatchCancel:
    """Attacks multi-format cut cancellation: cancel_current_task leaves subsequent tasks running!"""

    def test_cancel_in_the_cut_tab_stops_the_whole_batch(
        self, make_synthetic_media: AudioFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cancel in the cut tab stops the whole batch.

        Earlier: Clicking Cancel during multi-format cut cancels task 1, but tasks 2 & 3 run secretly in background!"""
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)

        src = make_synthetic_media("source_long.wav", duration_sec=3.0)
        qm = QueueManager(config_dir=tmp_path)
        cv = CutView(queue_manager=qm)
        cv.show()
        QApplication.processEvents()

        cv.set_source(src)
        wait_for_cut_source(cv)
        cv.txt_output_dir.setText(str(tmp_path))

        # Select 3 formats: WAV, MP3, FLAC
        cv.chk_fmt_original.setChecked(False)
        cv.chk_fmt_wav.setChecked(True)
        cv.chk_fmt_mp3.setChecked(True)
        cv.chk_fmt_flac.setChecked(True)

        cv.txt_start_time.setText("00:00:00")
        cv.txt_end_time.setText("00:00:02")

        # Click Cut Now
        cv.btn_cut_now.click()
        QApplication.processEvents()

        # Confirm queue is running task 1
        assert qm.is_running
        assert len(qm.get_tasks()) == 3

        # User clicks Cancel in CutView
        cv.btn_cancel.click()
        QApplication.processEvents()

        # Let the event loop process queue cancellation
        for _ in range(30):
            QApplication.processEvents()
            time.sleep(0.05)

        # Earlier: QueueManager._on_runner_cancelled calls self._process_next_task()!
        # Because the queue was running, it immediately picked Task 2 (MP3) and executed it!
        # While CutView has cleared active IDs and hid the cancel button!
        all_tasks = qm.get_tasks()
        remaining_running_or_completed = [
            t for t in all_tasks if t.status in (TaskStatus.RUNNING, TaskStatus.COMPLETED)
        ]

        assert len(remaining_running_or_completed) == 0, (
            f"User clicked 'Cancel', "
            f"but subsequent batch tasks were NOT cancelled and ran in the background! "
            f"Statuses: {[t.status.value for t in all_tasks]}"
        )

        cv.close()


# ==============================================================================
# WEKTOR 3: PRZEDWCZESNY BANER SUKCESU W CUTVIEW
# ==============================================================================

class TestCutBatchBanner:
    """Attacks multi-format cut: success banner pops up after first task completes while next tasks are still running."""

    def test_the_cut_banner_waits_for_the_last_task_of_the_batch(
        self, make_synthetic_media: AudioFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The cut banner waits for the last task of the batch.

        Earlier: CutView displays 'Cut completed successfully!' when task 1 completes, before task 2 is done!"""
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)

        src = make_synthetic_media("source_batch.wav", duration_sec=1.5)
        qm = QueueManager(config_dir=tmp_path)
        cv = CutView(queue_manager=qm)
        cv.show()
        QApplication.processEvents()

        cv.set_source(src)
        wait_for_cut_source(cv)
        cv.txt_output_dir.setText(str(tmp_path))

        # Select 2 formats: WAV and MP3
        cv.chk_fmt_original.setChecked(False)
        cv.chk_fmt_wav.setChecked(True)
        cv.chk_fmt_mp3.setChecked(True)

        cv.txt_start_time.setText("00:00:00")
        cv.txt_end_time.setText("00:00:01")

        premature_success_observed = False

        def on_task_finished(task: TaskItem) -> None:
            nonlocal premature_success_observed
            # If there are still active tasks running in CutView, success widget MUST NOT be visible!
            if len(cv._active_task_ids) > 0 and cv.widget_success.isVisible():
                premature_success_observed = True

        qm.task_finished.connect(on_task_finished)

        cv.btn_cut_now.click()

        for _ in range(80):
            QApplication.processEvents()
            if not qm.is_running:
                break
            time.sleep(0.05)

        # Earlier: cut_view.py sets widget_success.setVisible(True) inside _on_queue_task_finished
        # even when other active tasks from the batch are still running!
        assert not premature_success_observed, (
            "CutView displayed 'Cut completed successfully!' "
            "prematurely while the second format was still actively being processed!"
        )

        cv.close()


# ==============================================================================
# WEKTOR 5: ROZŁĄCZENIE ŚLEDZENIA ZADAŃ PRZY MASOWYM WYCINANIU (Active Task Drop)
# ==============================================================================

class TestCutBatchTracking:
    """Attacks CutView._enqueue_range_list: sets _active_task_ids = [first_id], dropping all remaining ranges!"""

    def test_every_range_of_a_cut_batch_is_followed_by_the_tab(
        self, make_synthetic_media: AudioFactory, tmp_path: Path
    ) -> None:
        """Every range of a cut batch is followed by the tab.

        Earlier: Cutting 3 ranges in batch only adds first_id to _active_task_ids, abandoning ranges 2 & 3!"""
        src = make_synthetic_media("source_multi.wav", duration_sec=5.0)
        qm = QueueManager(config_dir=tmp_path)
        cv = CutView(queue_manager=qm)
        cv.show()
        QApplication.processEvents()

        cv.set_source(src)
        wait_for_cut_source(cv)
        cv.txt_output_dir.setText(str(tmp_path))

        r1 = TimeRange(start_seconds=0.0, end_seconds=1.0)
        r2 = TimeRange(start_seconds=1.0, end_seconds=2.0)
        r3 = TimeRange(start_seconds=2.0, end_seconds=3.0)

        # Enqueue range list with run_now=True
        cv._enqueue_range_list([r1, r2, r3], run_now=True)

        # Earlier: cut_view.py had:
        # self._active_task_ids = [first_id]
        # It tracked only 1 task instead of all 3!
        assert len(cv._active_task_ids) == 3, (
            f"CutView only tracked {len(cv._active_task_ids)} tasks "
            f"out of 3 enqueued ranges! Abandoned remaining tasks, causing UI to show completion after first range!"
        )

        cv.close()


# ==============================================================================
# WEKTOR 8: BLOKOWANIE PRZYCISKÓW ŹRÓDŁA W CUTVIEW PODCZAS CIĘCIA
# ==============================================================================

class TestCutTabButtonsDuringACut:
    """Attacks CutView: btn_choose_source, btn_open_source_dir, btn_paste_ranges must be disabled while running."""

    def test_cut_view_disables_source_and_paste_buttons_during_execution(
        self, make_synthetic_media: AudioFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)

        src = make_synthetic_media("source_lock_test.wav", duration_sec=3.0)
        qm = QueueManager(config_dir=tmp_path)
        cv = CutView(queue_manager=qm)
        cv.show()
        QApplication.processEvents()

        cv.set_source(src)
        wait_for_cut_source(cv)
        cv.txt_output_dir.setText(str(tmp_path))
        cv.txt_start_time.setText("00:00:00")
        cv.txt_end_time.setText("00:00:02")

        cv.btn_cut_now.click()
        QApplication.processEvents()

        assert qm.is_running
        assert cv.btn_choose_source.isEnabled() is False, "CutView.btn_choose_source remained enabled during cut!"
        assert cv.btn_paste_ranges.isEnabled() is False, "CutView.btn_paste_ranges remained enabled during cut!"
        assert cv.btn_open_source_dir.isEnabled() is False, "CutView.btn_open_source_dir remained enabled during cut!"

        cv.btn_cancel.click()
        for _ in range(20):
            QApplication.processEvents()
            time.sleep(0.05)
        cv.close()
