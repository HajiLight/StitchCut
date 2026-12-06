"""Merging files with different parameters must keep the sound of every file.

The ``concat`` filter needs one format on all its inputs.  When nothing prepares them,
FFmpeg converts everything to the format of the *first* file, so a stereo file after a
mono file loses its stereo, a 48 kHz file after a 44.1 kHz file loses its top band and a
24-bit file after a 16-bit file is rounded to 16 bits.  Length and stream parameters of
the result are then still correct, so these tests measure the content: every fragment,
every channel, with real FFmpeg, mostly through the real MergeView and queue.

Mono inside a stereo result follows FFmpeg's standard behaviour, so the
mono fragment has the same sound on both channels, 3 dB below its source level.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
import itertools
import math
from pathlib import Path
import shutil
import subprocess

from PySide6.QtWidgets import QMessageBox
import pytest

from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import pump_until, wait_for_merge_files

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

AMP = 0.125  # sine peak: RMS 2896 in 16-bit units
QUIET_AMP = 10 ** (-105 / 20)  # -105 dB: below the smallest step of 16-bit audio
MARGIN_SEC = 0.05  # ignored at each edge of a fragment (resampler and codec edges)
LOSSLESS_TOL = 0.01
LOSSY_TOL = 0.10
SILENCE_16BIT_UNITS = 1.0


def _ffmpeg(args: list[str]) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", *args], check=True, timeout=120)


def _sine(freq: float, amp: float = AMP) -> str:
    return f"{amp}*sin(2*PI*{freq}*t)"


def make_audio(
    path: Path,
    channels: list[str],
    rate: int = 44100,
    layout: str = "mono",
    codec: str = "pcm_s16le",
    seconds: float = 1.0,
) -> Path:
    """Writes a real file whose channels hold exactly the given FFmpeg expressions."""
    exprs = "|".join(channels)
    _ffmpeg(["-f", "lavfi", "-i", f"aevalsrc={exprs}:s={rate}:c={layout}:d={seconds}", "-c:a", codec, str(path)])
    return path


def mono(path: Path, freq: float = 440.0, **kw) -> Path:
    return make_audio(path, [_sine(freq)], layout="mono", **kw)


def stereo_left(path: Path, freq: float = 1000.0, **kw) -> Path:
    """Stereo with sound in the left channel only: any mixdown is visible at once."""
    return make_audio(path, [_sine(freq), "0"], layout="stereo", **kw)


def surround_back_left(path: Path, freq: float = 1000.0, **kw) -> Path:
    return make_audio(path, ["0", "0", "0", "0", _sine(freq), "0"], layout="5.1", **kw)


def video_without_audio(path: Path, seconds: float = 0.5) -> Path:
    _ffmpeg([
        "-f", "lavfi", "-i", f"testsrc=size=64x64:rate=10:duration={seconds}",
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
    ])
    return path


@dataclass(frozen=True)
class Decoded:
    samples: array
    channels: int
    rate: int
    codec: str

    @property
    def frames(self) -> int:
        return len(self.samples) // self.channels

    def channel(self, ch: int, start_sec: float = 0.0, end_sec: float | None = None) -> array:
        first = int(round(start_sec * self.rate))
        last = self.frames if end_sec is None else min(self.frames, int(round(end_sec * self.rate)))
        return self.samples[first * self.channels + ch : last * self.channels : self.channels]


def decode(path: Path) -> Decoded:
    """Decodes the first audio stream to 32-bit integers, unchanged channel by channel."""
    probe = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=channels,sample_rate,codec_name", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout.strip().split(",")
    codec, rate, channels = probe[0], int(probe[1]), int(probe[2])
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "s32le", "-c:a", "pcm_s32le", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout
    samples = array("i")
    samples.frombytes(raw[: len(raw) - len(raw) % 4])
    return Decoded(samples, channels, rate, codec)


def rms_16bit(values: array) -> float:
    """RMS expressed in 16-bit units (a -105 dB signal gives a value below 1)."""
    if not values:
        return 0.0
    return math.sqrt(sum(v * v for v in values) / len(values)) / 65536.0


def tone_16bit(values: array, freq: float, rate: int) -> float:
    """Amplitude of one frequency, in 16-bit units (Goertzel)."""
    if not values:
        return 0.0
    coeff = 2.0 * math.cos(2.0 * math.pi * freq / rate)
    s1 = s2 = 0.0
    for v in values:
        s1, s2 = v + coeff * s1 - s2, s1
    power = s1 * s1 + s2 * s2 - coeff * s1 * s2
    return 2.0 * math.sqrt(max(power, 0.0)) / len(values) / 65536.0


def fragment_rms(dec: Decoded, start_sec: float, end_sec: float, margin: float = MARGIN_SEC) -> list[float]:
    return [rms_16bit(dec.channel(ch, start_sec + margin, end_sec - margin)) for ch in range(dec.channels)]


def fragment_tone(dec: Decoded, ch: int, freq: float, start_sec: float, end_sec: float) -> float:
    return tone_16bit(dec.channel(ch, start_sec + MARGIN_SEC, end_sec - MARGIN_SEC), freq, dec.rate)


def assert_close(actual: float, expected: float, rel: float, what: str) -> None:
    assert abs(actual - expected) <= expected * rel, f"{what}: measured {actual:.3f}, source {expected:.3f}"


def assert_mono_on_both_channels(rms: list[float], source_rms: float, rel: float, what: str) -> None:
    """The mono fragment is the same on L and R, at FFmpeg's standard -3 dB."""
    assert_close(rms[1], rms[0], rel, f"{what}: L and R must be equal")
    assert_close(rms[0], source_rms * 10 ** (-3.01 / 20), rel, f"{what}: level")


