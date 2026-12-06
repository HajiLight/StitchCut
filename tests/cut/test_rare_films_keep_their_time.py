"""The rarer films keep their time too: Ogg (Theora + Vorbis), ASF (WMV + WMA made by FFmpeg), ALAC
deeper than 24 bits.

The cut of a film has silence where the film has no sound (test_cut_of_a_film_keeps_its_time.py).
Three kinds of film were cut another way and got none, while the Cut tab said they would:
- Vorbis in Ogg and WMA made by FFmpeg are cut by counting samples from the start of the sound,
  which ignored where that sound starts in the film: the tone at 0.8 s of the film came at 0.0 s
  of a cut from 0.6 s and at 0.3 s of one from 0 s, and a range from before the sound was
  rejected as too long;
- ASF says every stream lasts as long as the file: 2.5 s of sound in a 4 s WMV "lasted 4.05 s";
- FFmpeg writes ALAC of at most 24 bits, so a deeper one cannot get the silence in "Original":
  it stays a copy of the sound alone, and the tab says so (FFmpeg cannot make such a file, so
  that test changes the bit depth in the probed metadata of a real 24-bit ALAC film).

Real films made by FFmpeg (picture from lavfi, the sound moved by ``-itsoffset``), real FFmpeg.
"""

from __future__ import annotations

from array import array
import dataclasses
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services import ffmpeg_builder
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe")

RATE = 44100
TONE = "if(gt(t\\,0.3)\\,0.5*sin(2*PI*440*t)\\,0)"  # silent for 0.3 s, then a tone
# kind: (film, picture, sound, extension of "Original" with silence, tolerance of the tone in s)
FILMS = {
    "ogg": (".ogg", ["-c:v", "libtheora"], ["-c:a", "libvorbis"], ".ogg", 0.01),
    "asf": (".wmv", ["-c:v", "wmv2"], ["-c:a", "wmav2", "-b:a", "128k"], ".mka", 0.01),
}


def make_film(folder: Path, kind: str, delay: float = 0.5, sound: float = 3.0, signal: str = TONE) -> Path:
    ext, picture, audio, _, _ = FILMS[kind]
    path = folder / f"{kind}_{int(delay * 1000)}_{sound}{ext}"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=25:duration=4",
         "-itsoffset", str(delay), "-f", "lavfi", "-i", f"aevalsrc={signal}:s={RATE}:c=mono:d={sound}",
         "-map", "0:v", "-map", "1:a", *picture, *audio, str(path)],
        check=True, timeout=120,
    )
    return path


def cut(source: Path, out: Path, start: float, end: float | None, fmt: AudioOutputFormat, meta=None):
    tr = TimeRange(start_seconds=start, end_seconds=end, is_to_end=end is None)
    cmd = build_cut_command(CutTaskConfig(source_path=source, time_range=tr, output_path=out, cut_mode=CutMode.AUDIO_EXTRACT,
                                          output_config=AudioOutputConfig(format=fmt)), source_metadata=meta)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    result = validate_cut_result(out, source, start, expected_duration=cmd.expected_duration,
                                 stream_copied=cmd.stream_copied, language="en")
    assert result.is_valid, result.error_message
    return cmd


def samples(path: Path) -> array:
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE),
                          "-f", "s32le", "-"], capture_output=True, check=True, timeout=120).stdout
    values = array("i")
    values.frombytes(raw)
    return values


def tone_at(values: array) -> float:
    return next(i for i, v in enumerate(values) if abs(v) > 1 << 27) / RATE


@pytest.mark.parametrize("fmt", [AudioOutputFormat.WAV, AudioOutputFormat.ORIGINAL])
@pytest.mark.parametrize("kind", sorted(FILMS))
def test_range_from_the_start_has_the_silence_and_the_sound_in_its_place(tmp_path, kind, fmt):
    source = make_film(tmp_path, kind)
    out = tmp_path / ("out.wav" if fmt is AudioOutputFormat.WAV else f"out{FILMS[kind][3]}")
    cmd = cut(source, out, 0.0, 2.0, fmt)
    got = samples(out)
    assert len(got) == 2 * RATE
    assert tone_at(got) == pytest.approx(0.8, abs=FILMS[kind][4])  # 0.5 s of silence + 0.3 s of the sound
    assert not any(got[: round(0.45 * RATE)])  # the film has no sound there
    assert not cmd.stream_copied


