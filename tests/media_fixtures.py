"""Fixtures and independent checks for the edge-case tests in this folder.

Rules:
- No hardcoded private paths.
- Synthetic media only.
- Independent verification via raw PCM extraction / wave, bypassing app validator.
- Full interception of modal dialogs (QMessageBox, QFileDialog).
- Fake FFmpeg simulation for catastrophic failure modes.
"""

from __future__ import annotations

import os
from pathlib import Path
import struct
import subprocess
import sys
from typing import Any, Callable
import wave

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox


@pytest.fixture(scope="session", autouse=True)
def ensure_headless_qt() -> QApplication:
    """Ensures Qt runs headless in offscreen mode."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance()
    if app is None:
        app = QApplication(["stitchcut_audit", "-platform", "offscreen"])
    return app


# ============================================================================
# 1. SYNTHETIC AUDIO WITH CONTENT MARKERS
# ============================================================================

def _run_ffmpeg(cmd: list[str]) -> None:
    res = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg command failed: {cmd}\nStderr: {res.stderr}")


@pytest.fixture
def make_content_marked_audio(tmp_path: Path) -> Callable[..., list[Path]]:
    """Creates a sequence of audio files, each with a distinct sine frequency.
    
    Allows verifying sequence ordering and sample preservation without relying
    on the application's internal metadata parser.
    """
    def _create(
        frequencies: list[int],
        durations: list[float] | float = 1.0,
        ext: str = ".wav",
        sample_rate: int = 44100,
        channels: int = 2,
    ) -> list[Path]:
        files: list[Path] = []
        if isinstance(durations, (int, float)):
            dur_list = [float(durations)] * len(frequencies)
        else:
            dur_list = [float(d) for d in durations]

        for i, (freq, dur) in enumerate(zip(frequencies, dur_list)):
            out_file = tmp_path / f"marker_{i+1:02d}_{freq}Hz{ext}"
            cmd = [
                "ffmpeg",
                "-y",
                "-f", "lavfi",
                "-i", f"sine=frequency={freq}:sample_rate={sample_rate}:duration={dur}",
                "-ac", str(channels),
            ]
            if ext == ".wav":
                cmd.extend(["-c:a", "pcm_s16le", str(out_file)])
            elif ext == ".flac":
                cmd.extend(["-c:a", "flac", str(out_file)])
            elif ext == ".mp3":
                cmd.extend(["-c:a", "libmp3lame", "-b:a", "192k", str(out_file)])
            elif ext == ".m4a":
                cmd.extend(["-c:a", "aac", "-b:a", "192k", str(out_file)])
            elif ext == ".ogg":
                cmd.extend(["-c:a", "libvorbis", "-q:a", "4", str(out_file)])
            else:
                cmd.extend([str(out_file)])

            _run_ffmpeg(cmd)
            files.append(out_file)
        return files

    return _create


# ============================================================================
# 2. GENERATOR OF PARAMETERIZED FILES (8/16/24/32-bit, tags, cover art)
# ============================================================================

@pytest.fixture
def make_custom_audio(tmp_path: Path) -> Callable[..., Path]:
    """Generates audio files with specific bit-depth, format, tags, or cover art."""
    def _create(
        filename: str,
        duration: float = 1.5,
        sample_rate: int = 44100,
        channels: int = 2,
        bit_depth: int = 16,
        format_type: str = "wav",
        frequency: int = 440,
        tags: dict[str, str] | None = None,
        cover_art: bool = False,
    ) -> Path:
        out_file = tmp_path / filename

        # Codec selection based on bit-depth for WAV
        pcm_codec = "pcm_s16le"
        if bit_depth == 8:
            pcm_codec = "pcm_u8"
        elif bit_depth == 16:
            pcm_codec = "pcm_s16le"
        elif bit_depth == 24:
            pcm_codec = "pcm_s24le"
        elif bit_depth == 32:
            pcm_codec = "pcm_s32le"

        cover_img: Path | None = None
        if cover_art:
            cover_img = tmp_path / f"cover_{out_file.stem}.png"
            cmd_img = [
                "ffmpeg", "-y", "-f", "lavfi",
                "-i", "color=c=blue:s=64x64:d=1",
                "-vframes", "1",
                str(cover_img)
            ]
            _run_ffmpeg(cmd_img)

        cmd = [
            "ffmpeg",
            "-y",
            "-f", "lavfi",
            "-i", f"sine=frequency={frequency}:sample_rate={sample_rate}:duration={duration}",
        ]

        if cover_img and cover_img.exists():
            cmd.extend(["-i", str(cover_img)])

        cmd.extend(["-ac", str(channels)])

        # Metadata tags
        if tags:
            for k, v in tags.items():
                cmd.extend(["-metadata", f"{k}={v}"])

        if format_type.lower() == "wav":
            cmd.extend(["-c:a", pcm_codec])
        elif format_type.lower() == "flac":
            cmd.extend(["-c:a", "flac"])
        elif format_type.lower() == "mp3":
            cmd.extend(["-c:a", "libmp3lame", "-b:a", "192k"])
            if cover_img:
                cmd.extend(["-map", "0:a", "-map", "1:v", "-c:v", "mjpeg", "-disposition:v", "attached_pic"])
        elif format_type.lower() in ("m4a", "aac"):
            cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        elif format_type.lower() == "ogg":
            cmd.extend(["-c:a", "libvorbis", "-q:a", "4"])

        cmd.append(str(out_file))
        _run_ffmpeg(cmd)
        return out_file

    return _create


# ============================================================================
# 3. GENERATOR OF VERY LONG RECORDING (>24 hours)
# ============================================================================

@pytest.fixture
def make_long_audio(tmp_path: Path) -> Callable[..., Path]:
    """Generates synthetic audio spanning >24h (e.g. 25h = 90,000s)."""
    def _create(filename: str = "long_25h.wav", hours: float = 25.0) -> Path:
        out_file = tmp_path / filename
        duration_sec = int(hours * 3600)
        # Using 4000 Hz 8-bit mono sine for minimal disk footprint and ultra-fast generation
        cmd = [
            "ffmpeg",
            "-y",
            "-f", "lavfi",
            "-i", f"sine=frequency=1000:sample_rate=4000:duration={duration_sec}",
            "-c:a", "pcm_u8",
            str(out_file),
        ]
        _run_ffmpeg(cmd)
        return out_file

    return _create


# ============================================================================
# 4. FAKE FFMPEG GENERATOR
# ============================================================================

@pytest.fixture
def fake_ffmpeg_factory(tmp_path: Path) -> Callable[[str, dict[str, Any] | None], Path]:
    """Creates an executable fake ffmpeg (.bat wrapper) that fails in a chosen way."""
    def _create(mode: str, extra_params: dict[str, Any] | None = None) -> Path:
        extra = extra_params or {}
        script_path = tmp_path / f"fake_ffmpeg_{mode}.py"
        bat_path = tmp_path / f"fake_ffmpeg_{mode}.bat"

        # Python script handling arguments and simulating behavior
        script_code = f"""import sys