@dataclass
class UiMerge:
    output: Path
    task: TaskItem
    view: MergeView
    queue: QueueManager


def merge_through_ui(
    files: list[Path], out_dir: Path, target_format: str = "auto", monkeypatch=None,
) -> UiMerge:
    """Runs the merge like the user does: the Merge tab, its button, the real queue."""
    out_dir.mkdir(parents=True, exist_ok=True)
    qm = QueueManager(config_dir=out_dir / "cfg")
    view = MergeView(queue_manager=qm)
    view.set_files(files)
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(out_dir))
    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData(target_format))
    view.combo_template.setCurrentIndex(view.combo_template.findData("custom"))
    view.txt_custom_name.setText("wynik")

    if monkeypatch is not None:
        assert view.btn_add_to_queue.isEnabled()
        # The button ends with an "added to queue" message box waiting for a click.
        monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
        view.btn_add_to_queue.click()
        task = qm.get_tasks()[-1]
        qm.start_queue()
    else:
        assert view.btn_merge_now.isEnabled(), view.lbl_compatibility.text()
        view.btn_merge_now.click()
        task = qm.get_task(view._active_merge_task_id)

    finished = {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}
    assert pump_until(lambda: task.status in finished and not qm._process_runner.is_running, 120), task.status
    assert task.status == TaskStatus.COMPLETED, task.error_message
    assert not list(out_dir.glob("BLAD_WALIDACJI_*")), "the result was rejected by validation"
    assert task.merge_config is not None
    return UiMerge(task.merge_config.output_path, task, view, qm)


