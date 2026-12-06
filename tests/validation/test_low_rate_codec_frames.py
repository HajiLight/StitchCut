"""A lossy codec is only as exact as its frame, and at low sample rates a frame is long.

Before, the check of a result's length allowed 60 ms per lossy file (two frames at 44.1 kHz),
whatever the rate, and nothing for the frame of the result itself.  So correct merges were
rejected and kept as VALIDATION_FAILED_ (measured on the FFmpeg the tests run with):

- WAV to raw ``.aac`` (ADTS) at 16 kHz and lower: the result keeps the encoder delay
  (1024 samples) and the filled last frame, 4.16 s for 4.08 s at 16 kHz;
- WAV to WMA at 3.5 and 4.5 kHz (512-sample frames, a result up to a frame longer);
- WMA files at 4 kHz and lower in a list: each decodes exactly a frame shorter than its header
  says (128 ms at 4 kHz; at 8 kHz 64 ms, so 20 files failed too);
- a cut of a 1 kHz WMA, copied or converted (frame 0.5 s);
- raw AC-3 at 44.1 kHz longer than about 5 minutes: its packet times are rounded down to
  1/90000 s, so the measured length lost 0.4 s in 30 minutes.

Now the codec's frame is counted.  A shorter result is judged as strictly as before, so a
result that lost a part is still rejected.  Since then WMA below 8000 Hz is refused by the plan
(tests/merge/test_wma_lowest_rate.py), so the WMA cases here run at 8 kHz and more.
"""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import subprocess
import wave

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import MergeTaskConfig
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.audio_validator import (
    merge_duration_tolerance,
    validate_cut_result,
    validate_merge_result,
    validate_merged_file,
)
from stitchcut.services.ffmpeg_builder import build_merge_command
from tests.merge.test_merge_mixed_params_content import merge_through_ui
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")


def tone(path: Path, rate: int, channels: int, seconds: float) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(
            int(8000 * math.sin(i * 0.05)).to_bytes(2, "little", signed=True) * channels
            for i in range(int(rate * seconds))
        ))
    return path


def encode(source: Path, out: Path, codec: str) -> Path:
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(source), "-c:a", codec, str(out)], check=True, timeout=300)
    return out


def merge(files: list[Path], out: Path, target: str = "auto") -> bool:
    """Real FFmpeg; returns the verdict of the program's whole check."""
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out, target_format=target), temp_dir=out.parent)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=300)
    return validate_merge_result(out, files, stream_copied=cmd.stream_copied, language="en").is_valid


# ---- correct results are accepted --------------------------------------------------------- #

@pytest.mark.parametrize("rate", [4000, 8000, 11025, 16000, 22050])
@pytest.mark.parametrize("seconds", [2.04, 3.3])
def test_wav_to_raw_aac_at_low_rates_passes(tmp_path, rate, seconds):
    files = [tone(tmp_path / "a.wav", rate, 1, seconds), tone(tmp_path / "b.wav", rate, 2, seconds)]
    assert merge(files, tmp_path / "out.aac")


@pytest.mark.parametrize("rate", [8000, 11025, 16000])
@pytest.mark.parametrize("seconds", [2.04, 3.3])
def test_wav_to_wma_at_low_rates_passes(tmp_path, rate, seconds):
    files = [tone(tmp_path / "a.wav", rate, 1, seconds), tone(tmp_path / "b.wav", rate, 2, seconds)]
    assert merge(files, tmp_path / "out.wma")


@pytest.mark.parametrize("rate", [8000, 11025])
@pytest.mark.parametrize("target", ["auto", "wav", "mp3", "m4a"])
def test_a_list_of_low_rate_wma_files_passes(tmp_path, rate, target):
    files = [
        encode(tone(tmp_path / f"w{i}.wav", rate, 1 + i % 2, seconds), tmp_path / f"i{i}.wma", "wmav2")
        for i, seconds in enumerate((2.37, 3.11, 1.53))
    ]
    out = tmp_path / ("out.wma" if target == "auto" else f"out.{target}")
    assert merge(files, out, target)


