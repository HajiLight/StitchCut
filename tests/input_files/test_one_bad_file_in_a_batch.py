"""One damaged file among many: the dash is at that file only.

Python's wave module raises RuntimeError for some damaged headers.  It went past the handlers and
ended the probe of the whole batch, so all files in the list lost their details.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_files_batch_worker, probe_wav_fast
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

DAMAGED = {
    "chunks_repeated": b"RIFF....WAVEjunk" * 20,
    "huge_chunk": b"RIFF\x00\x00\x00\x00WAVEjunk\xff\xff\xff\xff",
    "header_only": b"RIFF",
    "no_channels": (
        b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x00\x00"
        + struct.pack("<IIHH", 44100, 88200, 4, 16) + b"data\x00\x00\x00\x00"
    ),
    "zero_block": (
        b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x02\x00"
        + struct.pack("<IIHH", 0, 0, 0, 0) + b"data\x00\x00\x00\x00"
    ),
}


def mp3(path: Path) -> Path:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=440:d=0.3", str(path)], check=True, timeout=60)
    return path


@pytest.mark.parametrize("name", DAMAGED)
def test_the_fast_wav_reader_answers_none_for_a_damaged_file(tmp_path, name):
    bad = tmp_path / "bad.wav"
    bad.write_bytes(DAMAGED[name])
    assert probe_wav_fast(bad) is None


@pytest.mark.parametrize("name", DAMAGED)
def test_the_batch_keeps_the_good_files(tmp_path, name):
    good = [mp3(tmp_path / "g1.mp3"), mp3(tmp_path / "g2.mp3")]
    bad = tmp_path / "bad.wav"
    bad.write_bytes(DAMAGED[name])
    result = probe_media_files_batch_worker([good[0], bad, good[1]])
    assert result[good[0]] is not None and result[good[1]] is not None
    assert result[bad] is None


def test_the_table_has_a_dash_only_at_the_damaged_file(tmp_path):
    good = [mp3(tmp_path / "g1.mp3"), mp3(tmp_path / "g2.mp3")]
    bad = tmp_path / "bad.wav"
    bad.write_bytes(DAMAGED["chunks_repeated"])
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))

    view.add_files([good[0], bad, good[1]])
    wait_for_merge_files(view)

    assert [view.table_files.item(row, 3).text() for row in range(3)] == ["mp3", "-", "mp3"]
    # With the damaged file in the list the merge stays blocked; without it the rest works.
    assert not view.btn_merge_now.isEnabled()
    view.set_files(good)
    wait_for_merge_files(view)
    assert view.btn_merge_now.isEnabled()
