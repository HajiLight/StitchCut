"""A cut of a film keeps the time of the film: silence where the film has no sound.

FFmpeg seeks a film on its own clock.  A film whose sound starts 0.5 s after the picture gave,
for the range 0-3 s, 2.5 s that began with the sound; a range past the end of a sound shorter
than the picture was refused.  Now the cut has the whole length of the range (up to the end of
the film, never further): silence before the sound and after it, the sound exactly where the
film has it (to the sample for PCM and FLAC, to a frame for AAC).  "Original" cannot put silence
into a copy of the packets, so it encodes the sound again then, and says so.

Real films: picture from lavfi, sound moved by ``-itsoffset``; real FFmpeg, the real Cut tab.
"""

from __future__ import annotations

from array import array
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.core.time_utils import format_seconds_with_fraction
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe")

RATE = 48000
DELAY = 0.5
EXACT = "weryfikacja: dokładna"
# codec: (film, extension of an "Original" cut)
FILMS = {"aac": (".mp4", ".m4a"), "pcm_s16le": (".mkv", ".wav"), "flac": (".mkv", ".flac")}
AAC_FRAME = 1024


def make_film(folder: Path, codec: str, delay: float = DELAY, sound: float = 3.0, picture: float = 4.0) -> Path:
    """``picture`` seconds of picture; ``sound`` seconds of noise starting ``delay`` s into the film."""
    path = folder / f"film_{codec}_{int(delay * 1000)}_{sound}{FILMS[codec][0]}"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=blue:size=64x48:rate=25:duration={picture}",
         "-itsoffset", str(delay), "-f", "lavfi", "-i", f"anoisesrc=d={sound}:c=white:r={RATE}:a=0.5:s=7",
         "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", codec, str(path)],
        check=True, timeout=120,
    )
    return path


def samples(path: Path) -> array:
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "s32le", "-"],
                         capture_output=True, check=True, timeout=120).stdout
    values = array("i")
    values.frombytes(raw)
    return values


def cut(source: Path, out: Path, start: float, end: float | None, fmt: AudioOutputFormat):
    tr = TimeRange(start_seconds=start, end_seconds=end, is_to_end=end is None)
    cmd = build_cut_command(CutTaskConfig(source_path=source, time_range=tr, output_path=out,
                                          cut_mode=CutMode.AUDIO_EXTRACT, output_config=AudioOutputConfig(format=fmt)))
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    return cmd


def check(out: Path, source: Path, cmd, start: float):
    return validate_cut_result(out, source, start, expected_duration=cmd.expected_duration,
                               stream_copied=cmd.stream_copied, language="en")


def first_loud(values: array, level: int = 1 << 26) -> int:
    """Index of the first sample above 1/32 of full scale."""
    return next(i for i, v in enumerate(values) if abs(v) > level)


@pytest.mark.parametrize("fmt", [AudioOutputFormat.ORIGINAL, AudioOutputFormat.WAV])
@pytest.mark.parametrize("codec", ["pcm_s16le", "flac"])
def test_range_from_the_start_of_a_film_begins_with_its_silence_to_the_sample(tmp_path, codec, fmt):
    source = make_film(tmp_path, codec)
    out = tmp_path / f"out{FILMS[codec][1] if fmt is AudioOutputFormat.ORIGINAL else '.wav'}"
    cmd = cut(source, out, 0.0, 3.0, fmt)

    got, sound = samples(out), samples(source)
    lead = round(DELAY * RATE)
    assert len(got) == 3 * RATE
    assert not any(got[:lead])  # the film has no sound there
    assert got[lead:] == sound[: 3 * RATE - lead]  # its sound from its first sample on, at 0.5 s
    result = check(out, source, cmd, 0.0)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(EXACT), result.verification_level


@pytest.mark.parametrize("fmt", [AudioOutputFormat.ORIGINAL, AudioOutputFormat.WAV])
def test_range_from_the_start_of_an_aac_film_begins_with_its_silence_to_a_frame(tmp_path, fmt):
    source = make_film(tmp_path, "aac")
    out = tmp_path / ("out.m4a" if fmt is AudioOutputFormat.ORIGINAL else "out.wav")
    cmd = cut(source, out, 0.0, 3.0, fmt)

    got = samples(out)
    assert abs(len(got) - 3 * RATE) <= AAC_FRAME
    assert abs(first_loud(got) - DELAY * RATE) <= AAC_FRAME
    assert max(abs(v) for v in got[: round(DELAY * RATE) - AAC_FRAME]) < 1 << 20  # silence, also once encoded
    result = check(out, source, cmd, 0.0)
    assert result.is_valid, result.error_message


def test_original_of_an_aac_film_is_encoded_again_only_when_it_needs_silence(tmp_path):
    source = make_film(tmp_path, "aac")
    with_silence = cut(source, tmp_path / "a.m4a", 0.0, 3.0, AudioOutputFormat.ORIGINAL)
    assert not with_silence.stream_copied
    assert with_silence.args[with_silence.args.index("-c:a") + 1] == "aac"
    assert "192k" in with_silence.args  # as the program encodes AAC again: at least 192 kb/s

    inside = cut(source, tmp_path / "b.m4a", 1.0, 3.0, AudioOutputFormat.ORIGINAL)
    assert inside.stream_copied  # the range holds sound only: still a copy of the packets


def test_sound_late_by_less_than_a_frame_keeps_the_copy(tmp_path):
    """A copy is exact to a frame (README); a natural film is often a few ms off."""
    source = make_film(tmp_path, "aac", delay=0.035)
    # The AAC track starts with the frame of its encoder delay: about 14 ms into the film.
    assert 0.0 < probe_media_file(source).sound_delay < AAC_FRAME / RATE
    cmd = cut(source, tmp_path / "out.m4a", 0.0, 2.0, AudioOutputFormat.ORIGINAL)
    assert cmd.stream_copied
    result = check(tmp_path / "out.m4a", source, cmd, 0.0)
    assert result.is_valid, result.error_message


