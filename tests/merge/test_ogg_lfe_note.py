"""The plan says that OGG stores the LFE of 5.1 louder, and how to keep it (decision L2).

Measured on FFmpeg's libvorbis, a tone in the LFE of 5.1: +0.2 dB at 10 Hz, +1.7 dB at 60 Hz,
+2.5 dB at 200 Hz, the same with both Vorbis decoders, at every quality; above 250 Hz the encoder
cuts the LFE off.  The other channels +0.09 dB, 7.1 +0.06 dB, Opus and AAC unchanged.  The sentence
comes only with an OGG result in 5.1 from a source with an LFE, in the Merge and the Cut tab.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

WORDS = {"pl": ("LFE", "2,5 dB", "FLAC", "OPUS"), "en": ("LFE", "2.5 dB", "FLAC", "OPUS")}
NAMES = {"2.1": 3, "5.1": 6, "7.1": 8, "stereo": 2}


def source(path: Path, layout: str, lfe_freq: int = 60, codec: tuple[str, ...] = ("-c:a", "pcm_s16le")) -> Path:
    n = NAMES[layout]
    lfe = {"2.1": 2, "5.1": 3, "7.1": 3}.get(layout)
    expr = "|".join(f"0.2*sin(2*PI*{lfe_freq if k == lfe else 300 + 100 * k}*t)" for k in range(n))
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"aevalsrc={expr}:s=48000:c={layout}:d=2", *codec, str(path)],
                   check=True, timeout=60)
    return path


def tone_amp(path: Path, channel: int, channels: int, freq: int) -> float:
    data = array("f")
    data.frombytes(subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-f", "f32le", "-"], check=True, capture_output=True,
                                  timeout=60).stdout)
    re = im = 0.0
    for i in range(24000, 72000):
        v = data[i * channels + channel]
        re += v * math.cos(2 * math.pi * freq * i / 48000)
        im += v * math.sin(2 * math.pi * freq * i / 48000)
    return 2 * math.hypot(re, im) / 48000


@pytest.mark.parametrize(("layout", "low_db", "high_db"), [("5.1", 1.0, 3.0), ("7.1", -0.3, 0.3)])
def test_what_libvorbis_does_to_the_lfe(tmp_path, layout, low_db, high_db):
    """Fails when a new libvorbis changes it: the sentence must follow."""
    wav = source(tmp_path / "s.wav", layout)
    ogg = tmp_path / "s.ogg"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(wav), "-c:a", "libvorbis", "-q:a", "6", str(ogg)], check=True, timeout=60)
    n = NAMES[layout]
    gain = 20 * math.log10(tone_amp(ogg, 3, n, 60) / tone_amp(wav, 3, n, 60))
    assert low_db <= gain <= high_db, gain


@pytest.mark.parametrize("language", ["pl", "en"])
def test_the_merge_tab_says_it_for_ogg_in_5_1(tmp_path, language):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files([source(tmp_path / "a.ogg", "5.1", codec=("-c:a", "libvorbis")), source(tmp_path / "b.wav", "5.1")])
    wait_for_merge_files(view)
    text = view.lbl_compatibility.text()
    assert all(w in text for w in WORDS[language]), text


@pytest.mark.parametrize("layout", ["7.1", "stereo"])
def test_the_merge_tab_is_silent_about_it_otherwise(tmp_path, layout):
    set_application_language("en")
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files([source(tmp_path / "a.ogg", layout, codec=("-c:a", "libvorbis")), source(tmp_path / "b.wav", layout)])
    wait_for_merge_files(view)
    assert "libvorbis" not in view.lbl_compatibility.text(), view.lbl_compatibility.text()


def test_the_merge_tab_is_silent_about_it_for_flac_in_5_1(tmp_path):
    set_application_language("en")
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files([source(tmp_path / "a.ogg", "5.1", codec=("-c:a", "libvorbis")), source(tmp_path / "b.wav", "5.1")])
    wait_for_merge_files(view)
    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("flac"))
    assert "libvorbis" not in view.lbl_compatibility.text(), view.lbl_compatibility.text()


@pytest.mark.parametrize(("language", "layout", "said"), [
    ("pl", "5.1", True), ("en", "5.1", True), ("en", "2.1", True), ("en", "7.1", False), ("en", "stereo", False),
])
def test_the_cut_tab_says_it_when_ogg_is_chosen(tmp_path, language, layout, said):
    """2.1 is stored as 5.1 by libvorbis, its LFE too."""
    set_application_language(language)
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    (tmp_path / "out").mkdir()
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.set_source(source(tmp_path / "s.wav", layout))
    wait_for_cut_source(view)
    assert "libvorbis" not in view.lbl_range_validation.text()
    view.chk_fmt_ogg.setChecked(True)
    text = view.lbl_range_validation.text()
    assert all(w in text for w in WORDS[language]) is said, text