@pytest.mark.parametrize("kind", sorted(FILMS))
def test_range_inside_the_sound_is_on_the_clock_of_the_film(tmp_path, kind):
    source = make_film(tmp_path, kind)
    out = tmp_path / "out.wav"
    cut(source, out, 0.6, 2.0, AudioOutputFormat.WAV)
    got = samples(out)
    assert len(got) == round(1.4 * RATE)
    assert tone_at(got) == pytest.approx(0.2, abs=FILMS[kind][4])  # it came at 0.0 s


@pytest.mark.parametrize("kind", sorted(FILMS))
def test_sound_shorter_than_the_picture_ends_in_silence(tmp_path, kind):
    source = make_film(tmp_path, kind, delay=0.0, sound=2.5, signal="0.5*sin(2*PI*440*t)")
    meta = probe_media_file(source)
    assert meta.sound_duration == pytest.approx(2.5, abs=0.06)  # ASF said 4.05 s
    out = tmp_path / "out.wav"
    cut(source, out, 2.0, None, AudioOutputFormat.WAV)
    got = samples(out)
    assert len(got) == round((meta.cut_end - 2.0) * RATE)
    assert not any(got[round(0.6 * RATE):])  # after the sound, to the end of the film


@pytest.mark.parametrize("delay, sound, film_end", [(0.5, 3.0, 4.0), (0.0, 2.5, 4.046), (0.5, 4.0, None)])
def test_wmv_ends_with_its_last_frame_not_with_the_length_of_the_file(tmp_path, delay, sound, film_end):
    """ASF says the file lasts until its last stream ended plus where the sound started (4.454 s
    for 4 s of picture and sound from 0.5 s): "to the end" gave 0.45 s of silence after the last
    frame.  The film ends with its last packet: here the picture (when the sound starts first,
    ASF moves the picture by the encoder delay, 46 ms)."""
    source = make_film(tmp_path, "asf", delay=delay, sound=sound)
    meta = probe_media_file(source)
    # The sound ends after the picture: the film ends with it.  Decoded with every frame, a WMA
    # made by FFmpeg has one frame (2048 samples) more than its packets: that frame is in the cut
    # (and ASF times are whole milliseconds).
    frame = 0
    if film_end is None:
        assert meta.sound_duration > 4.4
        film_end, frame = meta.sound_duration, 2048 + round(0.002 * RATE)
    assert meta.cut_end == pytest.approx(film_end, abs=0.001)
    out = tmp_path / "out.wav"
    cut(source, out, 3.0, None, AudioOutputFormat.WAV)
    assert 0 <= len(samples(out)) - round((film_end - 3.0) * RATE) <= frame


def test_cut_tab_of_an_ogg_film_says_and_makes_the_silence(tmp_path):
    set_application_language("en")
    view = open_in_cut_view(tmp_path, make_film(tmp_path, "ogg"))
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:02")
    assert "with silence before it" in view.lbl_range_validation.text()
    result = cut_now(view)
    got = samples(result)
    assert len(got) == 2 * RATE
    assert tone_at(got) == pytest.approx(0.8, abs=0.01)


@pytest.mark.parametrize("start", [0.6, 1.0])
def test_original_of_a_wmv_is_stored_as_flac_from_the_right_place(tmp_path, start):
    """A copy of the packets of a WMA made by FFmpeg in a film began about two frames early: the
    tone 0.2 s into the cut 0.6-2 s came at 0.114 s.  Decoded with every frame, it is exact."""
    source = make_film(tmp_path, "asf")
    out = tmp_path / "out.mka"
    cmd = cut(source, out, start, 2.0, AudioOutputFormat.ORIGINAL)
    assert not cmd.stream_copied
    assert probe_media_file(out).primary_audio.codec_name == "flac"
    got = samples(out)
    assert len(got) == round((2.0 - start) * RATE)
    if start < 0.8:
        assert tone_at(got) == pytest.approx(0.8 - start, abs=0.005)
    else:
        assert tone_at(got) < 0.001  # the tone from the first samples


