"""Paths over 259 characters on Windows without long paths are refused before the work, with the reason.

Without long paths turned on (LongPathsEnabled = 0, the Windows default) such a path is "not
found" for the program, while FFmpeg handles it itself.  So FFmpeg did all the work, and only
the check and saving of the result failed, with "the folder is not available" (Stage 9, from R-32).

The computer of the author has long paths on, and the registry is not touched.  The program is
run instead in a copy of python.exe whose manifest does not declare long paths: Windows gives
such a process the old limit whatever the registry says.  Everything else is real: the tabs,
the queue, FFmpeg, the files on disk.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from stitchcut.core.error_text import describe_os_error
from stitchcut.core import paths
from stitchcut.core.filename_utils import paths_written_for
from stitchcut.core.paths import MAX_PATH_WITHOUT_LONG_PATHS, long_paths_work
from tests.media_files import write_wav

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="the limit of 260 characters is Windows"),
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available"),
]
REPO_ROOT = Path(__file__).resolve().parents[2]
LIMIT = MAX_PATH_WITHOUT_LONG_PATHS


@pytest.fixture(scope="module")
def python_without_long_paths(tmp_path_factory) -> list[str]:
    """A python.exe that Windows gives no long paths: its manifest no longer declares them."""
    base = Path(sys.base_prefix)
    folder = tmp_path_factory.mktemp("python_bez_dlugich_sciezek")
    for name in ["python.exe", *(p.name for p in base.glob("*.dll"))]:
        shutil.copy2(base / name, folder / name)
    exe = folder / "python.exe"
    data = exe.read_bytes()
    found = re.search(rb"<longPathAware[^>]*>true</longPathAware>", data)
    if found is None:
        pytest.skip("this python.exe does not declare long paths")
    element = found.group(0)
    exe.write_bytes(data.replace(element, b"<!--" + b" " * (len(element) - 7) + b"-->"))
    return [str(exe)]


def run_check(python: list[str], scenario: str, language: str, **args) -> dict:
    env = dict(
        os.environ,
        PYTHONHOME=sys.base_prefix,
        PYTHONPATH=os.pathsep.join([str(REPO_ROOT), *(p for p in sys.path if p.endswith("site-packages"))]),
        QT_QPA_PLATFORM="offscreen",
        PYTHONIOENCODING="utf-8",
    )
    res = subprocess.run(
        [*python, str(Path(__file__).with_name("long_path_check.py")), scenario, language, json.dumps({k: str(v) if isinstance(v, Path) else v for k, v in args.items()})],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=240,
    )
    assert res.returncode == 0, res.stderr[-1500:]
    return json.loads(res.stdout.strip().splitlines()[-1])


def deep_folder(base: Path, length: int) -> Path:
    """A real folder whose full path has exactly ``length`` characters (made by this process, which has long paths)."""
    room = length - len(str(base)) - 1
    parts = []
    while room > 0:
        part = min(room, 100) if room - min(room, 100) != 1 else 98
        parts.append("k" * part)
        room -= part + 1
    folder = base.joinpath(*parts)
    assert len(str(folder)) == length, (len(str(folder)), length)
    folder.mkdir(parents=True)
    return folder


def longest_written(output: Path) -> int:
    return max(len(str(p)) for p in paths_written_for(output))


def test_this_python_has_long_paths_as_the_registry_says():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            enabled = winreg.QueryValueEx(key, "LongPathsEnabled")[0] == 1
    except OSError:
        enabled = False
    assert long_paths_work() is enabled


def test_the_copy_really_has_no_long_paths(python_without_long_paths):
    result = run_check(python_without_long_paths, "limit", "en", config="-")
    assert result == {"long_paths_work": False, "limit": LIMIT}


@pytest.mark.parametrize(("language", "words"), [("pl", "Ścieżka wyniku jest za długa"), ("en", "The path of the result is too long")])
def test_merge_to_a_too_long_folder_is_refused_before_the_work(python_without_long_paths, tmp_path, language, words):
    inputs = [write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)]
    folder = deep_folder(tmp_path / "out", 240)
    result = run_check(python_without_long_paths, "merge", language, config=tmp_path / "cfg", inputs=[str(p) for p in inputs], folder=str(folder), name="wynik")
    assert words in result["status"], result
    # The result path itself (251) is under 260; its working copy next to it is not.
    assert f"{len(str(folder / 'wynik.wav'))} " in result["status"]
    assert result["tasks"] == []
    assert list(folder.iterdir()) == []


def test_merge_to_a_folder_where_every_working_file_just_fits_works(python_without_long_paths, tmp_path):
    inputs = [write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)]
    base = deep_folder(tmp_path / "out", 200)
    name = "w.wav"
    folder_length = LIMIT - (longest_written(base / name) - len(str(base)))
    folder = deep_folder(tmp_path / "out2", folder_length)
    assert longest_written(folder / name) == LIMIT
    result = run_check(python_without_long_paths, "merge", "en", config=tmp_path / "cfg", inputs=[str(p) for p in inputs], folder=str(folder), name="w")
    assert [status for status, _, _ in result["tasks"]] == ["COMPLETED"], result
    assert [p.name for p in folder.iterdir()] == [name]


@pytest.mark.parametrize(
    ("language", "words"),
    [("pl", "ścieżka dłuższa niż 259 znaków, a długie ścieżki są wyłączone w Windows"), ("en", "path longer than 259 characters, and long paths are off in Windows")],
)
def test_a_file_with_a_too_long_path_in_the_merge_list_says_why(python_without_long_paths, tmp_path, language, words):
    """Before: "does not exist", for a file that is there."""
    far = write_wav(deep_folder(tmp_path / "in", 250) / "abcdefghijklm.wav", seconds=0.2)
    near = write_wav(tmp_path / "a.wav", seconds=0.2)
    result = run_check(python_without_long_paths, "merge", language, config=tmp_path / "cfg", inputs=[str(near), str(far)], folder=str(tmp_path / "out"), name="wynik")
    shown = " | ".join(result["shown"])
    assert f"abcdefghijklm.wav: {words}" in shown, shown
    assert result["tasks"] == []
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(("language", "words"), [("pl", "Ścieżka pliku jest za długa"), ("en", "The path of the file is too long")])
def test_a_cut_source_with_a_too_long_path_says_why(python_without_long_paths, tmp_path, language, words):
    """Before: "damaged, locked by another program, or not an audio or video file"."""
    source = write_wav(deep_folder(tmp_path / "in", 250) / "abcdefghijklm.wav", seconds=1.0)
    result = run_check(python_without_long_paths, "cut", language, config=tmp_path / "cfg", source=str(source), folder=str(tmp_path / "out"))
    shown = " | ".join(result["shown"])
    assert words in shown and str(source) in shown, shown
    assert result["tasks"] == []


def test_cut_to_a_too_long_folder_is_refused(python_without_long_paths, tmp_path):
    source = write_wav(tmp_path / "zrodlo.wav", seconds=1.0)
    folder = deep_folder(tmp_path / "out", 235)
    result = run_check(python_without_long_paths, "cut", "en", config=tmp_path / "cfg", source=str(source), folder=str(folder))
    assert "The path of the result is too long" in result["status"], result
    assert result["tasks"] == []
    assert list(folder.iterdir()) == []


def test_a_queued_task_with_a_too_long_path_fails_at_once_with_the_reason(python_without_long_paths, tmp_path):
    inputs = [write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)]
    folder = deep_folder(tmp_path / "out", 240)
    result = run_check(python_without_long_paths, "queued", "pl", config=tmp_path / "cfg", inputs=[str(p) for p in inputs], output=str(folder / "wynik.wav"))
    [(status, _, message)] = result["tasks"]
    assert status == "FAILED"
    assert message.startswith("Ścieżka lub nazwa pliku jest za długa dla systemu"), message
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize("winerror", [2, 3])
def test_the_systems_not_found_for_a_too_long_path_names_the_length(monkeypatch, winerror):
    monkeypatch.setattr(paths, "long_paths_work", lambda: False)
    long_path = "C:\\" + "x" * 300 + "\\a.wav"
    error = OSError(2, "The system cannot find the path specified", long_path, winerror)
    assert describe_os_error(error, "C:\\x", language="en").startswith("The path or file name is too long")
    short = OSError(2, "The system cannot find the path specified", "C:\\x\\a.wav", winerror)
    assert not describe_os_error(short, "C:\\x", language="en").startswith("The path or file name is too long")
    monkeypatch.setattr(paths, "long_paths_work", lambda: True)
    assert not describe_os_error(error, "C:\\x", language="en").startswith("The path or file name is too long")
