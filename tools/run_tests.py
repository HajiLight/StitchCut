"""Runs the test suite and records its result together with pytest's real exit code.

A process can crash after the last test has passed, so "996 passed" alone does not say
the run ended cleanly.  The last line of the result file is always the exit code, and a
green summary with a non-zero code counts as a failure.

    python tools/run_tests.py                 the whole standard suite
    python tools/run_tests.py tests/ranges    any pytest arguments
    python tools/run_tests.py --output x.txt  another result file (default: test_wynik.txt)
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "test_wynik.txt"
EXIT_LINE = "EXIT CODE:"
_CLEAN_SUMMARY = re.compile(rb"^\s*(?:=+ )?\d+ passed\b(?!.*\b(?:failed|error|errors)\b)", re.MULTILINE)


def describe_exit_code(code: int) -> str:
    """The code as written in the result file; Windows crash codes are readable in hex."""
    return f"{code} (0x{code & 0xFFFFFFFF:08X})" if code < 0 or code > 255 else str(code)


def run(pytest_args: list[str], output: Path) -> int:
    """Runs pytest, copying its output to the console and to ``output``; returns the exit code."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    command = [sys.executable, "-m", "pytest", *pytest_args]
    output.parent.mkdir(parents=True, exist_ok=True)
    tail = b""
    with open(output, "wb") as result_file:
        process = subprocess.Popen(command, cwd=REPO_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for chunk in iter(lambda: process.stdout.readline(), b""):
            result_file.write(chunk)
            result_file.flush()
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
            tail = (tail + chunk)[-4096:]
        code = process.wait()

        lines = [f"{EXIT_LINE} {describe_exit_code(code)}"]
        if code != 0 and _CLEAN_SUMMARY.search(tail):
            lines.insert(0, "FAILURE: all tests passed, but the process did not end cleanly.")
        verdict = "\n".join(lines) + "\n"
        result_file.write(verdict.encode("utf-8"))
    sys.stdout.write(verdict)
    sys.stdout.flush()
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="result file (default: test_wynik.txt)")
    known, pytest_args = parser.parse_known_args(argv)
    code = run(pytest_args, known.output.resolve())
    # An exit status outside 0-255 does not survive every shell; the file keeps the real one.
    return code if 0 <= code <= 255 else 1


if __name__ == "__main__":
    sys.exit(main())