@pytest.mark.parametrize("language, note", [
    ("en", '"Original" stores the WMA of this film as FLAC, without loss'),
    ("pl", '"Oryginalny" zapisze WMA tego filmu jako FLAC, bezstratnie'),
])
def test_cut_tab_says_original_of_a_wmv_is_flac(tmp_path, language, note):
    set_application_language(language)
    try:
        view = open_in_cut_view(tmp_path, make_film(tmp_path, "asf"))
        view.chk_to_end.setChecked(False)
        view.txt_start_time.setText("00:00:01")
        view.txt_end_time.setText("00:00:02")
        assert note in view.lbl_range_validation.text()
        result = cut_now(view)
        assert note in (view.queue_manager.get_tasks()[-1].conversion_plan_text or "")
        assert result.suffix == ".mka" and probe_media_file(result).primary_audio.codec_name == "flac"
    finally:
        set_application_language("en")


@pytest.fixture
def deep_alac(tmp_path):
    """A real ALAC film (24 bits, the most FFmpeg writes), probed as if it had 32."""
    source = tmp_path / "alac.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=25:duration=4",
         "-itsoffset", "0.5", "-f", "lavfi", "-i", f"aevalsrc={TONE}:s={RATE}:c=mono:d=3",
         "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "alac",
         "-sample_fmt", "s32p", str(source)],
        check=True, timeout=120,
    )
    meta = probe_media_file(source)
    assert meta.primary_audio.bit_depth == 24
    deep = dataclasses.replace(meta, audio_streams=(dataclasses.replace(meta.primary_audio, bit_depth=32),))
    return source, meta, deep


def test_alac_deeper_than_ffmpeg_writes_stays_a_copy_and_is_checked_as_one(tmp_path, deep_alac):
    source, meta, deep = deep_alac
    assert ffmpeg_builder.film_original_keeps_no_silence(deep, ".m4a", 0.0, 2.0) == 32
    assert ffmpeg_builder.film_original_keeps_no_silence(meta, ".m4a", 0.0, 2.0) is None  # 24 bits: encoded again with the silence
    assert ffmpeg_builder.film_original_keeps_no_silence(deep, ".m4a", 1.0, 2.0) is None  # no silence needed
    cmd = cut(source, tmp_path / "out.m4a", 0.0, 2.0, AudioOutputFormat.ORIGINAL, meta=deep)
    assert cmd.stream_copied
    assert cmd.expected_duration == pytest.approx(1.5, abs=0.001)  # the sound alone
    wav = cut(source, tmp_path / "out.wav", 0.0, 2.0, AudioOutputFormat.WAV, meta=deep)
    assert wav.expected_duration == pytest.approx(2.0)  # WAV has the silence


@pytest.mark.parametrize("language, copy, silence", [
    ("en", '"Original" copies this sound without the silence', "with silence before it"),
    ("pl", '"Oryginalny" skopiuje ten dźwięk bez ciszy', "przed dźwiękiem jest cisza"),
])
def test_cut_tab_says_original_of_such_an_alac_has_no_silence(tmp_path, deep_alac, language, copy, silence):
    set_application_language(language)
    try:
        source, _, deep = deep_alac
        view = open_in_cut_view(tmp_path, source)
        view._source_metadata = deep
        tr = TimeRange(0.0, 2.0)
        only_original = view._film_silence_note(tr, [AudioOutputFormat.ORIGINAL])
        assert copy in only_original and "32" in only_original
        assert silence not in only_original  # it would not be true
        both = view._film_silence_note(tr, [AudioOutputFormat.ORIGINAL, AudioOutputFormat.WAV])
        assert copy in both and silence in both
        assert copy not in view._film_silence_note(tr, [AudioOutputFormat.WAV])
    finally:
        set_application_language("en")
