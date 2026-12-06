"""A WMA made by FFmpeg keeps the start of its sound (decision D3), measured with clicks at known samples.

FFmpeg's WMA decoder leaves out the first two frames of a file, as Microsoft's encoder puts two
frames of delay in front of the sound.  FFmpeg's own encoder puts a frame less three samples
there, so a WMA it made (also a WMA result of this program) lost the first frame of its sound
when FFmpeg read it: clicks at samples 500 and 1500 vanished, the rest came 2051 samples early
(46 ms at 44.1 kHz); in a merge of files decoded on their own also in the middle of the result.
The file itself is whole: the Windows decoder plays every click.

Now such a file (metadata "Lavf...") is read with every frame and the measured delay is cut, in
merges and in cuts, to the sample.  A WMA by Microsoft is left alone.  A WMA whose metadata says
neither gets a sentence in the plan.  Copied packets stay as they are: a copied cut begins on a
packet, within a frame of the range for a WMA made by FFmpeg (sought its encoder delay earlier),
up to a packet late for any other WMA.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import subprocess
import sys
import wave

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MergeTaskConfig,
    TimeRange,
    ffmpeg_wma_delay,
    wma_frame_samples,
)
from stitchcut.i18n.catalog import set_application_language
import stitchcut.services.ffmpeg_builder as builder
from stitchcut.services.conversion_plan import unknown_wma_note
from stitchcut.services.audio_validator import cut_packet_lead, validate_cut_result
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import merge_through_ui
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

RATE = 44100
CLICKS_A = (500, 1500, 22050, 44100, 57330)
CLICKS_B = (700, 2000, 30000, 70000)


def clicks_wav(path: Path, clicks, channels: int = 2, rate: int = RATE, seconds: float = 2.0) -> Path:
    n = int(rate * seconds)
    s = array("h", [0] * (n * channels))
    for k in clicks:
        for j in range(8):
            for c in range(channels):
                s[(k + j) * channels + c] = 20000 if j % 2 == 0 else -20000
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(s.tobytes())
    return path


def ffmpeg_wma(path: Path, clicks, channels: int = 2, rate: int = RATE, extra: tuple[str, ...] = ()) -> Path:
    src = clicks_wav(path.with_suffix(".src.wav"), clicks, channels, rate)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-c:a", "wmav2", *extra, str(path)], check=True, timeout=60)
    return path


def found(path: Path, *decoder_options: str) -> list[int]:
    """Click positions at 44.1 kHz (a file at another rate is converted by its own rate)."""
    rate = probe_media_file(path).primary_audio.sample_rate
    raw = subprocess.run([FFMPEG, "-v", "error", *decoder_options, "-i", str(path), "-f", "s16le", "-ac", "1", "-"],
                         check=True, capture_output=True, timeout=60).stdout
    a = array("h")
    a.frombytes(raw)
    out, i = [], 0
    while i < len(a):
        if abs(a[i]) > 6000:
            out.append(round(i * RATE / rate))
            i += 200
        else:
            i += 1
    return out


def near(got, want, slack=3) -> bool:
    return len(got) == len(want) and all(abs(g - w) <= slack for g, w in zip(got, want))


def run(cmd) -> None:
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)


# ---- what FFmpeg does, and the delay the program cuts ------------------------------------ #

@pytest.mark.parametrize("rate", [8000, 16000, 22050, 32000, 44100, 48000])
@pytest.mark.parametrize("channels", [1, 2])
def test_the_measured_encoder_delay_of_this_ffmpeg(tmp_path, rate, channels):
    """Fails when a new FFmpeg changes the delay of its WMA encoder: the cut amount must follow."""
    wma = ffmpeg_wma(tmp_path / "a.wma", (500, 3000), channels, rate)
    meta = probe_media_file(wma)
    frame = wma_frame_samples("wmav2", rate)
    assert meta.wma_maker == "ffmpeg" and ffmpeg_wma_delay(meta) == frame - 3
    every_frame = found(wma, "-flags2", "+skip_manual")
    assert abs(every_frame[0] * rate / RATE - (500 + frame - 3)) <= 2, every_frame
    # Read as FFmpeg reads it by itself, the click at 500 is gone.
    assert round(found(wma)[0] * rate / RATE) == 3000 - (frame + 3) or len(found(wma)) == 1


# ---- merges ------------------------------------------------------------------------------- #

def _expect_merge(result: list[int]) -> None:
    """A exactly; B whole, after A's last frame (the encoder filled it, as the Windows decoder plays)."""
    assert near(result[:5], CLICKS_A), result
    tail = result[5] - (2 * RATE + CLICKS_B[0])
    assert 0 <= tail <= 2048, result
    assert near(result[5:], [2 * RATE + tail + c for c in CLICKS_B]), result


