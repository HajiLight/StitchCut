"""WavPack (.wv): merged and cut like the other lossless formats, and on the list of formats.

Before: a .wv first in the list with "Auto" ended in an FFmpeg error (a .wv file was to get
PCM), two .wv files of the same kind were copied together into a file whose blocks counted
their samples from zero again (FFmpeg: "non monotonically increasing dts") and the check
rejected it, a copied cut started on a whole block and was rejected too, and .wv was not on
the list of formats, so only "All files" showed it.

Now the result is WavPack encoded again, losslessly (FFmpeg's encoder keeps 16 and 24 bits
and floats), its samples are compared one by one, and .wv is dropped and listed like the rest.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.filename_utils import KNOWN_MEDIA_EXTENSIONS
from stitchcut.core.models import MergeTaskConfig
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.audio_validator import validate_merge_result
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import merge_through_ui
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view
from tests.input_files.test_drop_and_file_lists_agree import _drop, _filter_extensions

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")


def make(path: Path, freq: int, seconds: float, rate: int = 44100, channels: int = 1, codec: str = "wavpack",
         sample_fmt: str | None = None) -> Path:
    sample_fmt = sample_fmt or ("s16p" if codec == "wavpack" else None)
    fmt = ["-sample_fmt", sample_fmt] if sample_fmt else []
    subprocess.run(
        [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"anoisesrc=d={seconds}:c=pink:r={rate}:a=0.2:seed={freq}",
         "-af", f"volume=0.5,aeval=val(0)*0.5+0.4*sin({freq}*2*PI*t)", "-ac", str(channels), *fmt, "-c:a", codec, str(path)],
        check=True, timeout=120,
    )
    return path


def samples(path: Path, fmt: str = "s32le") -> bytes:
    return subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-f", fmt, "-"], check=True, capture_output=True, timeout=120).stdout


def merge(files: list[Path], out: Path, target: str = "auto"):
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out, target_format=target), temp_dir=out.parent)
    proc = subprocess.run(cmd.args, capture_output=True, text=True, errors="replace", timeout=300)
    assert proc.returncode == 0, proc.stderr[-800:]
    return cmd, validate_merge_result(out, files, stream_copied=cmd.stream_copied, language="en")


def pts_go_forward(path: Path) -> bool:
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pts", "-of", "csv=p=0", str(path)],
                         check=True, capture_output=True, text=True, timeout=60).stdout.split()
    values = [int(v) for v in out if v.strip().lstrip("-").isdigit()]
    return all(b > a for a, b in zip(values, values[1:]))


# ---- merging ------------------------------------------------------------------------------ #

@pytest.mark.parametrize("second", ["wav", "wv"])
def test_wavpack_first_with_auto_gives_a_lossless_wavpack(tmp_path, second):
    first = make(tmp_path / "a.wv", 440, 1.3)
    other = make(tmp_path / f"b.{second}", 660, 0.9, codec="wavpack" if second == "wv" else "pcm_s16le")
    out = tmp_path / "out.wv"
    cmd, result = merge([first, other], out)
    assert result.is_valid, result.error_message
    assert "-c:a" in cmd.args and cmd.args[cmd.args.index("-c:a") + 1] == "wavpack"
    assert probe_media_file(out).primary_audio.codec_name == "wavpack"
    assert samples(out) == samples(first) + samples(other)
    assert pts_go_forward(out)


@pytest.mark.parametrize("sample_fmt, pcm", [("s16p", "pcm_s16le"), ("s32p", "pcm_s24le")])
def test_16_and_24_bit_keep_every_sample(tmp_path, sample_fmt, pcm):
    first = make(tmp_path / "a.wv", 440, 1.0, rate=48000, channels=2, sample_fmt=sample_fmt)
    other = make(tmp_path / "b.wav", 660, 0.7, rate=48000, channels=2, codec=pcm)
    cmd, result = merge([first, other], tmp_path / "out.wv")
    assert result.is_valid, result.error_message
    assert samples(tmp_path / "out.wv") == samples(first) + samples(other)


def test_the_check_compares_wavpack_samples(tmp_path):
    """Two .wv files of the same kind: the check says it compared the samples, not only the length."""
    files = [make(tmp_path / "a.wv", 440, 1.0), make(tmp_path / "b.wv", 550, 0.6)]
    _, result = merge(files, tmp_path / "out.wv")
    assert result.is_valid and "dokładna" in (result.verification_level or ""), result.verification_level
    # ...and a result in the wrong order does not pass it.
    swapped = tmp_path / "swapped.wv"
    merge(list(reversed(files)), swapped)
    assert not validate_merge_result(swapped, files, language="en").is_valid


def test_the_plan_names_wavpack(tmp_path):
    files = [make(tmp_path / "a.wv", 440, 0.5), make(tmp_path / "b.wav", 660, 0.5, codec="pcm_s16le")]
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto")
    assert (plan.target_format, plan.target_codec, plan.is_lossy) == ("wv", "wavpack", False)
    assert "WavPack" in plan.get_detailed_description()


def test_wavpack_first_through_the_merge_tab(tmp_path):
    set_application_language("pl")
    first = make(tmp_path / "a.wv", 440, 1.3)
    other = make(tmp_path / "b.wav", 660, 0.9, codec="pcm_s16le")
    done = merge_through_ui([first, other], tmp_path / "out")
    assert done.output.suffix == ".wv"
    assert samples(done.output) == samples(first) + samples(other)


# ---- cutting ------------------------------------------------------------------------------ #

def test_a_wavpack_cut_through_the_cut_tab_is_exact_to_the_sample(tmp_path):
    set_application_language("en")
    source = make(tmp_path / "s.wv", 440, 3.0, rate=48000, channels=2, sample_fmt="s32p")
    view = open_in_cut_view(tmp_path, source)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:00.5")
    view.txt_end_time.setText("00:00:01.2")
    result = cut_now(view)
    assert result.suffix == ".wv"
    whole = samples(source)
    frame = 2 * 4
    assert samples(result) == whole[24000 * frame: 57600 * frame]
    assert pts_go_forward(result)


# ---- the list of formats ------------------------------------------------------------------ #

def test_wv_is_on_the_one_list_of_formats(tmp_path):
    assert ".wv" in KNOWN_MEDIA_EXTENSIONS
    merge_view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    cut_view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg2"))
    assert ".wv" in _filter_extensions(merge_view._media_file_filter())
    assert ".wv" in _filter_extensions(cut_view._media_file_filter())


def test_a_dropped_wv_is_taken_by_both_tabs(tmp_path):
    wv = make(tmp_path / "x.wv", 440, 0.5)
    other = make(tmp_path / "a.wav", 660, 0.5, codec="pcm_s16le")
    merge_view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    _drop(merge_view, [other, wv])
    wait_for_merge_files(merge_view)
    assert merge_view.get_files() == [other, wv]
    cut_view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg2"))
    _drop(cut_view, [wv])
    wait_for_cut_source(cut_view)
    assert cut_view.get_source() == wv
