"""Adding files keeps the chosen sorting."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable

import pytest
from PySide6.QtWidgets import QApplication

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files

AudioFactory = Callable[[str, float, int, int, str], Path]


@pytest.fixture
def make_synthetic_media(tmp_path: Path) -> AudioFactory:
    """Helper creating real media files (audio or video) using FFmpeg."""

    def _create(
        filename: str,
        duration_sec: float = 1.0,
        sample_rate: int = 44100,
        channels: int = 2,
        codec: str = "pcm_s16le",
    ) -> Path:
        out_path = tmp_path / filename
        out_path.parent.mkdir(parents=True, exist_ok=True)
        ext = out_path.suffix.lower()

        if ext in (".mp4", ".mkv", ".mov", ".webm"):
            # Synthetic video
            if channels > 0:
                # Video with audio
                cmd = [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", f"testsrc=duration={duration_sec}:size=320x240:rate=30",
                    "-f", "lavfi", "-i", f"sine=frequency=1000:sample_rate={sample_rate}:duration={duration_sec}",
                    "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac",
                    str(out_path),
                ]
            else:
                # Silent video (NO audio stream)
                cmd = [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", f"testsrc=duration={duration_sec}:size=320x240:rate=30",
                    "-c:v", "libx264", "-preset", "ultrafast",
                    str(out_path),
                ]
        else:
            # Synthetic audio
            layout = "stereo" if channels == 2 else ("mono" if channels == 1 else f"{channels}c")
            cmd = [
                "ffmpeg", "-y",
                "-f", "lavfi",
                "-i", f"sine=frequency=1000:sample_rate={sample_rate}:duration={duration_sec}",
                "-ar", str(sample_rate),
                "-ac", str(channels),
            ]
            if ext == ".flac":
                cmd.extend(["-c:a", "flac"])
            elif ext == ".mp3":
                cmd.extend(["-c:a", "libmp3lame", "-b:a", "128k"])
            elif ext == ".m4a":
                cmd.extend(["-c:a", "aac", "-b:a", "128k"])
            else:
                cmd.extend(["-c:a", codec])
            cmd.append(str(out_path))

        res = subprocess.run(cmd, capture_output=True, text=True)
        assert res.returncode == 0, f"FFmpeg failed creating {filename}: {res.stderr}"
        return out_path

    return _create


class TestMergeListSorting:
    """Attacks MergeView.add_files: adding files while sort mode is non-manual must maintain sort order."""

    def test_add_files_preserves_active_sorting_order(
        self, make_synthetic_media: AudioFactory, tmp_path: Path
    ) -> None:
        qm = QueueManager(config_dir=tmp_path)
        mv = MergeView(queue_manager=qm)
        mv.show()
        QApplication.processEvents()

        b_file = make_synthetic_media("b_track.wav", duration_sec=1.0)
        c_file = make_synthetic_media("c_track.wav", duration_sec=1.0)
        a_file = make_synthetic_media("a_track.wav", duration_sec=1.0)

        mv.set_files([b_file, c_file])
        wait_for_merge_files(mv)
        alpha_idx = mv.combo_sort.findData("alpha")
        mv.combo_sort.setCurrentIndex(alpha_idx)
        QApplication.processEvents()

        # Add a_file. With alpha sort active, a_file must be sorted to index 0!
        mv.add_files([a_file])
        wait_for_merge_files(mv)
        QApplication.processEvents()

        file_names = [f.name for f in mv.get_files()]
        assert file_names == ["a_track.wav", "b_track.wav", "c_track.wav"], (
            f"Active sort is 'alpha', but added file was not sorted! Order: {file_names}"
        )
        mv.close()
