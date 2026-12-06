"""StitchCut is a Windows program, and nothing in the project says otherwise.

Stage 9 (decision of the author): run.sh was never run, and on Linux and macOS FFmpeg would not
end together with the program (that uses a Windows job object, R-18).  So run.sh is gone, the
README says "Windows only" with the reason, and the Settings tab gives only the Windows way to
install FFmpeg.  These checks keep it that way.
"""

from __future__ import annotations

from pathlib import Path
import tomllib

from stitchcut.i18n.catalog import POLISH_TRANSLATIONS

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_there_is_no_start_script_for_linux_or_macos():
    assert not list(REPO_ROOT.glob("*.sh"))


def test_the_package_says_windows_only():
    classifiers = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["classifiers"]
    systems = [c for c in classifiers if c.startswith("Operating System")]
    assert systems == ["Operating System :: Microsoft :: Windows"]


def test_the_program_gives_no_linux_instructions():
    texts = list(POLISH_TRANSLATIONS) + list(POLISH_TRANSLATIONS.values())
    assert not [t for t in texts if "Linux" in t or "macOS" in t or "apt install" in t]


def test_both_readmes_say_windows_only():
    assert "Windows only" in (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "tylko Windows" in (REPO_ROOT / "README.pl.md").read_text(encoding="utf-8")