def test_many_wma_files_at_8_khz_pass(tmp_path):
    """Mono and stereo, so each is decoded on its own and loses 64 ms, a little more than the
    60 ms counted before: 20 of them failed."""
    files = [
        encode(tone(tmp_path / f"w{i}.wav", 8000, 1 + i % 2, 0.7 + i / 50), tmp_path / f"i{i:02}.wma", "wmav2")
        for i in range(20)
    ]
    assert merge(files, tmp_path / "out.wav", "wav")


@pytest.mark.parametrize("rate", [1000, 4000])
def test_m4a_files_below_aac_rates_to_raw_aac_pass(tmp_path, rate):
    files = [
        encode(tone(tmp_path / f"w{i}.wav", rate, 1 + i % 2, seconds), tmp_path / f"i{i}.m4a", "aac")
        for i, seconds in enumerate((2.37, 3.11, 1.53))
    ]
    assert merge(files, tmp_path / "out.aac", "aac")


def test_long_raw_ac3_at_44_khz_is_measured_to_the_sample(tmp_path):
    src = tone(tmp_path / "a.wav", 44100, 1, 300.0)
    ac3 = encode(src, tmp_path / "a.ac3", "ac3")
    packets = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=duration", "-of", "csv=p=0", str(ac3)],
        check=True, capture_output=True, text=True, timeout=120,
    ).stdout.split()
    real = len(packets) * 1536 / 44100
    measured = probe_media_file(ac3).primary_audio.duration
    assert abs(measured - real) < 0.001, (measured, real)  # before: 0.066 s short


def test_merge_of_ten_minutes_to_raw_ac3_passes(tmp_path):
    files = [tone(tmp_path / "a.wav", 44100, 1, 300.0), tone(tmp_path / "b.wav", 44100, 2, 300.0)]
    assert merge(files, tmp_path / "out.ac3", "ac3")


@pytest.mark.parametrize("codec, ext", [("libvorbis", "ogg")])
@pytest.mark.parametrize("start, end", [(0.0, None), (1.0, 3.5)])
@pytest.mark.parametrize("fmt", ["original", "wav", "mp3", "m4a"])
def test_cuts_of_a_1_khz_lossy_file_pass(tmp_path, codec, ext, start, end, fmt):
    from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
    from stitchcut.services.ffmpeg_builder import build_cut_command

    source = encode(tone(tmp_path / "s.wav", 1000, 2, 6.6), tmp_path / f"s.{ext}", codec)
    meta = probe_media_file(source)
    out_fmt = AudioOutputFormat(fmt)
    out = tmp_path / (f"o.{ext}" if out_fmt is AudioOutputFormat.ORIGINAL else f"o.{fmt}")
    config = CutTaskConfig(
        source_path=source, time_range=TimeRange(start, end, is_to_end=end is None), output_path=out,
        cut_mode=CutMode.ORIGINAL if out_fmt is AudioOutputFormat.ORIGINAL else CutMode.AUDIO_EXTRACT,
        output_config=AudioOutputConfig(format=out_fmt),
    )
    cmd = build_cut_command(config, source_metadata=meta)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    result = validate_cut_result(out, source, start, expected_duration=cmd.expected_duration,
                                 stream_copied=cmd.stream_copied, language="en")
    assert result.is_valid, result.error_message


# ---- through the real tabs and queue ------------------------------------------------------ #

def test_raw_aac_first_through_the_merge_tab(tmp_path):
    set_application_language("en")
    first = encode(tone(tmp_path / "a.wav", 8000, 1, 2.37), tmp_path / "a.aac", "aac")
    done = merge_through_ui([first, tone(tmp_path / "b.wav", 8000, 2, 3.11)], tmp_path / "out")
    assert done.output.suffix == ".aac" and done.output.is_file()


def test_low_rate_wma_first_through_the_merge_tab(tmp_path):
    set_application_language("en")
    files = [encode(tone(tmp_path / f"w{i}.wav", 8000, 1, 1.0 + i / 3), tmp_path / f"i{i}.wma", "wmav2") for i in range(3)]
    done = merge_through_ui([*files, tone(tmp_path / "b.wav", 8000, 2, 2.0)], tmp_path / "out")
    assert done.output.suffix == ".wma" and done.output.is_file()