def merge_directly(
    files: list[Path], out: Path, use_filter_complex: bool = True, target_format: str = "auto",
    validate: bool = True,
) -> list[str]:
    """Builds the command, runs FFmpeg and requires the result to pass validation."""
    cmd = build_merge_command(
        MergeTaskConfig(
            input_paths=tuple(files), output_path=out,
            target_format=target_format, use_filter_complex=use_filter_complex,
        ),
        temp_dir=out.parent,
    )
    proc = subprocess.run(cmd.args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert proc.returncode == 0, proc.stderr[-1500:]
    if validate:
        result = validate_merged_file(out, list(files), language="en")
        assert result.is_valid, result.error_message
    return cmd.args


# --------------------------------------------------------------------------- #
# Every pair of differing parameters, through the real Merge tab and queue
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "fmt, tol, right_limit",
    [("wav", LOSSLESS_TOL, 1.0), ("flac", LOSSLESS_TOL, 1.0), ("mp3", LOSSY_TOL, 150.0), ("m4a", LOSSY_TOL, 150.0)],
)
def test_mono_stereo_mono_keeps_the_stereo_of_the_middle_file(tmp_path, fmt, tol, right_limit):
    first = mono(tmp_path / "a_mono.wav", 440.0)
    middle = stereo_left(tmp_path / "b_stereo.wav", 1000.0)
    last = mono(tmp_path / "c_mono.wav", 660.0)
    src_mono = rms_16bit(decode(first).channel(0))
    src_left = rms_16bit(decode(middle).channel(0))

    done = merge_through_ui([first, middle, last], tmp_path / "out", fmt)
    dec = decode(done.output)
    assert dec.channels == 2

    left, right = fragment_rms(dec, 1.0, 2.0)
    assert_close(left, src_left, tol, f"{fmt}: left channel of the stereo file")
    assert right <= right_limit, f"{fmt}: right channel of the stereo file must stay silent, RMS {right:.1f}"
    assert_close(fragment_tone(dec, 0, 1000.0, 1.0, 2.0), AMP * 32768, tol, f"{fmt}: 1 kHz tone of the stereo file")

    assert_mono_on_both_channels(fragment_rms(dec, 0.0, 1.0), src_mono, tol, f"{fmt}: first mono")
    assert_mono_on_both_channels(fragment_rms(dec, 2.0, 3.0), src_mono, tol, f"{fmt}: last mono")
    assert fragment_tone(dec, 0, 440.0, 0.0, 1.0) > 1000.0, f"{fmt}: first file is not at the start"
    assert fragment_tone(dec, 0, 660.0, 2.0, 3.0) > 1000.0, f"{fmt}: last file is not at the end"


@pytest.mark.parametrize("fmt", ["wav", "flac"])
def test_48k_top_band_survives_between_44k_files(tmp_path, fmt):
    first = mono(tmp_path / "a_44.wav", 440.0, rate=44100)
    middle = mono(tmp_path / "b_48.wav", 23000.0, rate=48000)  # above the 22.05 kHz limit of 44.1 kHz
    last = mono(tmp_path / "c_44.wav", 660.0, rate=44100)
    source = tone_16bit(decode(middle).channel(0, MARGIN_SEC, 1.0 - MARGIN_SEC), 23000.0, 48000)

    done = merge_through_ui([first, middle, last], tmp_path / "out", fmt)
    dec = decode(done.output)
    assert dec.rate == 48000
    assert_close(fragment_tone(dec, 0, 23000.0, 1.0, 2.0), source, LOSSLESS_TOL, f"{fmt}: 23 kHz tone")

    # The neighbours were resampled: right tone, right level, no dropout at the joints.
    src_rms = rms_16bit(decode(first).channel(0))
    assert_close(fragment_rms(dec, 0.0, 1.0)[0], src_rms, LOSSLESS_TOL, "first 44.1 kHz file")
    assert_close(fragment_rms(dec, 2.0, 3.0)[0], src_rms, LOSSLESS_TOL, "last 44.1 kHz file")
    assert_close(fragment_tone(dec, 0, 440.0, 0.0, 1.0), AMP * 32768, LOSSLESS_TOL, "440 Hz tone")
    assert_close(fragment_tone(dec, 0, 660.0, 2.0, 3.0), AMP * 32768, LOSSLESS_TOL, "660 Hz tone")
    for joint in (1.0, 2.0):
        for start, end in ((joint - 0.012, joint - 0.002), (joint + 0.002, joint + 0.012)):
            assert rms_16bit(dec.channel(0, start, end)) > src_rms * 0.3, f"{fmt}: dropout at {joint} s ({start}..{end})"