@pytest.mark.parametrize(("second_channels", "target"), [(2, "wav"), (1, "wav"), (1, "flac"), (2, "mp3")])
def test_a_merge_keeps_every_click_of_both_files(tmp_path, second_channels, target):
    a = ffmpeg_wma(tmp_path / "a.wma", CLICKS_A, 2)
    b = ffmpeg_wma(tmp_path / "b.wma", CLICKS_B, second_channels)
    out = tmp_path / f"out.{target}"
    cmd = build_merge_command(MergeTaskConfig(input_paths=(a, b), output_path=out, target_format=target), temp_dir=tmp_path)
    assert not cmd.stream_copied and "+skip_manual" in cmd.args
    run(cmd)
    result = found(out)
    if target == "mp3":  # MP3 keeps its own delay out (LAME header); a click or two samples later
        result = [r - 1 for r in result]
    _expect_merge(result)


def test_a_wma_with_a_wav_keeps_the_start(tmp_path):
    a = ffmpeg_wma(tmp_path / "a.wma", CLICKS_A, 2)
    b = clicks_wav(tmp_path / "b.wav", CLICKS_B, 2)
    out = tmp_path / "out.wav"
    run(build_merge_command(MergeTaskConfig(input_paths=(a, b), output_path=out, target_format="wav"), temp_dir=tmp_path))
    _expect_merge(found(out))


def test_through_the_merge_tab(tmp_path):
    set_application_language("en")
    a = ffmpeg_wma(tmp_path / "a.wma", CLICKS_A, 2)
    b = ffmpeg_wma(tmp_path / "b.wma", CLICKS_B, 1)
    done = merge_through_ui([a, b], tmp_path / "out", "wav")
    _expect_merge(found(done.output))


def test_a_copy_of_two_wma_files_read_back_by_the_program_has_every_click(tmp_path):
    """Packets copied (the result is a copy); then the program cuts the whole result to WAV."""
    a = ffmpeg_wma(tmp_path / "a.wma", CLICKS_A, 2)
    b = ffmpeg_wma(tmp_path / "b.wma", CLICKS_B, 2)
    copy = tmp_path / "copy.wma"
    cmd = build_merge_command(MergeTaskConfig(input_paths=(a, b), output_path=copy, target_format="auto"), temp_dir=tmp_path)
    assert cmd.stream_copied
    run(cmd)
    whole = tmp_path / "whole.wav"
    cut = CutTaskConfig(source_path=copy, time_range=TimeRange(0.0, None, is_to_end=True), output_path=whole, cut_mode=CutMode.AUDIO_EXTRACT,
                        output_config=AudioOutputConfig(format=AudioOutputFormat.WAV))
    run(build_cut_command(cut, source_metadata=probe_media_file(copy)))
    _expect_merge(found(whole))


def test_a_long_merge_of_such_files_asks_for_smaller_groups(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "_MAX_COMMAND_LINE", 50)
    files = (ffmpeg_wma(tmp_path / "a.wma", CLICKS_A, 2), ffmpeg_wma(tmp_path / "b.wma", CLICKS_B, 1))
    with pytest.raises(ValueError, match="FFmpeg"):
        build_merge_command(MergeTaskConfig(input_paths=files, output_path=tmp_path / "o.wav", target_format="wav"), temp_dir=tmp_path)