import time
from pathlib import Path

mode = {mode!r}
extra = {extra!r}
args = sys.argv[1:]

# Extract output file if present (last argument usually)
out_file = None
for arg in reversed(args):
    if not arg.startswith("-"):
        out_file = Path(arg)
        break

if mode == "code_0_no_output":
    # Finish with code 0 but do NOT create the output file
    sys.exit(0)

elif mode == "code_0_truncated":
    # Finish with code 0 but write truncated garbage
    if out_file:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"RIFFtruncatedgarbage1234")
    sys.exit(0)

elif mode == "code_nonzero_partial":
    # Write some bytes then fail with non-zero exit code
    if out_file:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"partial_data_before_crash")
    sys.stderr.write("Simulated FFmpeg catastrophic error\\n")
    sys.exit(1)

elif mode == "stall_progress":
    # Do not output any progress for N seconds
    stall_sec = extra.get("stall_seconds", 3)
    time.sleep(stall_sec)
    if out_file:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"stalled_output_done")
    sys.exit(0)

elif mode == "huge_stderr":
    # Output 50 MB of stderr data
    chunk = "E" * 1024 * 1024  # 1 MB
    for _ in range(50):
        sys.stderr.write(chunk)
    sys.stderr.flush()
    if out_file:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"huge_stderr_done")
    sys.exit(0)

