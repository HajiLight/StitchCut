"""Files are copied together only when the header of the first file decodes all of them.

A stream copy keeps the decoder header of the first file for every packet.  Files with the
same codec, rate and channels can still need another header: HE-AAC (SBR) next to AAC-LC.
Copied, such a mixture got the label "Compatible" and then ended in an FFmpeg error or a
result of the wrong length.

FFmpeg has no HE-AAC encoder, so the HE-AAC file here is a real AAC file of 22.05 kHz whose
audio config is changed in one byte to the explicit SBR signal (44.1 kHz with SBR); FFmpeg
decodes it as HE-AAC.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioStreamInfo, can_join_by_copy
from tests.merge.test_merge_mixed_params_content import AMP, decode, fragment_tone, merge_through_ui

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

TONE_16BIT = AMP * 32768
LOSSY_TOL = 0.10
# AudioSpecificConfig FFmpeg writes for AAC-LC, 22.05 kHz stereo, with "no SBR" at the end,
# and the same config with SBR at 44.1 kHz.
LC_22K_CONFIG = bytes.fromhex("139056e500")
HE_44K_CONFIG = bytes.fromhex("139056e5a0")


def aac(path: Path, freq: float, rate: int = 44100, seconds: float = 1.0) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc={AMP}*sin(2*PI*{freq}*t)|{AMP}*sin(2*PI*{freq}*t):s={rate}:c=stereo:d={seconds}",
         "-c:a", "aac", "-b:a", "128k", str(path)],
        check=True, timeout=120,
    )
    return path


def he_aac(path: Path, freq: float) -> Path:
    """A 22.05 kHz AAC file whose header says HE-AAC at 44.1 kHz."""
    aac(path, freq, rate=22050)
    data = path.read_bytes()
    assert data.count(LC_22K_CONFIG) == 1
    path.write_bytes(data.replace(LC_22K_CONFIG, HE_44K_CONFIG))
    audio = probe_media_file(path).primary_audio
    assert (audio.codec_name, audio.sample_rate, audio.channels) == ("aac", 44100, 2)
    return path


@pytest.mark.parametrize("he_first", [False, True])
def test_he_aac_next_to_aac_lc_is_encoded_again_with_both_files_whole(tmp_path, he_first):
    lc = aac(tmp_path / "lc.m4a", 440.0)
    he = he_aac(tmp_path / "he.m4a", 1000.0)
    files = [he, lc] if he_first else [lc, he]
    streams = [probe_media_file(f).primary_audio for f in files]
    assert not can_join_by_copy(streams), "HE-AAC and AAC-LC need different decoder headers"

    done = merge_through_ui(files, tmp_path / "out")

    assert "Compatible" not in done.view.lbl_compatibility.text()
    dec = decode(done.output)
    assert abs(dec.frames - 2 * 44100) < 2048, dec.frames
    freqs = [1000.0, 440.0] if he_first else [440.0, 1000.0]
    for i, freq in enumerate(freqs):
        tone = fragment_tone(dec, 0, freq, i + 0.05, i + 0.95)
        assert abs(tone - TONE_16BIT) < TONE_16BIT * LOSSY_TOL, (i, freq, tone)


def test_equal_aac_lc_files_still_join_by_copy(tmp_path):
    files = [aac(tmp_path / "a.m4a", 440.0), aac(tmp_path / "b.m4a", 1000.0)]
    assert can_join_by_copy(probe_media_file(f).primary_audio for f in files)


@pytest.mark.parametrize(("first", "second", "same"), [
    # The same AAC-LC config, written in 2 bytes (e.g. by Apple's encoder) and by FFmpeg.
    ("1210", "121056e500", True),
    ("139056e500", "139056e5a0", False),
    # HE-AAC told by its object type and by the extension after an AAC-LC config.
    ("2b920800", "139056e5a0", True),
])
def test_aac_configs_are_compared_by_what_they_mean(first, second, same):
    streams = [
        AudioStreamInfo(index=0, codec_name="aac", sample_rate=44100, channels=2, extradata=bytes.fromhex(config), profile="LC")
        for config in (first, second)
    ]
    assert can_join_by_copy(streams) is same


# --------------------------------------------------------------------------- #
# Opus: the output gain of the header (OpusHead), set by tools that level loudness
# --------------------------------------------------------------------------- #

def _ogg_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


def opus(path: Path, freq: float, gain_db: float = 0.0, seconds: float = 2.0) -> Path:
    """A real libopus file; a gain is written into its header as a loudness tool does."""
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc={AMP}*sin(2*PI*{freq}*t)|{AMP}*sin(2*PI*{freq}*t):s=48000:c=stereo:d={seconds}",
         "-c:a", "libopus", "-b:a", "128k", str(path)],
        check=True, timeout=120,
    )
    if gain_db:
        data = bytearray(path.read_bytes())
        head = data.index(b"OpusHead")
        data[head + 16 : head + 18] = int(round(gain_db * 256)).to_bytes(2, "little", signed=True)
        segments = data[26]
        page_end = 27 + segments + sum(data[27 : 27 + segments])
        page = bytearray(data[:page_end])
        page[22:26] = b"\0\0\0\0"
        data[22:26] = _ogg_crc(page).to_bytes(4, "little")
        path.write_bytes(bytes(data))
    return path


@pytest.mark.parametrize("quiet_first", [False, True])
def test_opus_with_another_output_gain_keeps_the_level_of_each_file(tmp_path, quiet_first):
    loud = opus(tmp_path / "loud.opus", 440.0)
    quiet = opus(tmp_path / "quiet.opus", 1000.0, gain_db=-6.0)
    files = [quiet, loud] if quiet_first else [loud, quiet]
    assert not can_join_by_copy(probe_media_file(f).primary_audio for f in files)

    done = merge_through_ui(files, tmp_path / "out")

    assert "Compatible" not in done.view.lbl_compatibility.text()
    dec = decode(done.output)
    levels = {440.0: TONE_16BIT, 1000.0: TONE_16BIT * 10 ** (-6 / 20)}
    for i, f in enumerate(files):
        freq = 440.0 if f == loud else 1000.0
        start = 2 * i
        tone = fragment_tone(dec, 0, freq, start + 0.1, start + 1.9)
        assert abs(tone - levels[freq]) < levels[freq] * LOSSY_TOL, (f.name, tone, levels[freq])


def test_opus_with_the_same_output_gain_still_joins_by_copy(tmp_path):
    files = [opus(tmp_path / "a.opus", 440.0, -6.0), opus(tmp_path / "b.opus", 1000.0, -6.0)]
    assert can_join_by_copy(probe_media_file(f).primary_audio for f in files)
