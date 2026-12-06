"""An OGG merge keeps the quality of its best file, and never goes below quality 6.

Merged Vorbis is always encoded again, so the old fixed quality 6 made better files worse.
Files below it stay at 6: the same low quality a second time would lose more.  The plan names
the chosen quality and still says the operation is lossy.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import MergeTaskConfig
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from tests.merge.test_merge_mixed_params_content import merge_through_ui
from tests.plan_words import LOSSY, quality, shown

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

SECONDS = 2.0


def _ffmpeg(*args: str) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", *args], check=True, timeout=120)


def _noise(layout: str = "stereo", rate: int = 44100, seed: int = 1) -> tuple[str, ...]:
    """Full-band noise: an encoder cannot hide its quality behind a pure tone."""
    return (
        "-f", "lavfi", "-i", f"anoisesrc=color=white:amplitude=0.25:seed={seed}:sample_rate={rate}:duration={SECONDS}",
        "-af", f"aformat=channel_layouts={layout}",
    )


def vorbis(path: Path, quality: int, layout: str = "stereo", rate: int = 44100, seed: int = 1) -> Path:
    _ffmpeg(*_noise(layout, rate, seed), "-c:a", "libvorbis", "-q:a", str(quality), str(path))
    return path


def nominal_kbps(path: Path) -> float:
    meta = probe_media_file(path).primary_audio
    assert meta is not None and meta.bit_rate
    return meta.bit_rate / 1000


def merged_quality(files: list[Path], out: Path) -> int:
    args = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out), temp_dir=out.parent).args
    return int(args[args.index("-q:a") + 1])


def samples_16bit(path: Path) -> array:
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-f", "s16le", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout
    out = array("h")
    out.frombytes(raw[: len(raw) // 2 * 2])
    return out


def rms_difference(a: array, b: array, offset: int = 0) -> float:
    """RMS of the difference of two decodes, skipping the edges of the coded fragment."""
    edge = 4096
    length = min(len(a), len(b) - offset) - edge
    total = sum((a[i] - b[i + offset]) ** 2 for i in range(edge, length))
    return math.sqrt(total / (length - edge))


@pytest.mark.parametrize(
    ("qualities", "expected"),
    [((9, 1), 9), ((1, 9), 9), ((3, 6), 6), ((0, 10), 10), ((7, 2), 7), ((1, 1), 6), ((4, 4), 6), ((0, 0), 6)],
)
def test_the_merge_uses_the_quality_of_its_best_file(tmp_path, qualities, expected):
    files = [vorbis(tmp_path / f"{i}.ogg", q) for i, q in enumerate(qualities)]
    assert merged_quality(files, tmp_path / "out.ogg") == expected


@pytest.mark.parametrize(("layout", "rate"), [("mono", 44100), ("stereo", 48000), ("5.1", 44100), ("7.1", 48000), ("stereo", 22050), ("mono", 8000), ("quad", 44100)])
@pytest.mark.parametrize("quality", [7, 8])
def test_the_quality_is_recognised_at_other_rates_and_channel_counts(tmp_path, layout, rate, quality):
    files = [vorbis(tmp_path / f"{i}.ogg", quality, layout, rate) for i in range(2)]
    measured = merged_quality(files, tmp_path / "out.ogg")
    assert quality <= measured <= quality + 1, measured


def test_a_lossless_file_in_the_list_asks_for_the_highest_quality(tmp_path):
    ogg = vorbis(tmp_path / "a.ogg", 3)  # below the minimum
    wav = tmp_path / "b.wav"
    _ffmpeg(*_noise(), "-c:a", "pcm_s16le", str(wav))
    assert merged_quality([ogg, wav], tmp_path / "out.ogg") == 10


def test_other_lossy_files_count_by_their_bitrate(tmp_path):
    ogg = vorbis(tmp_path / "a.ogg", 1)
    mp3 = tmp_path / "b.mp3"
    _ffmpeg(*_noise(), "-c:a", "libmp3lame", "-b:a", "320k", str(mp3))
    assert merged_quality([ogg, mp3], tmp_path / "out.ogg") == 9


def test_measured_through_the_real_tab_a_better_file_stays_better(tmp_path):
    """q9 + q1: the part from the q9 file is closer to its source than a merge at the old quality 6."""
    best = vorbis(tmp_path / "a.ogg", 9, seed=1)
    other = vorbis(tmp_path / "b.ogg", 1, seed=2)

    done = merge_through_ui([best, other], tmp_path / "out")
    assert done.output.suffix == ".ogg"
    assert nominal_kbps(done.output) > 300  # q9 stereo is 320 kb/s; q6 was 192 kb/s

    old_way = tmp_path / "old.ogg"
    _ffmpeg("-i", str(best), "-c:a", "libvorbis", "-q:a", "6", str(old_way))
    source = samples_16bit(best)
    new_error = rms_difference(source, samples_16bit(done.output))
    old_error = rms_difference(source, samples_16bit(old_way))
    assert new_error < old_error * 0.75, (new_error, old_error)


@pytest.mark.parametrize(
    ("language", "best_word"),
    [("pl", "najlepszego"), ("en", "best")],
)
def test_the_plan_names_the_quality_and_stays_lossy(tmp_path, language, best_word):
    metas = [probe_media_file(vorbis(tmp_path / f"{n}.ogg", q)) for n, q in (("a", 2), ("najlepszy", 8))]
    plan = build_conversion_plan(metas, "auto", tmp_path / "out.ogg")

    assert plan.vorbis_quality == 8
    assert plan.has_lossy_operations
    assert LOSSY[language] in shown(plan, language) and "q8" in quality(plan, language)
    details = plan.get_detailed_description(language=language)
    assert "q8" in details and best_word in details and "najlepszy.ogg" in details


def test_the_plan_window_names_the_quality_and_the_best_file(tmp_path):
    metas = [probe_media_file(vorbis(tmp_path / f"{n}.ogg", q)) for n, q in (("a", 2), ("najlepszy", 8))]
    text = ConversionPlanDialog(plan=build_conversion_plan(metas, "auto", tmp_path / "out.ogg"))._build_plan_text()
    assert "q8" in text and "najlepszy.ogg" in text


def test_measured_files_below_the_minimum_lose_less_than_at_their_own_quality(tmp_path):
    source = vorbis(tmp_path / "a.ogg", 3, seed=1)
    other = vorbis(tmp_path / "b.ogg", 3, seed=2)
    done = merge_through_ui([source, other], tmp_path / "out")

    same_quality = tmp_path / "same.ogg"
    _ffmpeg("-i", str(source), "-c:a", "libvorbis", "-q:a", "3", str(same_quality))
    original = samples_16bit(source)
    assert rms_difference(original, samples_16bit(done.output)) < rms_difference(original, samples_16bit(same_quality)) * 0.75
    assert "q6" in done.task.conversion_plan_text


@pytest.mark.parametrize(("language", "words"), [("pl", "najniższa"), ("en", "lowest")])
def test_the_plan_says_when_the_minimum_was_used(tmp_path, language, words):
    metas = [probe_media_file(vorbis(tmp_path / f"{n}.ogg", 2)) for n in "ab"]
    plan = build_conversion_plan(metas, "auto", tmp_path / "out.ogg")
    assert plan.vorbis_quality == 6 and plan.vorbis_quality_source is None
    details = plan.get_detailed_description(language=language)
    assert "q6" in details and words in details
    assert LOSSY["pl"] in shown(plan, "pl")
    assert "lowest" in ConversionPlanDialog(plan=plan)._build_plan_text() or "najni" in ConversionPlanDialog(plan=plan)._build_plan_text()


def test_a_merge_to_another_format_has_no_vorbis_quality(tmp_path):
    metas = [probe_media_file(vorbis(tmp_path / "a.ogg", 3))]
    plan = build_conversion_plan(metas, "auto", tmp_path / "out.mp3")
    assert plan.vorbis_quality is None
    assert "q3" not in quality(plan, "pl")