def test_copied_cut_of_an_8_khz_wma_through_the_cut_tab(tmp_path):
    set_application_language("en")
    source = encode(tone(tmp_path / "s.wav", 8000, 2, 6.6), tmp_path / "s.wma", "wmav2")
    view = open_in_cut_view(tmp_path, source)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:03.5")
    assert cut_now(view).is_file()


# ---- a result that lost a part is still rejected ------------------------------------------ #

@pytest.mark.parametrize("rate, ext, codec", [(8000, "aac", "aac"), (16000, "aac", "aac"), (8000, "wma", "wmav2"), (44100, "ac3", "ac3")])
def test_a_result_without_a_file_is_rejected(tmp_path, rate, ext, codec):
    a, b, c = (tone(tmp_path / f"{n}.wav", rate, 2, s) for n, s in (("a", 2.0), ("b", 2.0), ("c", 0.5)))
    out = tmp_path / f"out.{ext}"
    assert merge([a, b], out, ext)
    assert not validate_merged_file(out, [a, b, c], language="en").is_valid


@pytest.mark.parametrize("rate, ext", [(8000, "aac"), (16000, "aac"), (22050, "aac"), (8000, "wma"), (16000, "wma"), (44100, "ac3")])
def test_a_result_missing_a_quarter_second_is_rejected(tmp_path, rate, ext):
    """The second file reached the result without its last 0.25 s."""
    a, b = tone(tmp_path / "a.wav", rate, 2, 2.0), tone(tmp_path / "b.wav", rate, 2, 2.0)
    (tmp_path / "short").mkdir()
    shortened = tone(tmp_path / "short" / "b.wav", rate, 2, 1.75)
    out = tmp_path / f"out.{ext}"
    assert merge([a, shortened], out, ext)
    assert not validate_merged_file(out, [a, b], language="en").is_valid


def test_a_copied_merge_gets_no_room_for_an_encoder_frame(tmp_path):
    """Packets copied: nothing was encoded here, so the result is the sum of the inputs."""
    files = [encode(tone(tmp_path / f"w{i}.wav", 8000, 1, 2.0), tmp_path / f"i{i}.aac", "aac") for i in range(2)]
    out = tmp_path / "out.aac"
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out, target_format="auto"), temp_dir=tmp_path)
    assert cmd.stream_copied
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    assert validate_merged_file(out, files, language="en", stream_copied=True).is_valid
    # A copy that is longer by the frame an encoder would add is not a copy.
    longer = tmp_path / "longer.aac"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(out), "-af", "apad=pad_dur=0.3", "-c:a", "aac", str(longer)],
                   check=True, timeout=120)
    assert not validate_merged_file(longer, files, language="en", stream_copied=True).is_valid


# ---- the numbers -------------------------------------------------------------------------- #

def test_frame_sizes_follow_ffmpeg():
    from stitchcut.services.audio_validator import codec_frame_samples

    assert codec_frame_samples("aac", 8000) == 1024
    assert [codec_frame_samples("wmav2", r) for r in (4000, 16000, 22050, 32000, 44100)] == [512, 512, 1024, 2048, 2048]
    assert codec_frame_samples("wmav1", 32000) == 1024
    assert codec_frame_samples("mp3", 44100) == 1152 and codec_frame_samples("mp3", 16000) == 576
    assert codec_frame_samples("ac3", 48000) == 1536
    assert codec_frame_samples("pcm_s16le", 44100) == 0


def test_tolerance_at_44_khz_is_what_it_was(tmp_path):
    files = [encode(tone(tmp_path / f"w{i}.wav", 44100, 2, 1.0), tmp_path / f"i{i}.mp3", "libmp3lame") for i in range(3)]
    files.append(tone(tmp_path / "x.wav", 44100, 2, 1.0))
    assert merge_duration_tolerance([probe_media_file(p) for p in files]) == pytest.approx(0.05 + 3 * 0.06 + 0.005)
