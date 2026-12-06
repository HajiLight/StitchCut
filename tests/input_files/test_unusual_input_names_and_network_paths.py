"""Input files with unusual names and on network paths."""

from __future__ import annotations

import subprocess
import unicodedata
from pathlib import Path

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MergeTaskConfig,
    TimeRange,
)
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command


@pytest.mark.parametrize(
    "name_pattern",
    [
        " test_lead_space.wav",
        "multi...dot..file.name.wav",
        "quote'single'file.wav",
        "special %&^!,;=[](){}@# chars.wav",
        "\U0001f3b5_emoji_\U0001f3a7_test.wav",
        "za\u017c\u00f3\u0142\u0107_g\u0119\u015bl\u0105_ja\u017a\u0144_nfc.wav",
        unicodedata.normalize("NFD", "za\u017c\u00f3\u0142\u0107_g\u0119\u015bl\u0105_ja\u017a\u0144_nfd.wav"),
        "a" * 120 + ".wav",
        "-y.wav",
        "-i.wav",
        "concat.wav",
    ],
)
def test_unusual_input_names_are_read_cut_and_merged(tmp_path: Path, name_pattern: str):
    """Verifies that probe, cut, and merge succeed on exotic input filenames."""
    src = tmp_path / name_pattern
    cmd_gen = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi",
        "-i", "sine=frequency=440:sample_rate=44100:duration=1.0",
        str(src),
    ]
    res_gen = subprocess.run(cmd_gen, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert res_gen.returncode == 0, f"FFmpeg failed to create test file {name_pattern}: {res_gen.stderr}"
    assert src.is_file(), f"Expected test file {src} to exist"

    # 1. Probe
    meta = probe_media_file(src)
    assert meta.duration is not None and meta.duration > 0.8, f"Probe failed duration: {meta.duration}"

    # 2. Cut
    cut_out = tmp_path / f"cut_out_{src.stem[:15]}.wav"
    cut_cmd = build_cut_command(
        CutTaskConfig(
            source_path=src,
            time_range=TimeRange(0.0, 0.5),
            output_path=cut_out,
            cut_mode=CutMode.ORIGINAL,
            output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL),
        )
    )
    res_cut = subprocess.run(cut_cmd.args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert res_cut.returncode == 0, f"Cut failed on {name_pattern}: {res_cut.stderr}"
    assert cut_out.exists(), f"Cut output missing for {name_pattern}"

    # 3. Merge (concat demuxer)
    merge_out = tmp_path / f"merge_out_{src.stem[:15]}.wav"
    merge_cmd = build_merge_command(
        MergeTaskConfig(
            input_paths=(src, src),
            output_path=merge_out,
        )
    )
    res_merge = subprocess.run(merge_cmd.args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert res_merge.returncode == 0, f"Merge failed on {name_pattern}: {res_merge.stderr}"
    assert merge_out.exists(), f"Merge output missing for {name_pattern}"


def test_a_name_with_a_trailing_space_is_not_found_on_windows(tmp_path: Path):
    """Documents behavior on Windows when input file has a trailing space.
    
    Standard Win32 API strips trailing spaces from paths, so Path.is_file() returns False."""
    raw_name = "test_trail_space.wav "
    extended_path = "\\\\?\\" + str(tmp_path / raw_name)
    try:
        with open(extended_path, "wb") as f:
            f.write(b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00D\xac\x00\x00\x88X\x01\x00\x02\x00\x10\x00data\x00\x00\x00\x00")
    except OSError:
        pytest.skip("Filesystem does not support trailing space even with extended prefix")

    target_path = tmp_path / raw_name
    with pytest.raises(FileNotFoundError):
        probe_media_file(target_path)


def test_network_paths_are_read_and_merged(tmp_path: Path):
    """UNC paths are handled properly by probe and concat demuxer."""
    wav = tmp_path / "unc_source.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(wav)], check=True)

    unc_str = str(wav.resolve()).replace("C:", r"\\127.0.0.1\c$")
    unc_path = Path(unc_str)
    if not unc_path.exists():
        pytest.skip("Local administrative UNC share not accessible")

    meta = probe_media_file(unc_path)
    assert meta.duration is not None and meta.duration > 0.8

    out = tmp_path / "unc_out.wav"
    cmd = build_merge_command(MergeTaskConfig(input_paths=(unc_path, unc_path), output_path=out))
    res = subprocess.run(cmd.args, capture_output=True, text=True)
    assert res.returncode == 0
    assert out.is_file()
