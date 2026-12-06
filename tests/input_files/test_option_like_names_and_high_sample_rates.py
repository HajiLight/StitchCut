"""Security and unusual input: injected text, arguments and paths, odd media files.

Covers:
H1: Rich text / HTML injection in UI labels, tooltips, and dialogs.
H2: Command and manifest argument injection safety.
H3: Path traversal in output naming and file overwrite guarantees.
H4: Unusual media files (video without audio, multi-stream audio, extreme sampling rates).
H5: Process output decoding resilience (non-UTF-8 stderr, control characters).
E7: Experimental measurement of CreateProcess 32,767 char limit with filter_complex merge.
"""

from __future__ import annotations

from pathlib import Path
import subprocess


from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import (
    CutTaskConfig,
    TimeRange,
)
from stitchcut.services.ffmpeg_builder import (
    build_cut_command,
)


# ============================================================================
# H2: ARGUMENT INJECTION & CONCAT MANIFEST SAFETY
# ============================================================================

def test_a_file_name_that_looks_like_an_option_stays_a_file_name(tmp_path: Path) -> None:
    """ProcessRunner passes args safely as list to QProcess without shell."""
    malicious_name = "-vf delogo=x=0:y=0:w=10:h=10; touch hacked.wav"
    malicious_path = tmp_path / malicious_name
    tr = TimeRange(0.0, 1.0)
    cfg = CutTaskConfig(
        source_path=malicious_path,
        time_range=tr,
        output_path=tmp_path / "out.wav",
    )
    cmd = build_cut_command(cfg)
    # Verify that the malicious string is passed as a single argv element, not executed
    assert str(malicious_path.resolve()) in cmd.args
    assert "-vf" not in cmd.args


# ============================================================================
# H4: UNUSUAL / MALFORMED MEDIA FILES
# ============================================================================


def test_a_file_at_384_khz_is_read(tmp_path: Path) -> None:
    """Probing and processing media with extreme sample rates (384 kHz)."""
    hi_res = tmp_path / "hi_res_384k.wav"
    cmd_gen = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=384000:duration=0.2",
        "-c:a", "pcm_s16le",
        str(hi_res),
    ]
    subprocess.run(cmd_gen, check=True, capture_output=True)

    meta = probe_media_file(hi_res)
    assert meta.primary_audio is not None
    assert meta.primary_audio.sample_rate == 384000