# ---- cuts --------------------------------------------------------------------------------- #

@pytest.mark.parametrize(("fmt", "slack"), [(AudioOutputFormat.WAV, 1), (AudioOutputFormat.FLAC, 1), (AudioOutputFormat.MP3, 3)])
def test_a_cut_from_one_second_starts_at_one_second_of_the_source(tmp_path, fmt, slack):
    """Before, the cut started 1089 samples (25 ms) early and the first frame of the file was gone."""
    a = ffmpeg_wma(tmp_path / "a.wma", CLICKS_A, 2)
    out = tmp_path / f"cut.{fmt.value}"
    cut = CutTaskConfig(source_path=a, time_range=TimeRange(1.0, 1.8), output_path=out, cut_mode=CutMode.AUDIO_EXTRACT,
                        output_config=AudioOutputConfig(format=fmt))
    run(build_cut_command(cut, source_metadata=probe_media_file(a)))
    assert near(found(out), [0, 13230], slack), found(out)


def test_a_cut_of_the_start_keeps_the_first_frame(tmp_path):
    a = ffmpeg_wma(tmp_path / "a.wma", CLICKS_A, 2)
    out = tmp_path / "start.wav"
    cut = CutTaskConfig(source_path=a, time_range=TimeRange(0.0, 0.6), output_path=out, cut_mode=CutMode.AUDIO_EXTRACT,
                        output_config=AudioOutputConfig(format=AudioOutputFormat.WAV))
    run(build_cut_command(cut, source_metadata=probe_media_file(a)))
    assert near(found(out), [500, 1500, 22050], 1), found(out)


def test_through_the_cut_tab(tmp_path):
    set_application_language("en")
    a = ffmpeg_wma(tmp_path / "a.wma", CLICKS_A, 2)
    view = open_in_cut_view(tmp_path, a)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:01.800")
    view.chk_fmt_original.setChecked(False)
    view.chk_fmt_wav.setChecked(True)
    assert near(found(cut_now(view)), [0, 13230], 1)


# A copied cut, measured against the exact samples of the PCM (a decoded FFmpeg WMA is shifted by a
# frame, so it is no reference).  The source: a quiet tone and, at second t + 0.25, a pulse
# 10 + 5 t samples wide, so the first pulse of a cut says where in the source it begins.
MARKED_SECONDS = 20


def marked_wav(path: Path, rate: int) -> Path:
    s = array("h", (int(1600 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(rate * MARKED_SECONDS)))
    for t in range(MARKED_SECONDS):
        at = int((t + 0.25) * rate)
        for k in range(at, at + 10 + 5 * t):
            s[k] = 29000
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(s.tobytes())
    return path


def marked_wma(path: Path, rate: int, *extra: str) -> Path:
    src = marked_wav(path.with_suffix(".src.wav"), rate)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-c:a", "wmav2", *extra, str(path)], check=True, timeout=60)
    return path


def _samples(path: Path, rate: int, *options: str) -> array:
    raw = subprocess.run([FFMPEG, "-v", "error", *options, "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", str(rate), "-"],
                         check=True, capture_output=True, timeout=60).stdout
    a = array("h")
    a.frombytes(raw)
    return a


def _first_pulse(a: array, after: int = 0) -> tuple[int, int]:
    for i in range(after, len(a)):
        if a[i] > 14000:
            j = i
            while j < len(a) and a[j] > 14000:
                j += 1
            return i, j - i
    raise AssertionError("no pulse")


def copied_cut_offsets_ms(source: Path, start: float, tmp_path: Path) -> tuple[dict[str, float], object]:
    """Where the program's copied cut from ``start`` begins, in ms against the range (> 0: early).

    "FFmpeg": FFmpeg's decoder, as players based on FFmpeg hear the cut (it leaves out the first two
    frames of the cut).  "every frame": -flags2 +skip_manual less the lead it shows on the whole
    source; measured equal to the Windows decoder (Media Foundation) on these cuts, which plays a
    whole FFmpeg WMA exactly in time.
    """
    meta = probe_media_file(source)
    rate = meta.primary_audio.sample_rate
    out = tmp_path / f"copy_{start}.wma"
    cut = CutTaskConfig(source_path=source, time_range=TimeRange(start, start + 2.0), output_path=out, cut_mode=CutMode.ORIGINAL,
                        output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL))
    cmd = build_cut_command(cut, source_metadata=meta)
    assert cmd.stream_copied and "+skip_manual" not in cmd.args
    run(cmd)
    offsets = {}
    for name, options in (("FFmpeg", ()), ("every frame", ("-flags2", "+skip_manual"))):
        lead = _first_pulse(_samples(source, rate, *options), int(1.0 * rate))[0] - int(1.25 * rate) if options else 0
        position, width = _first_pulse(_samples(out, rate, *options))
        second = (width - 10) // 5
        offsets[name] = ((position - lead) - (second + 0.25 - start) * rate) / rate * 1000
    return offsets, cmd


