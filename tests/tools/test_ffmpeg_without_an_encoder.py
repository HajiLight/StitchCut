"""FFmpeg without the encoder of the chosen format: the user is told which format and what to do.

The FFmpeg at the path of the Settings tab is a small wrapper around the real FFmpeg 9 that
asks for an encoder name the real one does not have, so the error lines come from FFmpeg
itself.  For "a build without libmp3lame" the wrapper writes the real name back into them.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import POLISH_TRANSLATIONS, set_application_language
from stitchcut.services.ffmpeg_builder import ENCODER_FORMAT_NAMES, encoder_format_name
from stitchcut.services.process_runner import TEXT_NO_ENCODER, missing_encoder
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

REAL_FFMPEG = shutil.which("ffmpeg")
REAL_FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(not (REAL_FFMPEG and REAL_FFPROBE), reason="needs ffmpeg and ffprobe")

_WRAPPER = '''import subprocess, sys
real, encoder, restore = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
gone = encoder + "_not_in_this_build"
args = [gone if a == encoder else a for a in sys.argv[4:]]
done = subprocess.run([real, *args], capture_output=True)
err = done.stderr.replace(gone.encode(), encoder.encode()) if restore else done.stderr
sys.stdout.buffer.write(done.stdout)
sys.stderr.buffer.write(err)
sys.exit(done.returncode)
'''


def _ffmpeg_without(tmp_path: Path, encoder: str, restore_name: bool = True) -> Path:
    script = tmp_path / "ffmpeg_without_encoder.py"
    script.write_text(_WRAPPER, encoding="utf-8")
    bat = tmp_path / "ffmpeg_bez_kodera.bat"
    bat.write_text(
        f'@echo off\r\n"{sys.executable}" "{script}" "{REAL_FFMPEG}" {encoder} {int(restore_name)} %*\r\n',
        encoding="utf-8",
    )
    return bat


def _wav(path: Path, seconds: float = 1.0) -> Path:
    subprocess.run(
        [REAL_FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-ac", "2", str(path)],
        check=True, timeout=60,
    )
    return path


def _window(tmp_path: Path, language: str, ffmpeg: Path) -> MainWindow:
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    window.settings_view.txt_ffmpeg_path.setText(str(ffmpeg))
    window.settings_view.txt_ffprobe_path.setText(REAL_FFPROBE)
    window.show()
    QCoreApplication.processEvents()
    return window


SENTENCES = {
    "en": ("This FFmpeg has no MP3 encoder, so nothing was saved.", "or set its path in Settings.", "nie ma"),
    "pl": ("Ten FFmpeg nie ma kodera MP3, więc nic nie zostało zapisane.", "albo wskaż jego plik w Ustawieniach.", "encoder"),
}


def _check_the_message(view, language: str, format_words: str = "MP3") -> None:
    shown = view.lbl_status.text()
    sentence, where, foreign = SENTENCES[language]
    assert sentence.replace("MP3", format_words) in shown, shown
    # The whole sentence, with what to do, fits in the status line (not cut with "…").
    assert shown.endswith(where) and "winget install Gyan.FFmpeg --source winget" in shown, shown
    assert foreign not in shown, shown
    assert "\n" not in shown and "exit code" not in shown
    # The details stay as they were: FFmpeg's own lines.
    assert "Unknown encoder" in view._error_details
    assert "FFmpeg process failed with exit code" in view._error_details


@pytest.mark.parametrize("language", ["pl", "en"])
def test_cut_to_mp3_with_ffmpeg_without_libmp3lame_names_the_format(tmp_path, language):
    window = _window(tmp_path, language, _ffmpeg_without(tmp_path, "libmp3lame"))
    view = window.cut_view
    window.tabs.setCurrentWidget(view)
    view.set_source(_wav(tmp_path / "nagranie.wav", 2.0))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:01")
    view.chk_fmt_original.setChecked(False)
    view.chk_fmt_mp3.setChecked(True)

    view.btn_cut_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running, 60)

    assert window.queue_manager.get_tasks()[-1].status is TaskStatus.FAILED
    _check_the_message(view, language)
    assert not list((tmp_path / "out").glob("*.mp3"))


@pytest.mark.parametrize("language", ["pl", "en"])
def test_merge_to_mp3_with_ffmpeg_without_libmp3lame_names_the_format(tmp_path, language):
    window = _window(tmp_path, language, _ffmpeg_without(tmp_path, "libmp3lame"))
    view = window.merge_view
    view.add_files([_wav(tmp_path / "a.wav"), _wav(tmp_path / "b.wav")])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("mp3"))

    view.btn_merge_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running, 60)

    assert window.queue_manager.get_tasks()[-1].status is TaskStatus.FAILED
    _check_the_message(view, language)


def test_an_encoder_the_program_does_not_know_is_named_as_ffmpeg_calls_it(tmp_path):
    # The real FFmpeg's own message, with the name it was asked for.
    window = _window(tmp_path, "en", _ffmpeg_without(tmp_path, "libvorbis", restore_name=False))
    view = window.cut_view
    view.set_source(_wav(tmp_path / "nagranie.wav", 2.0))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:01")
    view.chk_fmt_original.setChecked(False)
    view.chk_fmt_ogg.setChecked(True)

    view.btn_cut_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running, 60)

    _check_the_message(view, "en", format_words="libvorbis_not_in_this_build")


def test_other_ffmpeg_errors_keep_the_general_sentence():
    assert missing_encoder("Invalid encoder type 'h264'\nError opening output files: Invalid argument", []) is None
    assert missing_encoder("Error while decoding stream #0:0: Invalid data found", []) is None
    # Only the closing line: the name comes from the -c:a of the output, not of an input.
    args = ["ffmpeg", "-c:a", "pcm_s24le", "-i", "in.w64", "-c:a", "libopus", "-b:a", "128k", "out.opus"]
    assert missing_encoder("Error opening output files: Encoder not found", args) == "libopus"


def test_every_encoder_the_commands_use_has_a_format_name_and_the_sentence_is_translated():
    import ast

    import stitchcut.services.conversion_plan as plan_module
    import stitchcut.services.ffmpeg_builder as builder

    used = set()
    for module in (builder, plan_module):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.List, ast.Tuple)):
                items = [e.value if isinstance(e, ast.Constant) else None for e in node.elts]
                used |= {b for a, b in zip(items, items[1:]) if a in ("-c:a", "-c:v") and isinstance(b, str)}
            if isinstance(node, ast.Dict) and all(isinstance(k, ast.Constant) for k in node.keys):
                values = [v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)]
                if "libmp3lame" in values:  # the codec map of the conversion plan
                    used |= set(values)
    used -= {"copy"}
    assert {"libmp3lame", "libvorbis", "libopus", "aac", "flac", "wmav2"} <= used
    unnamed = sorted(e for e in used if not e.startswith("pcm_") and e not in ENCODER_FORMAT_NAMES)
    assert unnamed == []
    assert encoder_format_name("pcm_s24le") == "WAV" and encoder_format_name("pcm_s16be") == "AIFF"
    assert TEXT_NO_ENCODER in POLISH_TRANSLATIONS