@pytest.mark.parametrize("fmt", ["wav", "flac"])
def test_24bit_detail_survives_between_16bit_files(tmp_path, fmt):
    """24-bit content below the 16-bit step must stay, sample by sample."""
    first = mono(tmp_path / "a_16.wav", 440.0)
    middle = make_audio(tmp_path / "b_24.wav", [_sine(1000.0, QUIET_AMP)], codec="pcm_s24le")
    last = mono(tmp_path / "c_16.wav", 660.0)

    src_first, src_middle, src_last = decode(first), decode(middle), decode(last)
    assert 0.0 < rms_16bit(src_middle.samples) < 1.0, "the test signal must be finer than 16 bits"

    done = merge_through_ui([first, middle, last], tmp_path / "out", fmt)
    dec = decode(done.output)
    n = src_first.frames
    assert dec.frames == n * 3
    assert dec.samples[n : 2 * n] == src_middle.samples, (
        f"{fmt}: 24-bit file changed, RMS {rms_16bit(dec.samples[n : 2 * n]):.4f}, "
        f"source {rms_16bit(src_middle.samples):.4f}"
    )
    assert dec.samples[:n] == src_first.samples, f"{fmt}: first 16-bit file changed"
    assert dec.samples[2 * n :] == src_last.samples, f"{fmt}: last 16-bit file changed"


@pytest.mark.parametrize("fmt", ["wav", "flac"])
def test_back_channel_of_5_1_stays_in_its_place_between_stereo_files(tmp_path, fmt):
    first = stereo_left(tmp_path / "a_st.wav", 440.0)
    middle = surround_back_left(tmp_path / "b_51.wav", 1000.0)
    last = stereo_left(tmp_path / "c_st.wav", 660.0)
    source = fragment_rms(decode(middle), 0.0, 1.0)
    assert source[4] > 2000.0 and sum(source) == source[4]

    done = merge_through_ui([first, middle, last], tmp_path / "out", fmt)
    dec = decode(done.output)
    assert dec.channels == 6

    measured = fragment_rms(dec, 1.0, 2.0)
    assert_close(measured[4], source[4], LOSSLESS_TOL, f"{fmt}: back left channel")
    for ch in (0, 1, 2, 3, 5):
        assert measured[ch] <= SILENCE_16BIT_UNITS, f"{fmt}: sound moved to channel {ch}: {measured}"

    for start, label in ((0.0, "first stereo"), (2.0, "last stereo")):
        outer = fragment_rms(dec, start, start + 1.0)
        assert_close(outer[0], rms_16bit(decode(first).channel(0)), LOSSLESS_TOL, f"{fmt}: {label}, front left")
        for ch in range(1, 6):
            assert outer[ch] <= SILENCE_16BIT_UNITS, f"{fmt}: {label}, sound in channel {ch}: {outer}"


@pytest.mark.parametrize("fmt, tol", [("wav", LOSSLESS_TOL), ("flac", LOSSLESS_TOL), ("m4a", LOSSY_TOL), ("opus", LOSSY_TOL)])
def test_side_channel_of_5_1_side_survives_in_every_multichannel_format(tmp_path, fmt, tol):
    """5.1(side) is the usual layout of real files; OPUS accepts only plain 5.1 as a target."""
    first = stereo_left(tmp_path / "a_st.wav", 440.0)
    middle = make_audio(tmp_path / "b_side.wav", ["0", "0", "0", "0", _sine(1000.0), "0"], layout="5.1(side)")
    source = rms_16bit(decode(middle).channel(4))

    merge_directly([first, middle], tmp_path / f"out.{fmt}")
    dec = decode(tmp_path / f"out.{fmt}")
    assert dec.channels == 6
    measured = fragment_rms(dec, 1.0, 2.0)
    assert_close(measured[4], source, tol, f"{fmt}: side channel, all channels: {measured}")
    assert max(measured[:4] + measured[5:]) <= source * 0.05, f"{fmt}: sound in other channels: {measured}"


def test_quad_back_right_keeps_its_channel_and_level(tmp_path):
    """Layouts without a dedicated name in the plan (4 channels) must not be remapped."""
    first = stereo_left(tmp_path / "a_st.wav", 440.0)
    middle = make_audio(tmp_path / "b_quad.wav", ["0", "0", "0", _sine(1000.0)], layout="quad")
    source = fragment_rms(decode(middle), 0.0, 1.0)

    args = merge_directly([first, middle], tmp_path / "out.wav")
    dec = decode(tmp_path / "out.wav")
    assert dec.channels == 4, args
    measured = fragment_rms(dec, 1.0, 2.0)
    assert_close(measured[3], source[3], LOSSLESS_TOL, f"quad back right, all channels: {measured}")
    assert max(measured[:3]) <= SILENCE_16BIT_UNITS, measured