@pytest.mark.parametrize("start", [1.0, 3.0, 7.7, 15.0])
@pytest.mark.parametrize("rate", [44100, 48000])
def test_a_copied_cut_starts_within_a_frame_for_every_decoder(tmp_path, rate, start):
    """"Original" copies whole packets: the cut begins within one frame of the range, early or late.

    Measured with FFmpeg 9.0.2: players based on FFmpeg 9-47 ms late, Windows 0-37 ms early.  Before
    (packets from the seek point kept): FFmpeg up to 109 ms early, Windows up to 152 ms early; with
    the packets before the range dropped but without the move by the encoder delay: FFmpeg 47-72 ms late.
    """
    source = marked_wma(tmp_path / "a.wma", rate)
    frame_ms = wma_frame_samples("wmav2", rate) / rate * 1000
    offsets, _ = copied_cut_offsets_ms(source, start, tmp_path)
    assert all(abs(v) <= frame_ms + 1 for v in offsets.values()), offsets


@pytest.mark.parametrize("start", [1.0, 3.0, 7.7, 15.0])
def test_a_copied_cut_of_a_wma_without_maker_starts_after_the_range_by_at_most_a_packet(tmp_path, start):
    """A WMA whose metadata names no maker is not moved by a delay: its cut begins late, never early.

    Measured with FFmpeg 9.0.2 at 44.1 kHz (an FFmpeg WMA without metadata): FFmpeg 47-68 ms late,
    Windows 0-22 ms late; the check passes it.
    """
    source = marked_wma(tmp_path / "bare.wma", RATE, "-map_metadata", "-1", "-fflags", "+bitexact")
    assert probe_media_file(source).wma_maker is None
    offsets, cmd = copied_cut_offsets_ms(source, start, tmp_path)
    assert all(-2 * 46.5 - 1 <= v <= 1 for v in offsets.values()), offsets
    verdict = validate_cut_result(cmd.temp_output_path, source, start, expected_duration=2.0, stream_copied=True, language="en")
    assert verdict.is_valid, verdict.error_message


# ---- who made the file -------------------------------------------------------------------- #

@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_wma_that_does_not_say_who_made_it_gets_a_sentence(tmp_path, language):
    set_application_language(language)
    bare = ffmpeg_wma(tmp_path / "bez_opisu.wma", CLICKS_A, 2, extra=("-map_metadata", "-1", "-fflags", "+bitexact"))
    meta = probe_media_file(bare)
    assert meta.wma_maker is None and ffmpeg_wma_delay(meta) == 0
    note = unknown_wma_note([meta], language)
    assert "bez_opisu.wma" in note and "FFmpeg" in note and "47 ms" in note, note
    merge = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    merge.set_files([bare, clicks_wav(tmp_path / "b.wav", CLICKS_B)])
    wait_for_merge_files(merge)
    assert note in merge.lbl_compatibility.text(), merge.lbl_compatibility.text()
    cut = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg2"))
    (tmp_path / "out").mkdir()
    cut.txt_output_dir.setText(str(tmp_path / "out"))
    cut.set_source(bare)
    wait_for_cut_source(cut)
    assert note in cut.lbl_range_validation.text(), cut.lbl_range_validation.text()


