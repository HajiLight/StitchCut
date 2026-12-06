"""License texts of StitchCut and of the software in its package, for the About window.

THIRD_PARTY_NOTICES.md and LICENSE.txt here are copies of the files at the top of the repository
(a test keeps them equal).  The release package also has them next to StitchCut.exe.
"""

from __future__ import annotations

from pathlib import Path
import sys

LICENSES_DIR = Path(__file__).resolve().parent
NOTICES_FILE_NAME = "THIRD_PARTY_NOTICES.md"

# The release asset with the source code of Qt and PySide6 (tools/release_assets.py makes it),
# uploaded next to the program ZIP of every GitHub release.
QT_SOURCES_ASSET = "Qt-6.12.0-and-PySide6-6.12.0-sources.zip"


def license_folder() -> Path:
    """The folder a user is sent to for the license texts.

    In the release package it is the "licenses" folder next to StitchCut.exe, where people look;
    otherwise (source, wheel) this package folder.
    """
    if getattr(sys, "frozen", False):
        beside_exe = Path(sys.executable).resolve().parent / "licenses"
        if (beside_exe / NOTICES_FILE_NAME).is_file():
            return beside_exe
    return LICENSES_DIR