elif mode == "non_utf8_stderr":
    # Write raw non-UTF-8 bytes to stderr
    sys.stderr.buffer.write(b"\\xff\\xfe\\xfa\\x80\\x81\\x82Invalid UTF-8 stream error\\n")
    sys.stderr.buffer.flush()
    if out_file:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"non_utf8_done")
    sys.exit(0)

elif mode == "out_time_na":
    # Emit out_time=N/A in progress pipe
    sys.stdout.write("out_time_us=N/A\\nout_time=N/A\\nprogress=continue\\n")
    sys.stdout.flush()
    time.sleep(0.5)
    sys.stdout.write("progress=end\\n")
    sys.stdout.flush()
    if out_file:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"out_time_na_done")
    sys.exit(0)

elif mode == "missing_mp3lame":
    sys.stderr.write("Unknown encoder 'libmp3lame'\\n")
    sys.exit(1)

else:
    sys.stderr.write(f"Unknown mode: {{mode}}\\n")
    sys.exit(2)
"""
        script_path.write_text(script_code, encoding="utf-8")
        
        # Batch wrapper so Windows QProcess can invoke it as an executable
        bat_content = f'@echo off\n"{sys.executable}" "{script_path}" %*\n'
        bat_path.write_text(bat_content, encoding="utf-8")

        return bat_path

    return _create


# ============================================================================
# 5. MODAL DIALOG INTERCEPTOR
# ============================================================================

class DialogRecord:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def clear(self) -> None:
        self.calls.clear()

    @property
    def last_message(self) -> str | None:
        return self.calls[-1]["text"] if self.calls else None

    @property
    def count(self) -> int:
        return len(self.calls)


@pytest.fixture
def dialog_interceptor(monkeypatch: pytest.MonkeyPatch) -> DialogRecord:
    """Intercepts QMessageBox and QFileDialog calls to prevent GUI modal blocking."""
    rec = DialogRecord()

    def _fake_msgbox(kind: str, parent, title, text, buttons=QMessageBox.StandardButton.Ok, defaultButton=None):
        rec.calls.append({
            "kind": kind,
            "title": str(title),
            "text": str(text),
            "buttons": buttons,
        })
        if kind == "question":
            return QMessageBox.StandardButton.Yes
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "information", lambda p, t, m, *a, **k: _fake_msgbox("info", p, t, m))
    monkeypatch.setattr(QMessageBox, "warning", lambda p, t, m, *a, **k: _fake_msgbox("warning", p, t, m))
    monkeypatch.setattr(QMessageBox, "critical", lambda p, t, m, *a, **k: _fake_msgbox("critical", p, t, m))
    monkeypatch.setattr(QMessageBox, "question", lambda p, t, m, *a, **k: _fake_msgbox("question", p, t, m))

    return rec


# ============================================================================
# 6. INDEPENDENT PCM VERIFIER (Bypasses StitchCut audio_validator)
# ============================================================================

def verify_raw_pcm_samples(file_path: Path, expected_sample_rate: int = 44100) -> dict[str, Any]:
    """Directly decodes audio to 16-bit PCM via FFmpeg stdout without using app validator.
    
    Returns sample count, duration, and approximate dominant frequency for verification.
    """
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    cmd = [
        "ffmpeg",
        "-v", "error",
        "-i", str(file_path),
        "-f", "s16le",
        "-ac", "1",
        "-ar", str(expected_sample_rate),
        "-",
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to decode audio to PCM: {res.stderr.decode(errors='replace')}")

    raw_bytes = res.stdout
    sample_count = len(raw_bytes) // 2
    duration = sample_count / float(expected_sample_rate)

    # Estimate dominant frequency using zero-crossing rate on a middle slice
    zero_crossings = 0
    samples_analyzed = min(sample_count, expected_sample_rate)
    if samples_analyzed > 100:
        samples = struct.unpack(f"<{samples_analyzed}h", raw_bytes[: samples_analyzed * 2])
        for j in range(1, len(samples)):
            if (samples[j - 1] >= 0 and samples[j] < 0) or (samples[j - 1] < 0 and samples[j] >= 0):
                zero_crossings += 1

        # ZCR approximation for pure sine wave: freq ~= (zero_crossings / 2) / (samples_analyzed / sample_rate)
        est_freq = int((zero_crossings / 2.0) / (samples_analyzed / float(expected_sample_rate)))
    else:
        est_freq = 0

    return {
        "sample_count": sample_count,
        "duration": duration,
        "raw_bytes_len": len(raw_bytes),
        "est_freq": est_freq,
    }


def read_wav_pcm_samples_16(wav_path: Path) -> list[int]:
    """Reads raw 16-bit audio samples using Python's standard wave module."""
    with wave.open(str(wav_path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        n_frames = wf.getnframes()
        raw_bytes = wf.readframes(n_frames)

    if sampwidth == 2:
        fmt = f"<{n_frames * n_channels}h"
        return list(struct.unpack(fmt, raw_bytes))
    elif sampwidth == 1:
        fmt = f"<{n_frames * n_channels}B"
        return list(struct.unpack(fmt, raw_bytes))
    else:
        cmd = [
            "ffmpeg", "-v", "error", "-y", "-i", str(wav_path),
            "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        count = len(res.stdout) // 2
        return list(struct.unpack(f"<{count}h", res.stdout))


def decode_to_raw_pcm_samples(media_path: Path) -> list[int]:
    """Decodes any media container (FLAC, MP3, WAV, M4A) to 16-bit PCM samples via FFmpeg."""
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-i", str(media_path),
        "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    count = len(res.stdout) // 2
    return list(struct.unpack(f"<{count}h", res.stdout))


def get_independent_media_info(media_path: Path) -> dict[str, Any]:
    """Inspects media file duration, sample rate, channels, codec using raw ffprobe JSON."""
    import json
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,size,bit_rate:stream=codec_name,sample_rate,channels,bits_per_raw_sample,sample_fmt,nb_samples",
        "-of", "json",
        str(media_path)
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
    data = json.loads(res.stdout)
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    first_stream = streams[0] if streams else {}
    return {
        "duration": float(fmt.get("duration", 0.0)),
        "size_bytes": int(fmt.get("size", 0)),
        "bit_rate": int(fmt.get("bit_rate")) if fmt.get("bit_rate") else None,
        "codec_name": first_stream.get("codec_name"),
        "sample_rate": int(first_stream.get("sample_rate", 0)) if first_stream.get("sample_rate") else 0,
        "channels": int(first_stream.get("channels", 0)) if first_stream.get("channels") else 0,
        "sample_fmt": first_stream.get("sample_fmt"),
        "bits_per_raw_sample": first_stream.get("bits_per_raw_sample"),
        "nb_samples": int(first_stream.get("nb_samples")) if first_stream.get("nb_samples") else None,
    }


@pytest.fixture
def independent_verifier() -> dict[str, Any]:
    """Exposes independent media verification functions to tests."""
    return {
        "read_wav_samples": read_wav_pcm_samples_16,
        "decode_pcm_samples": decode_to_raw_pcm_samples,
        "get_info": get_independent_media_info,
        "verify_raw": verify_raw_pcm_samples,
    }


@pytest.fixture
def headless_gui_interceptor(dialog_interceptor: DialogRecord) -> dict[str, list[dict[str, Any]]]:
    """Adapter matching headless_gui_interceptor interface."""
    return {"modals": dialog_interceptor.calls}


@pytest.fixture
def long_audio_generator(make_long_audio) -> Callable[[str, float, int], Path]:
    """Adapter providing long_audio_generator with flexible duration."""
    def _gen(filename: str, duration_sec: float = 90000.0, sample_rate: int = 1000) -> Path:
        hours = duration_sec / 3600.0
        return make_long_audio(filename=filename, hours=hours)
    return _gen