# --------------------------------------------------------------------------- #
# The result must not depend on the order of the files
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "case, build, freqs, rate",
    [
        ("channels",
         lambda d: [mono(d / "x.wav", 440.0), stereo_left(d / "y.wav", 1000.0), mono(d / "z.wav", 660.0)],
         [440.0, 1000.0, 660.0], 44100),
        ("sample_rate",
         lambda d: [mono(d / "x.wav", 440.0, rate=44100), mono(d / "y.wav", 23000.0, rate=48000),
                    mono(d / "z.wav", 660.0, rate=44100)],
         [440.0, 23000.0, 660.0], 48000),
        ("bit_depth",
         lambda d: [mono(d / "x.wav", 440.0),
                    make_audio(d / "y.wav", [_sine(1000.0, QUIET_AMP)], codec="pcm_s24le"),
                    mono(d / "z.wav", 660.0)],
         [440.0, 1000.0, 660.0], 44100),
        ("surround",
         lambda d: [stereo_left(d / "x.wav", 440.0), surround_back_left(d / "y.wav", 1000.0),
                    stereo_left(d / "z.wav", 660.0)],
         [440.0, 1000.0, 660.0], 44100),
    ],
)
def test_every_file_sounds_the_same_at_every_position(tmp_path, case, build, freqs, rate):
    files = build(tmp_path)
    readings: dict[int, list[tuple[tuple[int, ...], list[float]]]] = {0: [], 1: [], 2: []}
    for n, order in enumerate(itertools.permutations(range(3))):
        out = tmp_path / f"out{n}.wav"
        merge_directly([files[i] for i in order], out, target_format="wav")
        dec = decode(out)
        assert dec.rate == rate, f"{case}: {order} gives {dec.rate} Hz"
        for pos, i in enumerate(order):
            readings[i].append((order, fragment_rms(dec, float(pos), float(pos + 1))))

    for i, per_order in readings.items():
        reference_order, reference = per_order[0]
        for order, rms in per_order[1:]:
            for ch, (a, b) in enumerate(zip(reference, rms)):
                assert abs(a - b) <= max(a * LOSSLESS_TOL, 0.01), (
                    f"{case}: file {i}, channel {ch}: {a:.3f} in order {reference_order}, {b:.3f} in order {order}"
                )


# --------------------------------------------------------------------------- #
# Two WAV files in both orders end with success, not BLAD_WALIDACJI_*
# --------------------------------------------------------------------------- #

_TWO_WAV_CASES = {
    "mono_stereo": lambda p, q: (mono(p, 440.0), stereo_left(q, 1000.0)),
    "44k_48k": lambda p, q: (mono(p, 440.0, rate=44100), mono(q, 1000.0, rate=48000)),
    "8bit_16bit": lambda p, q: (mono(p, 440.0, codec="pcm_u8"), mono(q, 1000.0, codec="pcm_s16le")),
    "16bit_24bit": lambda p, q: (mono(p, 440.0, codec="pcm_s16le"), mono(q, 1000.0, codec="pcm_s24le")),
}


@pytest.mark.parametrize("reverse", [False, True], ids=["weaker_first", "stronger_first"])
@pytest.mark.parametrize("case", list(_TWO_WAV_CASES))
def test_two_different_wavs_merge_in_both_orders(tmp_path, case, reverse):
    weaker, stronger = _TWO_WAV_CASES[case](tmp_path / "weaker.wav", tmp_path / "stronger.wav")
    files = [stronger, weaker] if reverse else [weaker, stronger]

    done = merge_through_ui(files, tmp_path / "out")
    assert done.task.status == TaskStatus.COMPLETED
    assert done.output.suffix == ".wav"
    dec = decode(done.output)

    pos_weak, pos_strong = (1.0, 0.0) if reverse else (0.0, 1.0)
    assert_close(fragment_tone(dec, 0, 1000.0, pos_strong, pos_strong + 1.0), AMP * 32768,
                 LOSSLESS_TOL, f"{case}: 1 kHz tone of the second file")
    weak_level = fragment_tone(dec, 0, 440.0, pos_weak, pos_weak + 1.0)
    if case == "mono_stereo":
        assert_mono_on_both_channels(fragment_rms(dec, pos_weak, pos_weak + 1.0),
                                     rms_16bit(decode(weaker).channel(0)), LOSSLESS_TOL, case)
        assert fragment_rms(dec, pos_strong, pos_strong + 1.0)[1] <= SILENCE_16BIT_UNITS, "stereo became mono"
    else:
        assert_close(weak_level, AMP * 32768, LOSSLESS_TOL, f"{case}: 440 Hz tone of the first file")


