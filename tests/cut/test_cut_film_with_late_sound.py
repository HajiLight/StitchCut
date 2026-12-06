"""A film whose sound starts after its picture (an audio track with a start time above zero).

FFmpeg seeks a film on its own clock, so the range 1-3 s of a film whose sound starts 0.5 s
late is the sound from 0.5 s on: what is heard with the picture.  The check of the result
looked for it at 1 s in the sound and rejected the right cut as BLAD_WALIDACJI_, and the end
of the sound was taken as its length (8 s) instead of where it ends (8.5 s): the last 0.5 s
could not be cut, and "to the end" was rejected for being 0.5 s too long.  A cut keeps the
time of the film: "to the end" reaches the end of the film (9 s), with silence after the sound
(tests/cut/test_cut_of_a_film_keeps_its_time.py).

Picture made by lavfi, the sound moved by ``-itsoffset``; real FFmpeg, the real Cut tab.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe")

RATE = 44100
SOUND_SECONDS = 8.0
SAMPLES = "weryfikacja: dokładna"
PACKETS = "weryfikacja: te same pakiety"
# codec: (container, extension of an "Original" cut)
LOSSLESS = {
    "pcm_s16le": (".mov", ".wav"),
    "flac": (".mkv", ".flac"),
    "pcm_s24le": (".mkv", ".wav"),
    "alac": (".mp4", ".m4a"),
}


def late_film(folder: Path, codec: str, delay: float, container: str | None = None) -> Path:
    """9 s of picture and 8 s of pink noise starting ``delay`` seconds into the film."""
    container = container or LOSSLESS.get(codec, (".mp4",))[0]
    path = folder / f"late{int(delay * 1000)}_{codec}{container}"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=25:duration=9",
         "-itsoffset", str(delay), "-f", "lavfi", "-i", f"anoisesrc=d={SOUND_SECONDS}:c=pink:r={RATE}:a=0.4:s=3",
         "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", codec, str(path)],
        check=True, timeout=120,
    )
    return path


def cut(source: Path, out: Path, start: float, end: float | None, fmt: AudioOutputFormat):
    tr = TimeRange(start_seconds=start, end_seconds=end, is_to_end=end is None)
    cmd = build_cut_command(CutTaskConfig(source_path=source, time_range=tr, output_path=out,
                                          cut_mode=CutMode.AUDIO_EXTRACT, output_config=AudioOutputConfig(format=fmt)))
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    return cmd


def check(out: Path, source: Path, cmd, start: float):
    return validate_cut_result(out, source, start, expected_duration=cmd.expected_duration,
                               stream_copied=cmd.stream_copied, language="en")


def samples(path: Path) -> bytes:
    return subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "s32le", "-"],
                          capture_output=True, check=True, timeout=120).stdout


@pytest.mark.parametrize("delay", [0.021, 0.5])
@pytest.mark.parametrize("codec", sorted(LOSSLESS))
def test_cut_of_a_film_with_late_sound_passes_the_check(tmp_path, codec, delay):
    source = late_film(tmp_path, codec, delay)
    sound = samples(source)
    frame = 4  # s32, mono
    for fmt, ext in ((AudioOutputFormat.WAV, ".wav"), (AudioOutputFormat.ORIGINAL, LOSSLESS[codec][1])):
        out = tmp_path / f"out{ext}"
        cmd = cut(source, out, 1.0, 3.0, fmt)
        result = check(out, source, cmd, 1.0)
        assert result.is_valid, f"{fmt}: {result.error_message}"
        if codec == "alac" and fmt is AudioOutputFormat.ORIGINAL:
            # A copy of the packets from the first one after the start of the range.
            assert cmd.stream_copied
            assert result.verification_level.startswith(PACKETS), result.verification_level
            continue
        assert result.verification_level.startswith(SAMPLES), result.verification_level
        # Independently of the check: the cut is the sound from (1 s - delay) on.
        got = samples(out)
        at = round((1.0 - delay) * RATE)
        assert got[: 4096 * frame] in (sound[(at + d) * frame:(at + d + 4096) * frame] for d in (-1, 0, 1))


@pytest.mark.parametrize("start", [1.0 + 0.4 / RATE, 1.0 + 0.9 / RATE])
def test_start_between_samples_of_a_late_sound_passes_the_check(tmp_path, start):
    """Matroska keeps the start in milliseconds (6 ms = 264.6 samples); FFmpeg begins one sample
    before the nearest one there (measured with FFmpeg 9.0.2)."""
    source = late_film(tmp_path, "flac", 0.006)
    out = tmp_path / "out.flac"
    cmd = cut(source, out, start, start + 1.0, AudioOutputFormat.ORIGINAL)
    result = check(out, source, cmd, start)
    assert result.is_valid, result.error_message


@pytest.mark.parametrize("codec", ["pcm_s16le", "flac"])
def test_cut_of_a_film_with_late_sound_from_another_place_is_rejected(tmp_path, codec):
    source = late_film(tmp_path, codec, 0.5)
    out = tmp_path / "out.wav"
    for made_from, said in ((1.1, 1.0), (0.5, 1.0)):  # 0.5: the place the old check looked for
        cmd = cut(source, out, made_from, made_from + 2.0, AudioOutputFormat.WAV)
        assert not check(out, source, cmd, said).is_valid, made_from


@pytest.mark.parametrize("codec, container", [("pcm_s16le", ".mov"), ("flac", ".mkv"), ("pcm_s24le", ".mkv"), ("aac", ".mp4")])
def test_end_of_a_late_sound_is_where_it_ends(tmp_path, codec, container):
    source = late_film(tmp_path, codec, 0.5, container)
    meta = probe_media_file(source)
    assert meta.sound_delay == pytest.approx(0.5, abs=0.03)  # AAC: its encoder delay is before it
    assert meta.sound_duration == pytest.approx(8.5, abs=0.002)

    out = tmp_path / "out.wav"
    cmd = cut(source, out, 7.6, None, AudioOutputFormat.WAV)
    assert cmd.expected_duration == pytest.approx(1.4, abs=0.002)  # to the end of the film, 9 s
    result = check(out, source, cmd, 7.6)
    assert result.is_valid, result.error_message


def test_range_from_before_the_sound_holds_silence_then_the_sound_from_its_start(tmp_path):
    source = late_film(tmp_path, "pcm_s16le", 0.5)
    out = tmp_path / "out.wav"
    cmd = cut(source, out, 0.2, 2.2, AudioOutputFormat.WAV)
    assert cmd.expected_duration == pytest.approx(2.0, abs=0.001)
    result = check(out, source, cmd, 0.2)
    assert result.is_valid, result.error_message
    lead = round(0.3 * RATE) * 4
    assert not any(samples(out)[:lead])
    assert samples(out)[lead : lead + 4096 * 4] == samples(source)[: 4096 * 4]


@pytest.mark.parametrize("to_end", [False, True])
def test_cut_tab_cuts_the_last_part_of_a_late_sound(tmp_path, to_end):
    set_application_language("en")
    source = late_film(tmp_path, "pcm_s16le", 0.5)
    view = open_in_cut_view(tmp_path, source)
    view.chk_to_end.setChecked(to_end)
    view.txt_start_time.setText("00:00:07.6")
    if not to_end:
        view.txt_end_time.setText("00:00:08.4")
    result = cut_now(view)
    task = view.queue_manager.get_tasks()[-1]
    assert task.verification_level.startswith(SAMPLES), task.verification_level
    assert probe_media_file(result).duration == pytest.approx(1.4 if to_end else 0.8, abs=0.001)
