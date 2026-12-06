"""Tests for process execution utilities, hidden window flags, and subprocess caching."""

from __future__ import annotations

import logging
from pathlib import Path
import subprocess
import sys
import pytest

from stitchcut.core.audio_metadata import (
    clear_probe_cache,
    get_probe_cache_size,
    probe_media_file,
)
import stitchcut.core.process_utils as process_utils
from stitchcut.core.process_utils import (
    get_process_count,
    hidden_run_kwargs,
    run_process,
)
import stitchcut.ui.settings_view as settings_view
from stitchcut.ui.settings_view import SettingsView


def test_hidden_run_kwargs_flags() -> None:
    """Verifies that hidden_run_kwargs returns CREATE_NO_WINDOW and SW_HIDE on Windows."""
    kwargs = hidden_run_kwargs()
    if sys.platform == "win32":
        assert "creationflags" in kwargs
        assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        assert "startupinfo" in kwargs
        si = kwargs["startupinfo"]
        assert isinstance(si, subprocess.STARTUPINFO)
        assert si.dwFlags & subprocess.STARTF_USESHOWWINDOW
        assert si.wShowWindow == subprocess.SW_HIDE
    else:
        assert kwargs == {}


def test_run_process_logs_debug_and_increments_counter(caplog: pytest.LogCaptureFixture, monkeypatch) -> None:
    """Verifies that run_process logs DEBUG info with caller and increments the process counter."""
    monkeypatch.setattr(process_utils, "_PROCESS_COUNTER", 0)
    start_count = get_process_count()

    with caplog.at_level(logging.DEBUG):
        res = run_process([sys.executable, "-c", "print('hello_hidden')"], capture_output=True, text=True)

    assert res.returncode == 0
    assert "hello_hidden" in res.stdout
    assert get_process_count() == start_count + 1

    # Check caller logging in caplog
    log_text = caplog.text
    assert f"[Process #{start_count + 1}] Launching:" in log_text
    assert "test_helper_processes.py" in log_text


def test_ffprobe_cache_prevents_duplicate_process_launches(tmp_path: Path, make_synthetic_audio, monkeypatch) -> None:
    """Verifies that subsequent probings of the same media file hit cache and do NOT spawn processes."""
    clear_probe_cache()
    monkeypatch.setattr(process_utils, "_PROCESS_COUNTER", 0)

    # Generate a synthetic MP3 file
    mp3_file = make_synthetic_audio("cached_sample.mp3", duration_sec=1.0)
    assert mp3_file.exists()

    # 1. First probe should execute ffprobe process
    initial_count = get_process_count()
    meta1 = probe_media_file(mp3_file)
    count_after_first = get_process_count()
    assert count_after_first == initial_count + 1
    assert get_probe_cache_size() >= 1

    # 2. Second probe of the same file MUST NOT launch any process
    meta2 = probe_media_file(mp3_file)
    count_after_second = get_process_count()
    assert count_after_second == count_after_first, "Second probing launched a subprocess instead of using cache!"

    # 3. Third probe using another Path instance pointing to the same file
    meta3 = probe_media_file(Path(str(mp3_file)))
    count_after_third = get_process_count()
    assert count_after_third == count_after_first

    assert meta1.duration == meta2.duration == meta3.duration
    assert meta1.size_bytes == meta2.size_bytes == meta3.size_bytes


def test_settings_view_tools_verify_cache(tmp_path: Path, monkeypatch) -> None:
    """Verifies that SettingsView verifies FFmpeg/FFprobe binaries once and caches the result."""
    from stitchcut.services.workspace import AppSettings
    monkeypatch.setattr(settings_view, "_TOOL_VERIFY_CACHE", {})
    monkeypatch.setattr(process_utils, "_PROCESS_COUNTER", 0)

    sv = SettingsView(settings=AppSettings())

    # 1. First verify click launches processes
    initial_count = get_process_count()
    sv.btn_test_tools.click()
    count_after_first = get_process_count()
    # It launches ffmpeg -version and ffprobe -version (2 processes)
    assert count_after_first == initial_count + 2

    # 2. Second verify click with same paths uses cache
    sv.btn_test_tools.click()
    count_after_second = get_process_count()
    assert count_after_second == count_after_first, "SettingsView re-probed tool versions instead of using cache!"
