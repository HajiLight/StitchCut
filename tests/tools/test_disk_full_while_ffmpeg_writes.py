"""The disk fills up while FFmpeg writes the result: the user is told that, and nothing is left.

Stage 9, on a real 64 MB drive filled while FFmpeg wrote an MP3: FFmpeg 9 ended with code -28
and "No space left on device", the working file was removed, but the user read only "FFmpeg
could not process the files and nothing was saved. The cause is in the details."

Here the FFmpeg of the Settings tab is a small wrapper: the real FFmpeg 9 does the work, and then
the wrapper ends the way FFmpeg 9 ended on the full drive, with its very lines (recorded there).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.process_runner import disk_was_full
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

REAL_FFMPEG = shutil.which("ffmpeg")
REAL_FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(not (REAL_FFMPEG and REAL_FFPROBE), reason="needs ffmpeg and ffprobe")

# The last lines of FFmpeg 9.0.2 on the full test drive (libmp3lame, Stage 9).
FFMPEG_ON_A_FULL_DISK = (
    "[aost#0:0/libmp3lame @ 00000194f62aa700] Error submitting a packet to the muxer: No space left on device\n"
    "[out#0/mp3 @ 00000194f41b2e40] Error muxing a packet\n"
    "[out#0/mp3 @ 00000194f41b2e40] Task finished with error code: -28 (No space left on device)\n"
    "[out#0/mp3 @ 00000194f41b2e40] Terminating thread with return code -28 (No space left on device)\n"
    "[out#0/mp3 @ 00000194f41b2e40] Error writing trailer: No space left on device\n"
    "[out#0/mp3 @ 00000194f41b2e40] Error closing file: No space left on device\n"
    "Conversion failed!\n"
)

_WRAPPER = '''import subprocess, sys
done = subprocess.run([sys.argv[1], *sys.argv[3:]], capture_output=True)
sys.stdout.buffer.write(done.stdout)
sys.stderr.buffer.write(done.stderr)
sys.stderr.write(open(sys.argv[2], encoding="utf-8").read())
sys.exit(-28)
'''

SENTENCES = {
    "pl": "Za mało miejsca na dysku w folderze {0}. Zwolnij miejsce albo wybierz inny folder.",
    "en": "Not enough disk space in the folder {0}. Free some space or choose another folder.",
}


def _ffmpeg_on_a_full_disk(tmp_path: Path) -> Path:
    script = tmp_path / "ffmpeg_full_disk.py"
    script.write_text(_WRAPPER, encoding="utf-8")
    lines = tmp_path / "full_disk_lines.txt"
    lines.write_text(FFMPEG_ON_A_FULL_DISK, encoding="utf-8")
    bat = tmp_path / "ffmpeg_pelny_dysk.bat"
    bat.write_text(f'@echo off\r\n"{sys.executable}" "{script}" "{REAL_FFMPEG}" "{lines}" %*\r\n', encoding="utf-8")
    return bat


def _wav(path: Path, seconds: float = 1.0) -> Path:
    subprocess.run([REAL_FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-ac", "2", str(path)],
                   check=True, timeout=60)
    return path


def _window(tmp_path: Path, language: str) -> MainWindow:
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    window.settings_view.txt_ffmpeg_path.setText(str(_ffmpeg_on_a_full_disk(tmp_path)))
    window.settings_view.txt_ffprobe_path.setText(REAL_FFPROBE)
    window.show()
    QCoreApplication.processEvents()
    return window


def _check(view, language: str, out: Path) -> None:
    shown = view.lbl_status.text()
    assert SENTENCES[language].format(out) in shown, shown
    assert "No space left on device" in view._error_details
    assert "exit code -28" in view._error_details
    assert list(out.iterdir()) == []  # the working file is gone too


@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_cut_on_a_disk_that_fills_up_says_so(tmp_path, language):
    window = _window(tmp_path, language)
    view = window.cut_view
    window.tabs.setCurrentWidget(view)
    view.set_source(_wav(tmp_path / "nagranie.wav", 2.0))
    wait_for_cut_source(view)
    out = tmp_path / "out"
    out.mkdir()
    view.txt_output_dir.setText(str(out))
    view.chk_to_end.setChecked(True)
    view.chk_fmt_original.setChecked(False)
    view.chk_fmt_mp3.setChecked(True)
    view.btn_cut_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running and not window.queue_manager.has_live_process, 60)
    assert window.queue_manager.get_tasks()[-1].status is TaskStatus.FAILED
    _check(view, language, out)


@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_merge_on_a_disk_that_fills_up_says_so(tmp_path, language):
    window = _window(tmp_path, language)
    view = window.merge_view
    view.add_files([_wav(tmp_path / "a.wav"), _wav(tmp_path / "b.wav")])
    wait_for_merge_files(view)
    out = tmp_path / "out"
    out.mkdir()
    view.txt_output_dir.setText(str(out))
    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("mp3"))
    view.btn_merge_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running and not window.queue_manager.has_live_process, 60)
    assert window.queue_manager.get_tasks()[-1].status is TaskStatus.FAILED
    _check(view, language, out)


def test_only_a_full_disk_is_taken_for_one():
    assert disk_was_full(FFMPEG_ON_A_FULL_DISK, 1)
    assert disk_was_full("", -28)
    assert not disk_was_full("Error while decoding stream #0:0: Invalid data found\nConversion failed!", -1094995529)
    assert not disk_was_full("Error opening output files: Encoder not found", -40)
