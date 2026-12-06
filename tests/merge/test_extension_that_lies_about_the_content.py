"""A file whose extension names another format than it holds is treated by its content.

Measured before (real FFmpeg, Auto, two files of 1 s each): two MP3s called .wav gave
"Compatible" and "result.wav" with MP3 inside (FLAC called .wav: FLAC inside a WAV, which
almost nothing plays); AAC (ADTS or M4A) and WAV called .mp3 got "Compatible", then FFmpeg
stopped with -22.  In Cut, "Original" of AAC called .mp3 was a copy into an MP3 file.
Now such files are converted to the format of the result, and the label says why; "Original"
in Cut takes the extension of what the file holds, as for a file without an extension.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import MergeTaskConfig
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.audio_validator import validate_merge_result
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view
from tests.qt_wait import wait_for_merge_files

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

# what is inside: FFmpeg arguments, the codec ffprobe sees
CONTENT = {
    "mp3": (["-c:a", "libmp3lame", "-f", "mp3"], "mp3"),
    "flac": (["-c:a", "flac", "-f", "flac"], "flac"),
    "adts": (["-c:a", "aac", "-f", "adts"], "aac"),
    "m4a": (["-c:a", "aac", "-f", "ipod"], "aac"),
    "wav": (["-c:a", "pcm_s16le", "-f", "wav"], "pcm_s16le"),
    "opus": (["-c:a", "libopus", "-f", "ogg"], "opus"),
}
# (content, extension, codec of the result)
LYING = [("mp3", "wav", "pcm_s16le"), ("flac", "wav", "pcm_s16le"), ("adts", "mp3", "mp3"), ("m4a", "mp3", "mp3"),
         ("wav", "mp3", "mp3"), ("mp3", "flac", "flac")]


def make(path: Path, content: str, freq: int = 440) -> Path:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=f={freq}:d=1:r=44100", "-ac", "2",
                    *CONTENT[content][0], str(path)], check=True, timeout=60)
    return path


def pair(tmp_path: Path, content: str, ext: str) -> list[Path]:
    return [make(tmp_path / f"{n}.{ext}", content, f) for n, f in (("a", 440), ("b", 1000))]


def codec_of(path: Path) -> str:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True, timeout=60).stdout
    return json.loads(out)["streams"][0]["codec_name"]


@pytest.mark.parametrize("content, ext, result_codec", LYING)
def test_merge_of_files_named_as_another_format_converts_them(tmp_path, content, ext, result_codec):
    files = pair(tmp_path, content, ext)
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto")
    assert not plan.is_stream_copy
    out = tmp_path / f"wynik.{ext}"
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out, target_format="auto"), temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    assert codec_of(out) == result_codec
    result = validate_merge_result(out, files, stream_copied=cmd.stream_copied, language="en")
    assert result.is_valid, result.error_message


@pytest.mark.parametrize("content, ext", [("opus", "ogg"), ("mp3", "mp3"), ("wav", "wav")])
def test_files_named_by_their_format_are_still_copied(tmp_path, content, ext):
    files = pair(tmp_path, content, ext)
    assert build_conversion_plan([probe_media_file(f) for f in files], "auto").is_stream_copy


def test_m4a_named_as_m4a_is_encoded_again_for_its_own_reason_not_its_name(tmp_path):
    """AAC of several files into M4A is never copied (redteam 3, A-01): the reason is the joint,
    not the name of the file."""
    files = pair(tmp_path, "m4a", "m4a")
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto")
    assert not plan.is_stream_copy and plan.mp4_aac_encoded_again


@pytest.mark.parametrize("language, words", [("en", "another format than the file extension"), ("pl", "w innym formacie")])
def test_label_says_the_content_is_converted(tmp_path, language, words):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files(pair(tmp_path, "adts", "mp3"))
    wait_for_merge_files(view)
    label = view.lbl_compatibility.text()
    assert words in label and "a.mp3" in label, label
    assert "Compatible (Lossless" not in label and "Zgodne (obsługiwane" not in label, label


def test_cut_original_of_aac_named_mp3_takes_the_extension_of_its_format(tmp_path):
    set_application_language("en")
    source = make(tmp_path / "nagranie.mp3", "adts")
    view = open_in_cut_view(tmp_path, source)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:00.2")
    view.txt_end_time.setText("00:00:00.8")
    result = cut_now(view)
    assert result.suffix == ".aac" and codec_of(result) == "aac"


def test_cut_original_of_an_adpcm_wav_stays_a_wav(tmp_path):
    """ADPCM, GSM and G.723 are real WAV content (decoded to PCM), not a WAV named wrongly."""
    set_application_language("en")
    source = tmp_path / "dyktafon.wav"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=1:r=8000", "-c:a", "adpcm_ms", str(source)],
                   check=True, timeout=60)
    view = open_in_cut_view(tmp_path, source)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:00.2")
    view.txt_end_time.setText("00:00:00.8")
    result = cut_now(view)
    assert result.suffix == ".wav" and codec_of(result).startswith("pcm_")