def test_mixed_merge_added_to_the_queue_with_the_queue_button(tmp_path, monkeypatch):
    first = mono(tmp_path / "a.wav", 440.0)
    middle = stereo_left(tmp_path / "b.wav", 1000.0)
    done = merge_through_ui([first, middle], tmp_path / "out", "flac", monkeypatch=monkeypatch)
    dec = decode(done.output)
    left, right = fragment_rms(dec, 1.0, 2.0)
    assert_close(left, rms_16bit(decode(middle).channel(0)), LOSSLESS_TOL, "left channel")
    assert right <= SILENCE_16BIT_UNITS


def test_mixed_merge_reaches_every_lossy_format_of_the_merge_tab(tmp_path):
    """OPUS needs 48 kHz whatever the plan says: FFmpeg's final conversion must still work."""
    first = mono(tmp_path / "a.wav", 440.0)
    middle = stereo_left(tmp_path / "b.wav", 1000.0)
    done = merge_through_ui([first, middle], tmp_path / "out", "opus")
    dec = decode(done.output)
    left, right = fragment_rms(dec, 1.0, 2.0)
    assert_close(left, rms_16bit(decode(middle).channel(0)), LOSSY_TOL, "opus: left channel")
    assert right <= 150.0


# --------------------------------------------------------------------------- #
# Inputs without audio (anullsrc)
#
# Validation is skipped here on purpose: for a WAV result it does not count the added
# silence and rejects every such merge.  That is a separate finding; these tests
# are about the sound in the file.
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("silent_position", [0, 1, 2])
def test_video_without_audio_becomes_silence_and_leaves_the_stereo_alone(tmp_path, silent_position):
    silent = video_without_audio(tmp_path / "silent.mp4", 0.5)
    tone_mono = mono(tmp_path / "m.wav", 440.0)
    tone_left = stereo_left(tmp_path / "s.wav", 1000.0)
    files = [tone_mono, tone_left]
    files.insert(silent_position, silent)
    lengths = {silent: 0.5, tone_mono: 1.0, tone_left: 1.0}
    silent_seconds = float(subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(silent)],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout.strip())
    lengths[silent] = silent_seconds

    args = merge_directly(files, tmp_path / "out.wav", validate=False)
    assert "anullsrc" in args[args.index("-filter_complex") + 1]
    dec = decode(tmp_path / "out.wav")
    assert dec.channels == 2

    start = 0.0
    for f in files:
        end = start + lengths[f]
        rms = fragment_rms(dec, start, end)
        if f is silent:
            assert max(rms) == 0.0, f"silence expected at {start}..{end}, measured {rms}"
        elif f is tone_left:
            assert_close(rms[0], rms_16bit(decode(tone_left).channel(0)), LOSSLESS_TOL, "stereo left channel")
            assert rms[1] <= SILENCE_16BIT_UNITS, f"stereo became mono, measured {rms}"
        else:
            assert_mono_on_both_channels(rms, rms_16bit(decode(tone_mono).channel(0)), LOSSLESS_TOL, "mono")
        start = end


def test_silence_does_not_round_24bit_neighbours_to_16_bits(tmp_path):
    silent = video_without_audio(tmp_path / "silent.mp4", 0.5)
    detail = make_audio(tmp_path / "d24.wav", [_sine(1000.0, QUIET_AMP)], codec="pcm_s24le")
    plain = mono(tmp_path / "p16.wav", 440.0)
    src = decode(detail)

    merge_directly([silent, plain, detail], tmp_path / "out.wav", validate=False)
    dec = decode(tmp_path / "out.wav")
    assert dec.samples[-len(src.samples):] == src.samples, "24-bit file changed after a silent start"