def test_a_wma_by_ffmpeg_gets_no_sentence(tmp_path):
    assert unknown_wma_note([probe_media_file(ffmpeg_wma(tmp_path / "a.wma", CLICKS_A))], "en") == ""


_MEDIA_FOUNDATION = r"""
param([string]$Source, [string]$Target)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Transcoding.MediaTranscoder, Windows.Media.Transcoding, ContentType = WindowsRuntime]
$null = [Windows.Media.MediaProperties.MediaEncodingProfile, Windows.Media.MediaProperties, ContentType = WindowsRuntime]
$op = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$act = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncActionWithProgress`1' })[0]
function Await($o, [Type]$t) { $k = $op.MakeGenericMethod($t).Invoke($null, @($o)); $k.Wait() | Out-Null; $k.Result }
$src = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Source)) ([Windows.Storage.StorageFile])
$dir = Await ([Windows.Storage.StorageFolder]::GetFolderFromPathAsync((Split-Path $Target))) ([Windows.Storage.StorageFolder])
$dst = Await ($dir.CreateFileAsync((Split-Path $Target -Leaf), [Windows.Storage.CreationCollisionOption]::ReplaceExisting)) ([Windows.Storage.StorageFile])
$p = [Windows.Media.MediaProperties.MediaEncodingProfile]::CreateWma([Windows.Media.MediaProperties.AudioEncodingQuality]::Medium)
$p.Audio.Subtype = [Windows.Media.MediaProperties.MediaEncodingSubtypes]::Wma8
$r = Await ((New-Object Windows.Media.Transcoding.MediaTranscoder).PrepareFileTranscodeAsync($src, $dst, $p)) ([Windows.Media.Transcoding.PrepareTranscodeResult])
if (-not $r.CanTranscode) { exit 3 }
$k = $act.MakeGenericMethod([double]).Invoke($null, @($r.TranscodeAsync())); $k.Wait() | Out-Null
"""


def _microsoft_wma(tmp_path: Path) -> Path:
    """A WMA v2 by Microsoft's encoder (Windows Media Foundation)."""
    if sys.platform != "win32" or shutil.which("powershell.exe") is None:
        pytest.skip("needs Windows Media Foundation")
    script = tmp_path / "mf.ps1"
    script.write_text(_MEDIA_FOUNDATION, encoding="utf-8")
    src = clicks_wav(tmp_path / "ms.src.wav", CLICKS_A, 2)
    out = tmp_path / "ms.wma"
    proc = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                           "-Source", str(src), "-Target", str(out)], capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not out.is_file():
        pytest.skip(f"Media Foundation could not encode WMA: {proc.stderr[-200:]}")
    return out


def test_a_wma_by_microsoft_is_left_alone_and_keeps_every_click(tmp_path):
    ms = _microsoft_wma(tmp_path)
    meta = probe_media_file(ms)
    assert (meta.primary_audio.codec_name, meta.wma_maker, ffmpeg_wma_delay(meta)) == ("wmav2", "microsoft", 0)
    assert unknown_wma_note([meta], "en") == ""
    out = tmp_path / "ms.wav"
    cut = CutTaskConfig(source_path=ms, time_range=TimeRange(0.0, None, is_to_end=True), output_path=out, cut_mode=CutMode.AUDIO_EXTRACT,
                        output_config=AudioOutputConfig(format=AudioOutputFormat.WAV))
    cmd = build_cut_command(cut, source_metadata=meta)
    assert "+skip_manual" not in cmd.args
    run(cmd)
    assert near(found(out), CLICKS_A, 2), found(out)


