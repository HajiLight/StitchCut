"""The Cut tab cuts to OGG, with the quality a merge gives: the source's, at least q6.

Before, the program could cut to OGG (a fixed q4) but the tab had no box for it.  Now the box
"OGG (Vorbis, q6 or more)" is in the tab, in the Tab order and the session, and a cut keeps
the length, the channels and the loudness of each channel.  Real FFmpeg, the real tab and queue.
Measured: libvorbis itself makes the LFE of 5.1 about 20 % louder (+1.6 dB, also without the
program; Opus and AAC keep it), so the LFE is held to a wider margin.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import subprocess

import pytest
from PySide6.QtCore import QCoreApplication, Qt

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputFormat, TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import pump_until, wait_for_cut_source

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

CHANNELS = {"mono": 1, "stereo": 2, "5.1": 6}
FORMATS = ("original", "wav", "flac", "mp3", "m4a", "opus", "ogg")


def source(tmp_path: Path, kind: str, layout: str, seconds: float = 3.0, rate: int = 48000) -> Path:
    """Each channel its own loudness (and the LFE a low tone, as LFE is)."""
    n = CHANNELS.get(layout, 4)
    expr = "|".join(
        f"{0.05 * (k + 1):.2f}*sin(2*PI*{60 if (layout == '5.1' and k == 3) else 300 + 100 * k}*t)" for k in range(n)
    )
    wav = tmp_path / f"src_{layout}.wav"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"aevalsrc={expr}:s={rate}:c={layout}:d={seconds}",
                    "-c:a", "pcm_s16le", str(wav)], check=True, timeout=60)
    if kind == "wav":
        return wav
    codec = {"flac": ["-c:a", "flac"], "mp3": ["-c:a", "libmp3lame", "-b:a", "320k"],
             "ogg_q9": ["-c:a", "libvorbis", "-q:a", "9"], "ogg_q3": ["-c:a", "libvorbis", "-q:a", "3"]}[kind]
    out = tmp_path / f"src_{layout}_{kind}.{kind.split('_')[0]}"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(wav), *codec, str(out)], check=True, timeout=60)
    return out


def cut_view(tmp_path: Path) -> CutView:
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    (tmp_path / "out").mkdir(exist_ok=True)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    return view


def cut_to_ogg(tmp_path: Path, src: Path):
    view = cut_view(tmp_path)
    view.set_source(src)
    wait_for_cut_source(view)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:00.5")
    view.txt_end_time.setText("00:00:02")
    for name in FORMATS:
        getattr(view, f"chk_fmt_{name}").setChecked(name == "ogg")
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()
    view.btn_cut_now.click()
    tasks = view.queue_manager.get_tasks()
    assert pump_until(lambda: all(t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) for t in tasks)
                      and not view.queue_manager.is_running, 120)
    task = tasks[-1]
    assert task.status is TaskStatus.COMPLETED, task.error_message
    return view, task


def channel_rms(path: Path, channels: int, start: float = 0.0, length: float | None = None) -> tuple[int, list[float]]:
    args = [FFMPEG, "-v", "error", "-ss", str(start), *(["-t", str(length)] if length else []), "-i", str(path), "-f", "f32le", "-"]
    data = array("f")
    data.frombytes(subprocess.run(args, check=True, capture_output=True, timeout=60).stdout)
    frames = len(data) // channels
    return frames, [math.sqrt(sum(data[i * channels + c] ** 2 for i in range(frames)) / frames) for c in range(channels)]


@pytest.mark.parametrize(("kind", "layout", "quality"), [
    ("wav", "mono", "10"), ("wav", "stereo", "10"), ("wav", "5.1", "10"),
    ("flac", "stereo", "10"), ("flac", "5.1", "10"),
    ("mp3", "mono", "10"), ("mp3", "stereo", "9"),
    ("ogg_q9", "stereo", "9"), ("ogg_q9", "5.1", "9"), ("ogg_q3", "stereo", "6"), ("ogg_q3", "mono", "6"),
])
def test_a_cut_to_ogg_keeps_length_channels_and_loudness(tmp_path, kind, layout, quality):
    set_application_language("en")
    src = source(tmp_path, kind, layout)
    _, task = cut_to_ogg(tmp_path, src)
    out = task.output_path
    assert out.suffix == ".ogg" and out.name.endswith("_00h00m00.500s-00h00m02s.ogg"), out.name
    assert task.ffmpeg_command[task.ffmpeg_command.index("-q:a") + 1] == quality  # as a merge: the source's, at least q6
    audio = probe_media_file(out).primary_audio
    assert (audio.codec_name, audio.channels) == ("vorbis", CHANNELS[layout])
    assert audio.channel_layout == layout
    frames, rms_out = channel_rms(out, CHANNELS[layout])
    assert frames == 72000  # 1.5 s at 48 kHz, to the sample
    _, rms_src = channel_rms(src, CHANNELS[layout], 0.5, 1.5)
    for channel, (got, want) in enumerate(zip(rms_out, rms_src)):
        margin = 0.25 if (layout == "5.1" and channel == 3) else 0.05
        assert abs(got / want - 1) < margin, (channel, got, want)


@pytest.mark.parametrize(("language", "text"), [("pl", "OGG (Vorbis, q6 i więcej)"), ("en", "OGG (Vorbis, q6 or more)")])
def test_the_box_is_named_in_both_languages(tmp_path, language, text):
    set_application_language(language)
    view = cut_view(tmp_path)
    view.retranslate_ui()
    assert view.chk_fmt_ogg.text() == text
    assert view.layout_fmt_grid.indexOf(view.chk_fmt_ogg) >= 0


def _next_tab_stop(widget):
    """The widget Tab goes to from ``widget`` (containers in the focus chain are passed over)."""
    nxt = widget.nextInFocusChain()
    while not (nxt.focusPolicy() & Qt.FocusPolicy.TabFocus):
        nxt = nxt.nextInFocusChain()
    return nxt


def test_the_box_is_in_the_tab_order_after_opus(tmp_path):
    view = cut_view(tmp_path)
    assert _next_tab_stop(view.chk_fmt_opus) is view.chk_fmt_ogg
    assert _next_tab_stop(view.chk_fmt_ogg) is view.combo_mp3_bitrate


def test_ogg_comes_back_after_a_restart(tmp_path):
    config = tmp_path / "data"
    first = MainWindow(config_dir=config)
    first.show()
    first.cut_view.chk_fmt_original.setChecked(False)
    first.cut_view.chk_fmt_ogg.setChecked(True)
    first.close()
    QCoreApplication.processEvents()
    second = MainWindow(config_dir=config)
    try:
        assert second.cut_view.chk_fmt_ogg.isChecked()
        assert AudioOutputFormat.OGG in second.cut_view._get_selected_formats()
        assert not second.cut_view.chk_fmt_original.isChecked()
    finally:
        second.queue_manager.shutdown()
        second.deleteLater()


@pytest.mark.parametrize(("language", "words"), [("pl", "OGG zapisuje 4.0 jako"), ("en", "OGG stores 4.0 as")])
def test_extra_silent_channels_of_ogg_are_told(tmp_path, language, words):
    """libvorbis stores 4.0 with more channels (see "Dodatkowe kanały OPUS i OGG")."""
    set_application_language(language)
    view = cut_view(tmp_path)
    view.set_source(source(tmp_path, "wav", "4.0"))
    wait_for_cut_source(view)
    view.chk_fmt_ogg.setChecked(True)
    assert words in view.lbl_range_validation.text(), view.lbl_range_validation.text()


def test_ogg_beyond_vorbis_rates_is_refused_in_the_tab(tmp_path):
    set_application_language("en")
    view = cut_view(tmp_path)
    view.set_source(source(tmp_path, "wav", "stereo", seconds=0.5, rate=384000))
    wait_for_cut_source(view)
    view.chk_fmt_original.setChecked(False)
    view.chk_fmt_ogg.setChecked(True)
    text = view.lbl_range_validation.text()
    assert "384000 Hz" in text and "OGG" in text and "WAV" in text, text
    assert not view.btn_cut_now.isEnabled()
