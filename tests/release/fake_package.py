"""A stand-in for a built release folder: every file check_package requires, without PyInstaller."""

from __future__ import annotations

from pathlib import Path
import shutil
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import release_files  # noqa: E402


def make_package(root: Path, extra: tuple[str, ...] | list[str] = (), commit: str = "", date: str = "") -> Path:
    """REQUIRED_FILES (one byte each, copies of the repository where the package has copies), the
    license files, the extra files, and PACKAGE_CONTENTS.md of all of them last."""
    root = Path(root)
    for relative in (*release_files.REQUIRED_FILES, *extra):
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        source = release_files.PROGRAM_DATA_COPIES.get(relative)
        if source is not None:
            shutil.copyfile(source, root / relative)
        elif relative != "PACKAGE_CONTENTS.md":
            (root / relative).write_bytes(b"x")
    for relative, source in release_files.PROGRAM_DATA_COPIES.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, root / relative)
    release_files.add_license_files(root)
    release_files.write_inventory(root, root / "PACKAGE_CONTENTS.md", commit=commit, date=date)
    return root