# --------------------------------------------------------------------------- #
# Very long lists: filter script with amovie, and no way into the stream copy
# --------------------------------------------------------------------------- #

LONG_LIST_FILES = 170  # with these path lengths one -i per file exceeds the Windows limit
LONG_FRAGMENT_SEC = 0.1


def _long_dir(tmp_path: Path) -> Path:
    # Polish letters, a space and an apostrophe: they all pass through the filter script.
    d = tmp_path / "zażółć gęślą 'jaźń'" / ("d" * 110)
    d.mkdir(parents=True)
    return d


def _copies(pattern: list[Path], directory: Path) -> list[Path]:
    files = []
    for i in range(LONG_LIST_FILES):
        src = pattern[i % len(pattern)]
        dst = directory / f"{i:04d}{src.suffix}"
        shutil.copyfile(src, dst)
        files.append(dst)
    return files


@pytest.mark.parametrize("fmt", ["wav", "flac"])
def test_long_mixed_list_through_filter_script_keeps_every_fragment(tmp_path, fmt):
    base = tmp_path / "base"
    base.mkdir()
    pattern = [
        mono(base / "mono.wav", 440.0, rate=44100, seconds=LONG_FRAGMENT_SEC),
        stereo_left(base / "left48.wav", 1000.0, rate=48000, seconds=LONG_FRAGMENT_SEC),
        make_audio(base / "right24.wav", ["0", _sine(1000.0)], layout="stereo", codec="pcm_s24le",
                   seconds=LONG_FRAGMENT_SEC),
    ]
    files = _copies(pattern, _long_dir(tmp_path))

    out = tmp_path / f"out.{fmt}"
    args = merge_directly(files, out)
    assert "-/filter_complex" in args, "this test must exercise the filter script"
    dec = decode(out)
    assert dec.channels == 2 and dec.rate == 48000
    assert abs(dec.frames - LONG_LIST_FILES * LONG_FRAGMENT_SEC * 48000) <= 64 * LONG_LIST_FILES

    level = AMP * 32768 / math.sqrt(2)
    for i in range(LONG_LIST_FILES):
        start = i * LONG_FRAGMENT_SEC
        left, right = (rms_16bit(dec.channel(ch, start + 0.02, start + LONG_FRAGMENT_SEC - 0.02)) for ch in (0, 1))
        if i % 3 == 0:
            assert_mono_on_both_channels([left, right], level, 0.05, f"file {i} (mono)")
        elif i % 3 == 1:
            assert_close(left, level, 0.05, f"file {i} (left only)")
            assert right <= SILENCE_16BIT_UNITS, f"file {i} (left only) became mono: {left:.1f}/{right:.1f}"
        else:
            assert_close(right, level, 0.05, f"file {i} (right only)")
            assert left <= SILENCE_16BIT_UNITS, f"file {i} (right only) became mono: {left:.1f}/{right:.1f}"


