"""A copied cut ("Original") holds no sound from before its range.

A copied cut of OGG Vorbis, Opus or WMA kept the packets FFmpeg read from its seek point: Vorbis
and Opus up to about 1 s before the range, with negative times; WMA up to about 150 ms, shifted
by ASF to start at zero.  The length in the container was right, but every program based on
FFmpeg played that sound, and the check of the result let it through.  Now FFmpeg drops those
packets (the cut starts up to one packet late; a WMA made by FFmpeg is sought its encoder delay
earlier, see tests/merge/test_wma_keeps_its_start.py), and the check rejects a copied cut whose
first packet starts before the range by more than its own length.

The source has a quiet tone and, at second t + 0.25, a pulse 10 + 5 t samples wide, so the first
pulse in a result says where in the source the result begins.  Real FFmpeg, the real Cut tab and
queue; the other lossy formats are measured the same way and stay within a frame.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.models import TaskStatus
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services.content_check import _packets_with_times
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import pump_until, wait_for_cut_source

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe")

RATE = 48000
SECONDS = 20
STARTS = (0.5, 1.0, 3.0, 7.7, 15.0)

# name: (FFmpeg arguments, extension, samples in one frame at 48 kHz)
CODECS = {
    "vorbis": (["-c:a", "libvorbis", "-q:a", "6"], ".ogg", 2048),  # long block
    "opus": (["-c:a", "libopus", "-b:a", "128k"], ".opus", 960),
    "mp3": (["-c:a", "libmp3lame", "-b:a", "192k"], ".mp3", 1152),
    "aac": (["-c:a", "aac", "-b:a", "192k"], ".m4a", 1024),
    "alac": (["-c:a", "alac"], ".m4a", 4096),
    "ac3": (["-c:a", "ac3"], ".ac3", 1536),
    "wma": (["-c:a", "wmav2"], ".wma", 2048),
}


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("copied_cut_sources")
    samples = array("f", (0.05 * math.sin(2 * math.pi * 440 * i / RATE) for i in range(RATE * SECONDS)))
    for t in range(SECONDS):
        at = int((t + 0.25) * RATE)
        for k in range(at, at + 10 + 5 * t):
            samples[k] = 0.9
    raw = folder / "source.f32"
    raw.write_bytes(samples.tobytes())
    made = {}
    for name, (args, ext, _) in CODECS.items():
        path = folder / f"{name}{ext}"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", str(raw), *args, str(path)],
                       check=True, timeout=120)
        made[name] = path
    return made


def _decode(path: Path, *options: str) -> array:
    data = subprocess.run([FFMPEG, "-v", "error", *options, "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(RATE), "-"],
                          capture_output=True, check=True, timeout=120).stdout
    decoded = array("f")
    decoded.frombytes(data)
    return decoded


def _first_pulse(decoded: array, after: int = 0) -> tuple[int, int]:
    """Position and width of the first pulse at or after sample ``after``."""
    for i in range(after, len(decoded)):
        if decoded[i] > 0.45:
            j = i
            while j < len(decoded) and decoded[j] > 0.45:
                j += 1
            return i, j - i
    raise AssertionError("no pulse in the result")


def _start_in_source_ms(result: Path, source_decoded: array, start: float) -> float:
    """Where the result begins in the decoded source, minus the start of the range, in ms.

    > 0: the result holds sound from before the range; < 0: it begins late.
    """
    position, width = _first_pulse(_decode(result))
    second = (width - 10) // 5
    in_source, _ = _first_pulse(source_decoded, int((second + 0.25) * RATE) - RATE // 10)
    return (start * RATE - (in_source - position)) / RATE * 1000


def _cut_original(tmp_path: Path, source: Path, start: float) -> tuple[Path, TaskStatus]:
    """The Cut tab: source, a 2 s range, only "Original", "Cut Now"."""
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(source)
    wait_for_cut_source(view)
    out = tmp_path / "out"
    view.txt_output_dir.setText(str(out))
    view.txt_start_time.setText(f"00:00:{start:06.3f}")
    view.txt_end_time.setText(f"00:00:{start + 2.0:06.3f}")
    view.chk_fmt_original.setChecked(True)
    for name in ("wav", "flac", "mp3", "m4a", "opus", "ogg"):
        getattr(view, f"chk_fmt_{name}").setChecked(False)
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()
    view.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and not view._batch_active(), 120)
    task = qm.get_tasks()[-1]
    return task.output_path, task.status


@pytest.mark.parametrize("start", STARTS)
@pytest.mark.parametrize("codec", ["vorbis", "opus"])
def test_a_copied_cut_has_no_sound_from_before_the_range(tmp_path, sources, codec, start):
    result, status = _cut_original(tmp_path, sources[codec], start)
    assert status is TaskStatus.COMPLETED
    assert result.suffix == sources[codec].suffix

    packets = _packets_with_times(result)
    before = [p for p in packets if p[1] + p[2] <= 0]
    assert not before, f"{len(before)} packets with negative times: {before[:3]}"

    frame_ms = CODECS[codec][2] / RATE * 1000
    offset = _start_in_source_ms(result, _decode(sources[codec]), start)
    # Measured with FFmpeg 9.0.2: Vorbis begins 21-35 ms late, Opus 20 ms (one packet);
    # before the fix: up to 1000 ms early.
    assert -frame_ms - 1 <= offset <= 1, f"{codec} from {start} s begins {offset:+.1f} ms from the range"


def _exact_offsets_ms(result: Path, source: Path, start: float) -> dict[str, float]:
    """Where a WMA cut begins against the exact samples of the PCM, as two kinds of player read it.

    A decoded WMA is no reference: FFmpeg's decoder shifts a whole FFmpeg-made file by a frame.
    "FFmpeg": its decoder as players based on FFmpeg hear the cut; "every frame": -flags2
    +skip_manual less the lead it shows on the whole source, measured equal to the Windows decoder.
    """
    offsets = {}
    for name, options in (("FFmpeg", ()), ("every frame", ("-flags2", "+skip_manual"))):
        whole = _decode(source, *options)
        lead = _first_pulse(whole, int(1.0 * RATE))[0] - int(1.25 * RATE) if options else 0
        position, width = _first_pulse(_decode(result, *options))
        second = (width - 10) // 5
        offsets[name] = ((position - lead) - (second + 0.25 - start) * RATE) / RATE * 1000
    return offsets


@pytest.mark.parametrize("start", STARTS)
def test_a_copied_wma_cut_begins_within_a_frame_for_every_player(tmp_path, sources, start):
    result, status = _cut_original(tmp_path, sources["wma"], start)
    assert status is TaskStatus.COMPLETED
    frame_ms = CODECS["wma"][2] / RATE * 1000
    offsets = _exact_offsets_ms(result, sources["wma"], start)
    # Measured with FFmpeg 9.0.2 at 48 kHz: FFmpeg 19-29 ms late, Windows 13-24 ms early;
    # before: up to 109 ms (FFmpeg) and 152 ms (Windows) early.
    assert all(abs(v) <= frame_ms + 1 for v in offsets.values()), f"WMA from {start} s: {offsets}"


@pytest.mark.parametrize("start", [1.0, 7.7])
def test_a_copied_opus_cut_begins_without_a_click(tmp_path, sources, start):
    """Opus decodes the first packets of the cut without the 80 ms it would normally read before them."""
    result, status = _cut_original(tmp_path, sources["opus"], start)
    assert status is TaskStatus.COMPLETED
    cut = _decode(result)
    source = _decode(sources["opus"])
    position, width = _first_pulse(cut)
    in_source, _ = _first_pulse(source, int(((width - 10) // 5 + 0.25) * RATE) - RATE // 10)
    shift = in_source - position
    first = [abs(cut[k] - source[k + shift]) for k in range(0, int(0.08 * RATE))]
    # The source tone is 0.05 of full scale: a click or a gap would differ by about that or more.
    assert max(first) < 0.03, f"largest difference in the first 80 ms: {max(first):.4f}"
    assert len(cut) >= (2.0 - 0.021) * RATE


# Starts at which FFmpeg 9.0.2 kept the most before the range: Vorbis 622 ms, Opus 707 ms, WMA 152 ms.
@pytest.mark.parametrize(("codec", "start"), [("vorbis", 7.7), ("opus", 7.7), ("wma", 15.0)])
def test_the_check_rejects_a_copied_cut_with_sound_from_before_the_range(tmp_path, sources, codec, start):
    """The cut made as before the fix (packets before the range kept) does not pass the check."""
    source = sources[codec]
    bad = tmp_path / f"bad{source.suffix}"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", f"{start:.6f}", "-t", "2.000000", "-i", str(source), "-map", "0", "-c", "copy", str(bad)],
                   check=True, timeout=120)
    assert _start_in_source_ms(bad, _decode(source), start) > 100, "FFmpeg no longer keeps the packets: the test needs another bad cut"

    verdict = validate_cut_result(bad, source, start, expected_duration=2.0, stream_copied=True, language="en")
    assert not verdict.is_valid
    assert "does not match" in (verdict.user_message or "")


@pytest.mark.parametrize("start", [1.0, 7.7, 15.0])
@pytest.mark.parametrize("codec", ["mp3", "aac", "alac", "ac3"])
def test_other_copied_cuts_stay_within_their_frame(tmp_path, sources, codec, start):
    result, status = _cut_original(tmp_path, sources[codec], start)
    assert status is TaskStatus.COMPLETED
    frame_ms = CODECS[codec][2] / RATE * 1000
    offset = _start_in_source_ms(result, _decode(sources[codec]), start)
    assert abs(offset) <= frame_ms + 1, f"{codec} from {start} s begins {offset:+.1f} ms from the range"