def _microsoft_marked_wma(tmp_path: Path) -> Path:
    """The marked source of the copied-cut tests, encoded by Windows Media Foundation."""
    if sys.platform != "win32" or shutil.which("powershell.exe") is None:
        pytest.skip("needs Windows Media Foundation")
    script = tmp_path / "mf.ps1"
    script.write_text(_MEDIA_FOUNDATION, encoding="utf-8")
    src = marked_wav(tmp_path / "ms_marked.src.wav", RATE)
    out = tmp_path / "ms_marked.wma"
    proc = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                           "-Source", str(src), "-Target", str(out)], capture_output=True, text=True, timeout=180)
    if proc.returncode != 0 or not out.is_file():
        pytest.skip(f"Media Foundation could not encode WMA: {proc.stderr[-200:]}")
    return out


@pytest.mark.parametrize("start", [1.0, 3.0, 7.7, 15.0])
def test_a_copied_cut_of_a_microsoft_wma_starts_late_by_at_most_a_packet(tmp_path, start):
    """FFmpeg reads a WMA by Media Foundation in packets of about 0.37 s: a copied cut can begin only
    on such a packet.  It begins after the range start, never before, and passes the check.

    Measured with FFmpeg 9.0.2 at 44.1 kHz: FFmpeg 148-390 ms late, every frame 55-297 ms late.  Before (packets from
    the seek point kept): up to 223 ms early, and at two of these starts 0.6 s too long for the check.
    """
    source = _microsoft_marked_wma(tmp_path)
    meta = probe_media_file(source)
    assert meta.wma_maker == "microsoft" and cut_packet_lead(meta) == 0.0
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=duration_time",
                          "-of", "csv=p=0", str(source)], capture_output=True, text=True, check=True, timeout=60).stdout
    packet_ms = max(float(x) for x in out.split() if x.strip()) * 1000
    frame_ms = wma_frame_samples("wmav2", meta.primary_audio.sample_rate) / meta.primary_audio.sample_rate * 1000
    offsets, cmd = copied_cut_offsets_ms(source, start, tmp_path)
    assert all(-(packet_ms + frame_ms) - 1 <= v <= 1 for v in offsets.values()), (offsets, packet_ms)
    verdict = validate_cut_result(cmd.temp_output_path, source, start, expected_duration=2.0, stream_copied=True, language="en")
    assert verdict.is_valid, verdict.error_message


def test_only_a_wma_made_by_ffmpeg_gets_a_lead_in_the_check_of_a_copied_cut(tmp_path):
    """The check of a copied cut allows sound before the range up to the first packet; only a WMA made
    by FFmpeg adds its encoder delay (its cut is sought that much earlier).  Every other file: 0."""
    for rate in (44100, 48000):
        meta = probe_media_file(marked_wma(tmp_path / f"f{rate}.wma", rate))
        assert meta.wma_maker == "ffmpeg"
        assert cut_packet_lead(meta) == pytest.approx((wma_frame_samples("wmav2", rate) - 3) / rate)
    bare = marked_wma(tmp_path / "bare.wma", RATE, "-map_metadata", "-1", "-fflags", "+bitexact")
    assert cut_packet_lead(probe_media_file(bare)) == 0.0
    wav = clicks_wav(tmp_path / "w.wav", CLICKS_A)
    for ext, codec in ((".mp3", "libmp3lame"), (".ogg", "libvorbis"), (".opus", "libopus"), (".m4a", "aac"),
                       (".ac3", "ac3"), (".flac", "flac"), (".wav", "pcm_s16le")):
        other = tmp_path / f"other{ext}"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(wav), "-c:a", codec, str(other)], check=True, timeout=60)
        assert cut_packet_lead(probe_media_file(other)) == 0.0, ext
