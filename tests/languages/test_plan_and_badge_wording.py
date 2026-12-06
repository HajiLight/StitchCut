"""Wording of the plan window and of the check badge.

The plan window said "1 plik(ów)" instead of a real Polish form, and a merge checked with no
tolerance at all said "[weryfikacja: tolerancja (0 próbek / 0.0 ms)]".
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from tests.media_files import write_wav
from tests.merge.test_merge_mixed_params_content import merge_through_ui

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")


@pytest.mark.parametrize(
    ("language", "counts", "foreign"),
    [("pl", ("1 plik [", "2 pliki ["), ("plik(ów)",)), ("en", ("1 file [", "2 files ["), ("file(s)",))],
)
def test_the_plan_window_counts_files_with_real_words(tmp_path, language, counts, foreign):
    set_application_language(language)
    files = [
        write_wav(tmp_path / "a.wav", rate=8000, channels=1),
        write_wav(tmp_path / "b.wav", rate=16000, channels=1),
        write_wav(tmp_path / "c.wav", rate=16000, channels=1),
    ]
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto", tmp_path / "o.wav")
    text = ConversionPlanDialog(plan=plan)._build_plan_text()
    assert all(c in text for c in counts), text
    assert not any(f in text for f in foreign), text


@pytest.mark.parametrize(("language", "words", "tolerance"), [("pl", ("liczba próbek", "dokładne"), "toleranc"), ("en", ("sample count", "exact"), "toleran")])
def test_a_check_without_tolerance_does_not_call_itself_a_tolerance(tmp_path, language, words, tolerance):
    """WAV + WavPack to WAV: WavPack samples are not compared one by one, and no tolerance is allowed."""
    set_application_language(language)
    wav = tmp_path / "a.wav"
    flac = tmp_path / "b.wv"
    for path, codec in ((wav, ["-c:a", "pcm_s16le"]), (flac, ["-c:a", "wavpack"])):
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.5:sample_rate=8000", *codec, str(path)], check=True, timeout=60)
    done = merge_through_ui([wav, flac], tmp_path / "out", "wav")
    badge = done.view._format_verification_level(done.task.verification_level)
    assert "(0 " not in badge and tolerance not in badge and any(w in badge for w in words), badge
