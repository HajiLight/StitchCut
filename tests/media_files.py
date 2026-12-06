"""Small real media files for tests that only need a readable input.

A merge input must be readable by ffprobe (an unreadable file stops the merge), so
tests that are about the shape of the command still use real, tiny files.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import wave


def write_wav(path: Path, seconds: float = 0.05, rate: int = 8000, channels: int = 1) -> Path:
    """Writes a valid PCM16 WAV (silence) readable by both ``wave`` and ffprobe."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * channels * int(rate * seconds))
    return path


def write_mp4(path: Path, seconds: float = 0.2) -> Path:
    """Writes a tiny H.264 + AAC MP4 with real FFmpeg."""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc=size=64x64:rate=10:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
        timeout=120,
    )
    return path
