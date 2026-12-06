"""tools/run_tests.py records pytest's real exit code, also when the process crashes after green tests."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_tool(tmp_path: Path, test_source: str) -> tuple[int, str]:
    case = tmp_path / "case"
    case.mkdir()
    # Its own rootdir and config, so the project's conftest does not take part.
    (case / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (case / "test_case.py").write_text(test_source, encoding="utf-8")
    output = tmp_path / "wynik.txt"
    res = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "run_tests.py"), "--output", str(output),
         "-p", "no:cacheprovider", "--rootdir", str(case), "-c", str(case / "pytest.ini"), str(case)],
        capture_output=True, timeout=120,
    )
    return res.returncode, output.read_text(encoding="utf-8")


def test_clean_run_ends_with_exit_code_zero(tmp_path):
    code, text = _run_tool(tmp_path, "def test_ok():\n    pass\n")
    assert code == 0
    assert "1 passed" in text
    assert text.splitlines()[-1] == "EXIT CODE: 0"


def test_failed_test_gives_pytest_exit_code(tmp_path):
    code, text = _run_tool(tmp_path, "def test_bad():\n    assert False\n")
    assert code == 1
    assert "1 failed" in text
    assert text.splitlines()[-1] == "EXIT CODE: 1"
    assert "FAILURE: all tests passed" not in text


def test_crash_after_green_tests_is_a_failure(tmp_path):
    """Everything passes, then the process dies while exiting: exactly the case to catch."""
    code, text = _run_tool(
        tmp_path,
        "import atexit, os\n"
        "atexit.register(lambda: os._exit(7))\n"
        "def test_ok():\n    pass\n",
    )
    assert code == 7
    assert "1 passed" in text
    assert "FAILURE: all tests passed, but the process did not end cleanly." in text
    assert text.splitlines()[-1] == "EXIT CODE: 7"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows crash code")
def test_windows_crash_code_is_kept_in_the_file(tmp_path):
    code, text = _run_tool(
        tmp_path,
        "import atexit, ctypes\n"
        "atexit.register(lambda: ctypes.windll.kernel32.ExitProcess(0xC0000409))\n"
        "def test_ok():\n    pass\n",
    )
    assert code == 1  # the shell gets a plain failure, the file keeps the real code
    assert "FAILURE: all tests passed" in text
    assert text.splitlines()[-1] == "EXIT CODE: 3221226505 (0xC0000409)"