def test_long_list_keeps_24_bits_and_silence_in_the_filter_script(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    pattern = [
        mono(base / "p16.wav", 440.0, seconds=LONG_FRAGMENT_SEC),
        make_audio(base / "d24.wav", [_sine(1000.0, QUIET_AMP)], codec="pcm_s24le", seconds=LONG_FRAGMENT_SEC),
    ]
    d = _long_dir(tmp_path)
    files = _copies(pattern, d)
    silent = video_without_audio(base / "silent.mp4", 0.5)
    silent_copy = d / "silent.mp4"
    shutil.copyfile(silent, silent_copy)
    files.insert(0, silent_copy)

    out = tmp_path / "out.wav"
    args = merge_directly(files, out, validate=False)  # silence: see the note above
    assert "-/filter_complex" in args, "this test must exercise the filter script"
    script = next(Path(a) for a in args if a.endswith(".txt"))
    assert "anullsrc" in script.read_text(encoding="utf-8")

    dec = decode(out)
    src_16, src_24 = decode(pattern[0]), decode(pattern[1])
    n = src_16.frames
    assert dec.samples[-n:] == src_24.samples, "last 24-bit file changed in the filter script path"
    assert dec.samples[-2 * n : -n] == src_16.samples, "16-bit file changed in the filter script path"


@pytest.mark.parametrize("long_list", [False, True], ids=["short_list", "long_list"])
def test_mono_and_stereo_never_reach_the_stream_copy(tmp_path, long_list):
    """1 and 2 channels count as "compatible" for the label, but a byte copy of them is noise."""
    base = tmp_path / "base"
    base.mkdir()
    a = mono(base / "mono.wav", 440.0, seconds=LONG_FRAGMENT_SEC)
    b = stereo_left(base / "left.wav", 1000.0, seconds=LONG_FRAGMENT_SEC)
    files = _copies([a, b], _long_dir(tmp_path)) if long_list else [a, b, mono(base / "m2.wav", 440.0, seconds=LONG_FRAGMENT_SEC)]

    out = tmp_path / "out.wav"
    args = merge_directly(files, out, use_filter_complex=False)
    assert "copy" not in args, f"mixed channel counts went to a stream copy: {args[:12]}"
    dec = decode(out)
    assert dec.channels == 2
    # The second file: left channel only, at its own level.
    left, right = (rms_16bit(dec.channel(ch, LONG_FRAGMENT_SEC + 0.02, 2 * LONG_FRAGMENT_SEC - 0.02)) for ch in (0, 1))
    assert_close(left, AMP * 32768 / math.sqrt(2), 0.05, "left channel")
    assert right <= SILENCE_16BIT_UNITS, f"stereo became mono: {left:.1f}/{right:.1f}"


# --------------------------------------------------------------------------- #
# Compatible files must stay exactly as they were: no re-encoding, identical samples
# --------------------------------------------------------------------------- #

def _uses_demuxer_without_filter(args: list[str]) -> bool:
    return "-f" in args and args[args.index("-f") + 1] == "concat" and "-filter_complex" not in args


@pytest.mark.parametrize("codec", ["pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8"])
def test_identical_wavs_are_copied_byte_for_byte(tmp_path, codec):
    a = stereo_left(tmp_path / "a.wav", 440.0, codec=codec)
    b = stereo_left(tmp_path / "b.wav", 1000.0, codec=codec)

    done = merge_through_ui([a, b], tmp_path / "out")
    args = done.task.ffmpeg_command
    assert _uses_demuxer_without_filter(args), args
    assert args[args.index("-c:a") + 1] == "copy", args
    assert decode(done.output).samples == decode(a).samples + decode(b).samples


def test_identical_mp3s_are_copied_without_encoding(tmp_path):
    a = stereo_left(tmp_path / "a.mp3", 440.0, codec="libmp3lame")
    b = stereo_left(tmp_path / "b.mp3", 1000.0, codec="libmp3lame")

    done = merge_through_ui([a, b], tmp_path / "out")
    args = done.task.ffmpeg_command
    assert _uses_demuxer_without_filter(args), args
    assert args[args.index("-c") + 1] == "copy", args


def test_identical_flacs_stay_on_the_concat_list_with_identical_samples(tmp_path):
    a = stereo_left(tmp_path / "a.flac", 440.0, codec="flac")
    b = stereo_left(tmp_path / "b.flac", 1000.0, codec="flac")

    done = merge_through_ui([a, b], tmp_path / "out")
    assert _uses_demuxer_without_filter(done.task.ffmpeg_command), done.task.ffmpeg_command
    assert decode(done.output).samples == decode(a).samples + decode(b).samples


@pytest.mark.parametrize("reverse", [False, True], ids=["16_then_24", "24_then_16"])
def test_flac_16_and_24_bit_keep_every_sample(tmp_path, reverse):
    plain = mono(tmp_path / "p.flac", 440.0, codec="flac")
    detail = tmp_path / "d.flac"
    _ffmpeg([
        "-f", "lavfi", "-i", f"aevalsrc={_sine(1000.0, QUIET_AMP)}:s=44100:c=mono:d=1.0",
        "-af", "aformat=sample_fmts=s32", "-c:a", "flac", "-bits_per_raw_sample", "24", str(detail),
    ])
    files = [detail, plain] if reverse else [plain, detail]

    done = merge_through_ui(files, tmp_path / "out")
    expected = decode(files[0]).samples + decode(files[1]).samples
    assert decode(done.output).samples == expected, "FLAC samples changed"
