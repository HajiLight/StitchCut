"""Merging hundreds of files: the Windows command line limit and the time."""

from __future__ import annotations

import subprocess
import time
import wave
from pathlib import Path

import pytest
from PySide6.QtCore import QProcess

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import (
    MergeTaskConfig,
)
from stitchcut.services.ffmpeg_builder import build_merge_command
from tests.media_files import write_wav


def test_a_long_merge_command_fits_the_windows_limit(tmp_path: Path):
    """A long merge command fits the Windows limit.

    Earlier: Command line length exceeds 32,767 chars with filter_complex."""
    n_files = 420
    # Real (tiny) WAVs: a merge input must be readable by the prober.
    paths = [write_wav(tmp_path / f"input_rec_{i:04d}_padding_chars.wav") for i in range(n_files)]
    out = tmp_path / "out.wav"

    cmd = build_merge_command(
        MergeTaskConfig(
            input_paths=tuple(paths),
            output_path=out,
            use_filter_complex=True,
        )
    )

    cmd_line = subprocess.list2cmdline(cmd.args)
    cmd_len = len(cmd_line)

    # The command must fit the Windows CreateProcess limit
    assert cmd_len < 32767, (
        f"FFmpeg command line length exceeds Windows 32,767 character limit! "
        f"Length was {cmd_len} characters for N={n_files} files (exceeded by {cmd_len - 32767} chars). "
        f"Application failed to paginate or generate a filter_complex_script."
    )


@pytest.mark.timing
def test_building_a_command_for_many_files_is_quick(tmp_path: Path):
    """Building a command for many files is quick.

    Earlier: Sequential ffprobe execution in build_merge_command freezes execution."""
    n_files = 300
    files: list[Path] = []
    for i in range(n_files):
        p = tmp_path / f"tiny_{i:04d}.wav"
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(44100)
            wf.writeframes(b"\x00\x00" * 441)  # 0.01 sec
        files.append(p)

    out = tmp_path / "merged_out.wav"

    t0 = time.time()
    cmd = build_merge_command(
        MergeTaskConfig(
            input_paths=tuple(files),
            output_path=out,
        )
    )
    elapsed = time.time() - t0

    # A responsive application must construct task configurations without blocking for multiple seconds
    assert elapsed < 3.0, (
        f"Task construction froze thread for {elapsed:.2f} seconds probing {n_files} files sequentially! "
        f"Expected < 3.0s."
    )


@pytest.mark.timing
def test_ffmpeg_joins_300_files_quickly(tmp_path: Path):
    """FFmpeg concat demuxer itself processes 300 files fast and correctly."""
    n_files = 300
    files: list[Path] = []
    for i in range(n_files):
        p = tmp_path / f"tiny_{i:04d}.wav"
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(44100)
            wf.writeframes(b"\x00\x00" * 4410)  # 0.1 sec
        files.append(p)

    out = tmp_path / "merged_300.wav"
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out))

    t0 = time.time()
    res = subprocess.run(cmd.args, capture_output=True, text=True)
    ffmpeg_duration = time.time() - t0

    assert res.returncode == 0
    assert ffmpeg_duration < 3.0, f"FFmpeg execution took {ffmpeg_duration:.2f}s"
    assert out.is_file()

    meta = probe_media_file(out)
    expected_dur = n_files * 0.1
    assert abs(meta.duration - expected_dur) < 0.2


class TestCreateProcessCommandLineLimit:
    """E7: Windows CreateProcess limit of 32,767 characters measurement."""

    def test_a_merge_of_350_files_fits_the_windows_command_line(self, tmp_path: Path) -> None:
        """Measures CreateProcess limit for merge filter_complex and checks application behavior."""
        # 350 real (tiny) WAVs with long Windows absolute paths (over 95 chars):
        # a merge input must be readable by the prober.
        fake_paths = [
            write_wav(tmp_path / "Podcasts" / "Project_Interviews_2026_10_28" / f"Session_Track_{i:04d}.wav")
            for i in range(350)
        ]

        # Forced filter_complex merge
        merge_cfg = MergeTaskConfig(
            input_paths=tuple(fake_paths),
            output_path=tmp_path / "merged_huge.mp3",
            target_format="mp3",
            use_filter_complex=True,
        )

        # The one-"-i"-per-file form of this merge exceeds the
        # CreateProcess limit; the command the application builds must fit and start.
        old_graph = "".join(f"[{i}:a]" for i in range(len(fake_paths))) + f"concat=n={len(fake_paths)}:v=0:a=1[aout]"
        naive_len = len(subprocess.list2cmdline(
            ["ffmpeg"] + [a for p in fake_paths for a in ("-i", str(p))] + ["-filter_complex", old_graph]
        ))
        assert naive_len > 32767, f"Precondition: {naive_len} chars did not exceed 32767"

        cmd = build_merge_command(merge_cfg, temp_dir=tmp_path)
        full_cmd_line = subprocess.list2cmdline(cmd.args)
        cmd_len = len(full_cmd_line)
        assert cmd_len < 32767, f"Command length {cmd_len} still exceeds 32767 chars"

        proc = QProcess()
        proc.start(cmd.args[0], cmd.args[1:])
        started = proc.waitForStarted(5000)
        err = proc.error()
        proc.kill()
        proc.waitForFinished(5000)
        assert started, f"QProcess failed to start a {cmd_len}-char command: {err}"
