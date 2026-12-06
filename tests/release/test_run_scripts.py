"""run.bat on a fresh clone, run by the real cmd.exe with a real virtual environment.

What the package installation itself does is checked by hand on a real ``git clone``
(it downloads PySide6).  Here the venv has no pip, so run.bat can only report the failure:
that is enough to see whether it decided to install and whether it notices an error.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="run.bat is a Windows script")

REPO_ROOT = Path(__file__).resolve().parents[2]
LAUNCH_MARKER = "app_started.txt"


def _project_copy(tmp_path: Path) -> Path:
    """run.bat next to a stand-in stitchcut package that only records that it was started."""
    project = tmp_path / "clone"
    (project / "stitchcut").mkdir(parents=True)
    shutil.copy(REPO_ROOT / "run.bat", project / "run.bat")
    (project / "stitchcut" / "__init__.py").write_text("", encoding="utf-8")
    (project / "stitchcut" / "__main__.py").write_text(
        f"from pathlib import Path\nPath({LAUNCH_MARKER!r}).write_text('started')\n",
        encoding="utf-8",
    )
    return project


def _make_venv_without_pip(project: Path) -> Path:
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(project / ".venv")],
        check=True,
        timeout=180,
    )
    return project / ".venv" / "Lib" / "site-packages"


def _run_bat(project: Path, path_dirs: list[Path]) -> tuple[int, str]:
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join(str(p) for p in path_dirs)
    # "call": a command prompt sees the code of "exit /b 1" this way; a bare "cmd /c x.bat"
    # reports 0 for it whatever the script does (a quirk of cmd.exe).
    res = subprocess.run(
        ["cmd.exe", "/c", "call", str(project / "run.bat")],
        cwd=project,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    return res.returncode, res.stdout


def _system_dir() -> Path:
    return Path(os.environ["SystemRoot"]) / "System32"


def test_local_stitchcut_folder_does_not_count_as_installed(tmp_path):
    """The folder next to the script always imports; the dependencies are what is missing."""
    project = _project_copy(tmp_path)
    _make_venv_without_pip(project)

    code, output = _run_bat(project, [_system_dir()])

    assert "Installing" in output, output
    assert code != 0, output
    assert "Failed to install" in output, output
    assert not (project / LAUNCH_MARKER).exists(), "the app was started without its dependencies"


def test_installed_dependencies_skip_the_installation(tmp_path):
    project = _project_copy(tmp_path)
    site_packages = _make_venv_without_pip(project)
    (site_packages / "PySide6").mkdir()
    (site_packages / "PySide6" / "__init__.py").write_text("", encoding="utf-8")
    (site_packages / "PySide6" / "QtWidgets.py").write_text("", encoding="utf-8")
    (site_packages / "platformdirs.py").write_text("", encoding="utf-8")

    code, output = _run_bat(project, [_system_dir()])

    assert "Installing" not in output, output
    assert code == 0, output
    assert (project / LAUNCH_MARKER).exists(), output


def test_missing_python_is_reported(tmp_path):
    """%errorlevel% inside the if block used to be expanded before 'where' ran."""
    project = _project_copy(tmp_path)

    code, output = _run_bat(project, [_system_dir()])

    assert code == 1, output
    assert "Python 3 is not installed" in output, output
    assert "created successfully" not in output, output


def test_failed_venv_creation_is_reported(tmp_path):
    """A python that cannot create a venv (e.g. the Microsoft Store stub) stops the script."""
    project = _project_copy(tmp_path)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "python.bat").write_text("@exit /b 9\n", encoding="utf-8")

    code, output = _run_bat(project, [fake_bin, _system_dir()])

    assert code == 1, output
    assert "Failed to create virtual environment" in output, output
    assert "created successfully" not in output, output


def _double_click(project: Path, path_dirs: list[Path]) -> subprocess.Popen:
    """Starts run.bat with the exact command line Explorer uses for a double click."""
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join(str(p) for p in path_dirs)
    return subprocess.Popen(
        f'cmd.exe /c ""{project / "run.bat"}" "',
        cwd=project,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _assert_waits_for_a_key(process: subprocess.Popen) -> str:
    """The window stays until a key is pressed, so the message can be read."""
    try:
        time.sleep(4)
        assert process.poll() is None, "the window would close before the message can be read"
        output, _ = process.communicate(input="\n", timeout=60)
    finally:
        process.kill()
    return output


def test_double_click_without_python_keeps_the_message_on_screen(tmp_path):
    project = _project_copy(tmp_path)
    output = _assert_waits_for_a_key(_double_click(project, [_system_dir()]))
    assert "Python 3 is not installed" in output


def test_double_click_with_failed_venv_keeps_the_message_on_screen(tmp_path):
    project = _project_copy(tmp_path)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "python.bat").write_text("@exit /b 9\n", encoding="utf-8")
    output = _assert_waits_for_a_key(_double_click(project, [fake_bin, _system_dir()]))
    assert "Failed to create virtual environment" in output


def test_double_click_with_failed_installation_keeps_the_message_on_screen(tmp_path):
    project = _project_copy(tmp_path)
    _make_venv_without_pip(project)
    output = _assert_waits_for_a_key(_double_click(project, [_system_dir()]))
    assert "Failed to install" in output


def _project_whose_app_fails(tmp_path: Path) -> Path:
    project = _project_copy(tmp_path)
    site_packages = _make_venv_without_pip(project)
    (site_packages / "PySide6").mkdir()
    (site_packages / "PySide6" / "__init__.py").write_text("", encoding="utf-8")
    (site_packages / "PySide6" / "QtWidgets.py").write_text("", encoding="utf-8")
    (site_packages / "platformdirs.py").write_text("", encoding="utf-8")
    (project / "stitchcut" / "__main__.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    return project


def test_double_click_keeps_the_window_when_the_program_fails(tmp_path):
    output = _assert_waits_for_a_key(_double_click(_project_whose_app_fails(tmp_path), [_system_dir()]))
    assert "ended with an error" in output


def test_command_prompt_gets_the_exit_code_and_no_waiting(tmp_path):
    code, output = _run_bat(_project_whose_app_fails(tmp_path), [_system_dir()])
    assert code == 3
    assert "ended with an error" in output


def test_double_click_of_a_working_program_does_not_wait(tmp_path):
    project = _project_copy(tmp_path)
    site_packages = _make_venv_without_pip(project)
    (site_packages / "PySide6").mkdir()
    (site_packages / "PySide6" / "__init__.py").write_text("", encoding="utf-8")
    (site_packages / "PySide6" / "QtWidgets.py").write_text("", encoding="utf-8")
    (site_packages / "platformdirs.py").write_text("", encoding="utf-8")

    process = _double_click(project, [_system_dir()])
    try:
        assert process.wait(timeout=60) == 0
    finally:
        process.kill()
    assert (project / LAUNCH_MARKER).exists()


def test_failed_installation_says_the_first_start_needs_the_internet(tmp_path):
    """Without a network pip prints a long log; the last words must say what to do (Stage 9, real run)."""
    project = _project_copy(tmp_path)
    _make_venv_without_pip(project)
    code, output = _run_bat(project, [_system_dir()])
    assert code != 0
    last_lines = output.strip().splitlines()[-2:]
    assert "Failed to install" in last_lines[0], output
    assert "downloads them from the internet (PyPI)" in last_lines[1], output