@pytest.mark.parametrize("codec", sorted(FILMS))
def test_range_inside_the_sound_gets_no_silence(tmp_path, codec):
    source = make_film(tmp_path, codec)
    out = tmp_path / "out.wav"
    cmd = cut(source, out, 1.0, 3.0, AudioOutputFormat.WAV)
    got = samples(out)
    assert len(got) == 2 * RATE
    assert first_loud(got) < 50  # noise from the first samples on
    if codec != "aac":
        assert got[:4096] == samples(source)[round((1.0 - DELAY) * RATE):][:4096]
    assert check(out, source, cmd, 1.0).is_valid


@pytest.mark.parametrize("end", [4.0, 4.04, None])
@pytest.mark.parametrize("codec", ["pcm_s16le", "flac", "aac"])
def test_sound_ending_before_the_picture_ends_in_silence_up_to_the_end_of_the_film(tmp_path, codec, end):
    """Sound 0-2.5 s, picture 4 s: 2-4 s is 0.5 s of sound and 1.5 s of silence, never more
    (4.04 s is accepted as the end of a 4 s file, as for any file)."""
    source = make_film(tmp_path, codec, delay=0.0, sound=2.5)
    out = tmp_path / "out.wav"
    cmd = cut(source, out, 2.0, end, AudioOutputFormat.WAV)
    got = samples(out)
    assert len(got) == 2 * RATE
    ends = round(0.5 * RATE)
    tolerance = AAC_FRAME if codec == "aac" else 0
    assert not any(got[ends + tolerance:])
    if codec != "aac":
        assert got[:ends] == samples(source)[2 * RATE:]
    result = check(out, source, cmd, 2.0)
    assert result.is_valid, result.error_message


@pytest.mark.parametrize("codec", ["pcm_s16le", "flac"])
def test_check_rejects_a_cut_without_the_silence_or_with_it_in_the_wrong_place(tmp_path, codec):
    source = make_film(tmp_path, codec)
    good = tmp_path / "good.wav"
    cmd = cut(source, good, 0.0, 3.0, AudioOutputFormat.WAV)

    # The sound alone, as the cut was before: 2.5 s.
    short = tmp_path / "short.wav"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(good), "-af", f"atrim=start_sample={round(DELAY * RATE)}",
                    str(short)], check=True, timeout=60)
    assert not check(short, source, cmd, 0.0).is_valid
    # The whole length, the sound 0.1 s too early.
    early = tmp_path / "early.wav"
    cut(source, early, 0.1, 3.1, AudioOutputFormat.WAV)
    assert not check(early, source, cmd, 0.0).is_valid
    assert check(good, source, cmd, 0.0).is_valid


@pytest.mark.parametrize("language, words", [
    ("en", ("starts at {0}:", "silence", '"Original" cannot add silence', "with loss: M4A (AAC), 192 kb/s")),
    ("pl", ("zaczyna się o {0}:", "cisza", '"Oryginalny" nie doda ciszy', "stratnie: M4A (AAC), 192 kb/s")),
])
def test_cut_tab_says_where_the_silence_is_and_that_original_is_encoded_again(tmp_path, language, words):
    set_application_language(language)
    try:
        source = make_film(tmp_path, "aac")
        # The AAC track starts with the frame of its encoder delay, 1024 samples before its sound.
        starts = format_seconds_with_fraction(probe_media_file(source).sound_delay)
        assert starts == "00:00:00.479"
        words = tuple(word.format(starts) for word in words)
        view = open_in_cut_view(tmp_path, source)
        view.chk_to_end.setChecked(False)
        view.txt_start_time.setText("00:00:00")
        view.txt_end_time.setText("00:00:03")
        label = view.lbl_range_validation.text()
        for word in words:
            assert word in label, label
        result = cut_now(view)
        task = view.queue_manager.get_tasks()[-1]
        for word in words:
            assert word in (task.conversion_plan_text or ""), task.conversion_plan_text
        assert probe_media_file(result).primary_audio.codec_name == "aac"
        assert probe_media_file(result).duration == pytest.approx(3.0, abs=0.03)
    finally:
        set_application_language("en")


def test_cut_tab_lossless_original_is_not_called_encoded_again(tmp_path):
    set_application_language("en")
    view = open_in_cut_view(tmp_path, make_film(tmp_path, "flac"))
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:03")
    label = view.lbl_range_validation.text()
    assert "starts at 00:00:00.500" in label
    assert '"Original"' not in label  # FLAC is decoded and stored again anyway, to the sample
    result = cut_now(view)
    assert view.queue_manager.get_tasks()[-1].verification_level.startswith(EXACT)
    assert len(samples(result)) == 3 * RATE


def test_cut_tab_reaches_the_end_of_the_film_not_further(tmp_path):
    set_application_language("en")
    view = open_in_cut_view(tmp_path, make_film(tmp_path, "pcm_s16le", delay=0.0, sound=2.5))
    assert view.txt_end_time.text() == "00:00:04"  # the length of the film
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:02")
    view.txt_end_time.setText("00:00:04.1")
    assert not view.btn_cut_now.isEnabled()
    assert "beyond file duration" in view.lbl_range_validation.text()
    view.txt_end_time.setText("00:00:04")
    assert "ends at 00:00:02.500" in view.lbl_range_validation.text()
    result = cut_now(view)
    assert len(samples(result)) == 2 * RATE
