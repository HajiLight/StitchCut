#!/usr/bin/env python3
"""Builds a StitchCut release: the program ZIP, the ZIP of the Qt sources and SHA256SUMS.txt.

    python tools/build_release.py [--out DIR] [--sources DIR]
    python tools/build_release.py --wheel [--out DIR]
    python tools/build_release.py --dist-dir DIR [--work-dir DIR]

A release (the first form) is built only from a commit.  The script stops when tracked files have
changes that are not committed, exports the commit (git archive) into a temporary folder and
builds there, so nothing else of the working folder gets in.  Before the long build it checks the
Qt source archives (tools/release_assets.py; by default the folder StitchCut-qt-sources-<Qt
version> next to the repository) and that stitchcut_pl.qm is the compiled stitchcut_pl.ts.  Then
it runs StitchCut.spec with PyInstaller, the only build configuration (tools/release_files.py
says what it leaves out and adds), and writes into --out, by default
release/StitchCut-<version>-<commit>-<date> in the repository (empty or new):

    StitchCut-<version>-windows-x64.zip   the release folder StitchCut
    Qt-<x>-and-PySide6-<x>-sources.zip    the unchanged source archives of Qt and PySide6
    SHA256SUMS.txt                        the SHA-256 of both

The commit and the date of the build are in the name of that folder, in PACKAGE_CONTENTS.md of the
release folder and in the comment of the program ZIP, so an older build cannot pass for this one.

--wheel builds the wheel of the commit the same way (an export, with "uv build", or "pip wheel"
when uv is not installed; both fetch setuptools for the build unless it is cached) and checks
that the translations, the icon and the license texts are in it.

--dist-dir builds only the release folder, from the working folder as it is, with its changes:
for development and tests, never for publishing.
"""

from __future__ import annotations

import argparse
import datetime
import email
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(1, str(REPO_ROOT))
import release_assets  # noqa: E402
import release_files  # noqa: E402
from stitchcut import __version__  # noqa: E402

QT_VERSION = release_files.DOCUMENTED_VERSIONS["PySide6"]
# The source archives of Qt are kept outside the repository (about 75 MB) until the release.
DEFAULT_SOURCES = REPO_ROOT.parent / f"StitchCut-qt-sources-{QT_VERSION}"
RELEASES_DIR = REPO_ROOT / "release"
TS_FILE = Path("stitchcut") / "i18n" / "stitchcut_pl.ts"
QM_FILE = Path("stitchcut") / "i18n" / "stitchcut_pl.qm"
# What the wheel must hold besides the modules (path inside the wheel).
WHEEL_DATA = (
    "stitchcut/i18n/stitchcut_pl.qm",
    "stitchcut/resources/stitchcut.ico",
    *(f"stitchcut/licenses/{name}" for name in release_files.LICENSE_TEXTS),
)


class BuildError(RuntimeError):
    """A build that must not be made, or that went wrong."""


# --- the commit -------------------------------------------------------------------------------------

def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise BuildError(f"git {' '.join(args)} failed: {getattr(exc, 'stderr', '') or exc}") from exc


def uncommitted_changes() -> list[str]:
    """Tracked files whose content differs from the commit (git status, without untracked files)."""
    return [line for line in _git("status", "--porcelain", "--untracked-files=no").splitlines() if line.strip()]


# The files a build takes from the folder of the program: an untracked one there is in the working
# folder (so the tests use it) but not in the export of the commit, and the release would lack it.
PROGRAM_PATHS = ("stitchcut", "StitchCut.spec", "pyproject.toml")


def untracked_program_files() -> list[str]:
    """Files under PROGRAM_PATHS that git does not track and does not ignore."""
    lines = _git("status", "--porcelain", "--untracked-files=all", "--", *PROGRAM_PATHS).splitlines()
    return [line[3:] for line in lines if line.startswith("?? ")]


def head_commit() -> str:
    return _git("rev-parse", "--short", "HEAD").strip()


def export_commit(commit: str, target: Path) -> Path:
    """The files of the commit, as git has them, in target (a new folder)."""
    target = Path(target)
    target.mkdir(parents=True)
    archive = target.with_name(target.name + ".tar")
    # Without core.autocrlf the files are what git keeps, the same on every computer; the license
    # texts are kept byte for byte anyway (.gitattributes).
    _git("-c", "core.autocrlf=false", "archive", "--format=tar", "-o", str(archive), commit)
    with tarfile.open(archive) as tar:
        tar.extractall(target, filter="data")
    archive.unlink()
    return target


def release_name(commit: str, date: str, version: str = __version__) -> str:
    return f"StitchCut-{version}-{commit}-{date}"


# --- checks before the build ------------------------------------------------------------------------

def _lrelease() -> str | None:
    found = shutil.which("pyside6-lrelease")
    if found:
        return found
    candidate = Path(sys.executable).parent / "pyside6-lrelease.exe"
    return str(candidate) if candidate.exists() else None


def check_translations(src_root: Path) -> list[str]:
    """Whether stitchcut_pl.qm of src_root is what pyside6-lrelease makes of its stitchcut_pl.ts."""
    lrelease = _lrelease()
    if not lrelease:
        return ["pyside6-lrelease (part of PySide6) is not found, so stitchcut_pl.qm cannot be checked"]
    with tempfile.TemporaryDirectory(prefix="stitchcut-qm-") as tmp:
        compiled = Path(tmp) / "stitchcut_pl.qm"
        res = subprocess.run([lrelease, str(Path(src_root) / TS_FILE), "-qm", str(compiled)],
                             capture_output=True, text=True)
        if res.returncode != 0 or not compiled.is_file():
            return [f"pyside6-lrelease failed on {TS_FILE.as_posix()}: {res.stderr.strip() or res.stdout.strip()}"]
        if compiled.read_bytes() != (Path(src_root) / QM_FILE).read_bytes():
            return [f"{QM_FILE.as_posix()} is not the compiled {TS_FILE.name}; run tools/sync_translations.py and commit"]
    return []


_MISSING_MODULE = re.compile(r"^missing module named '?(stitchcut(?:\.[\w.]+)?)'?(?=\s|$)", re.MULTILINE)


def missing_program_modules(work_dir: Path) -> list[str]:
    """Modules of StitchCut that the program imports but PyInstaller did not find (its warn file).

    PyInstaller only warns about a missing module and builds the package anyway; the program then
    fails when the code that imports it runs.
    """
    warn_file = Path(work_dir) / "StitchCut" / "warn-StitchCut.txt"
    if not warn_file.is_file():
        return [f"{warn_file} is missing, so the modules of the package cannot be checked"]
    text = warn_file.read_text(encoding="utf-8", errors="replace")
    return [f"PyInstaller did not find {name}, which the program imports" for name in _MISSING_MODULE.findall(text)]


def check_modules_come_from(work_dir: Path, src_root: Path) -> list[str]:
    """Every module of StitchCut that PyInstaller put into StitchCut.exe comes from src_root."""
    import ast

    toc_file = Path(work_dir) / "StitchCut" / "PYZ-00.toc"
    entries = ast.literal_eval(toc_file.read_text(encoding="utf-8"))[1]
    root = str(Path(src_root).resolve()).casefold()
    ours = [(name, path) for name, path, _kind in entries if name == "stitchcut" or name.startswith("stitchcut.")]
    if not ours:
        return [f"no module of StitchCut in {toc_file}"]
    return [f"{name} was taken from {path}, not from {src_root}"
            for name, path in ours if not str(Path(path).resolve()).casefold().startswith(root)]


# --- PyInstaller ------------------------------------------------------------------------------------

def compile_translations(src_root: Path = REPO_ROOT) -> None:
    """Compiles stitchcut_pl.ts into stitchcut_pl.qm (the build of the working folder)."""
    lrelease = _lrelease()
    ts_file, qm_file = Path(src_root) / TS_FILE, Path(src_root) / QM_FILE
    if lrelease and ts_file.exists():
        print(f"[Build] Compiling translations: {ts_file.name} -> {qm_file.name}")
        subprocess.run([lrelease, str(ts_file), "-qm", str(qm_file)], check=True)
    else:
        print("[Build] Warning: pyside6-lrelease not found, using existing QM files.")


def run_pyinstaller(src_root: Path, dist_dir: Path, work_dir: Path, env: dict[str, str] | None = None) -> Path:
    """Runs StitchCut.spec of src_root; returns the checked release folder."""
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath", str(dist_dir),
        "--workpath", str(work_dir),
        str(Path(src_root) / "StitchCut.spec"),
    ]
    print(f"[Build] Running PyInstaller: {' '.join(cmd)}")
    subprocess.run(cmd, check=True, cwd=src_root, env=env)

    app_dir = Path(dist_dir) / "StitchCut"
    exe_name = "StitchCut.exe" if sys.platform.startswith("win") else "StitchCut"
    target_exe = app_dir / exe_name
    if not target_exe.exists():
        raise FileNotFoundError(f"[Build] Expected executable not found at: {target_exe}")
    problems = release_files.check_package(app_dir)
    if problems:
        raise RuntimeError("[Build] The package is not complete:\n  " + "\n  ".join(problems))
    print(f"[Build] Successfully generated executable: {target_exe}")
    return app_dir


def build_binary(dist_dir: Path | None = None, work_dir: Path | None = None) -> Path:
    """Builds the release folder from the working folder as it is; returns the path of StitchCut.exe."""
    compile_translations()
    dist_dir = Path(dist_dir) if dist_dir else REPO_ROOT / "dist"
    work_dir = Path(work_dir) if work_dir else REPO_ROOT / "build"
    app_dir = run_pyinstaller(REPO_ROOT, dist_dir, work_dir)
    return app_dir / ("StitchCut.exe" if sys.platform.startswith("win") else "StitchCut")


# --- a release --------------------------------------------------------------------------------------

def _clean_commit() -> tuple[str, str]:
    changes = uncommitted_changes()
    if changes:
        raise BuildError("tracked files have changes that are not committed; a release is built only from "
                         "a commit (commit or undo them first):\n  " + "\n  ".join(changes))
    untracked = untracked_program_files()
    if untracked:
        raise BuildError("files of the program are not in git, so the release would lack them "
                         "(commit or remove them first):\n  " + "\n  ".join(untracked))
    return head_commit(), datetime.date.today().isoformat()


def _empty_out_dir(out_dir: Path) -> None:
    if out_dir.exists() and any(out_dir.iterdir()):
        raise BuildError(f"{out_dir} is not empty")


def make_release(out_dir: Path | None = None, sources_dir: Path | None = None) -> list[Path]:
    """Builds the release of the commit HEAD; returns the paths of the three files."""
    commit, date = _clean_commit()
    sources_dir = Path(sources_dir) if sources_dir else DEFAULT_SOURCES
    out_dir = Path(out_dir) if out_dir else RELEASES_DIR / release_name(commit, date)
    _empty_out_dir(out_dir)
    problems = release_assets.verify_sources(sources_dir)
    if not problems:
        problems = release_assets.check_notices(sources_dir)
    if problems:
        raise BuildError(f"the Qt source archives in {sources_dir} cannot go into the release:\n  " + "\n  ".join(problems))

    with tempfile.TemporaryDirectory(prefix="stitchcut-release-") as tmp:
        src_root = export_commit(commit, Path(tmp) / "src")
        problems = check_translations(src_root)
        if problems:
            raise BuildError("\n  ".join(problems))
        env = dict(os.environ, **{release_files.BUILD_COMMIT_VARIABLE: commit, release_files.BUILD_DATE_VARIABLE: date})
        app_dir = run_pyinstaller(src_root, Path(tmp) / "dist", Path(tmp) / "work", env=env)
        problems = check_modules_come_from(Path(tmp) / "work", src_root) + missing_program_modules(Path(tmp) / "work")
        if problems:
            raise BuildError("the package does not hold the exported commit:\n  " + "\n  ".join(problems))
        if commit != head_commit() or uncommitted_changes():
            raise BuildError("the repository changed during the build; build again")
        comment = f"StitchCut {__version__}, commit {commit}, built {date}"
        return release_assets.make_assets(app_dir, sources_dir, out_dir, comment=comment)


# --- the wheel --------------------------------------------------------------------------------------

def wheel_problems(wheel: Path, version: str = __version__) -> list[str]:
    """What is missing from a built wheel: data files, license files, the right version."""
    problems = []
    with zipfile.ZipFile(wheel) as zf:
        names = set(zf.namelist())
        for name in WHEEL_DATA:
            if name not in names:
                problems.append(f"missing {name}")
            elif zf.read(name) != (REPO_ROOT / name).read_bytes():
                problems.append(f"{name} differs from the repository")
        dist_info = f"stitchcut-{version}.dist-info"
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            if not any(n.startswith(dist_info + "/") and n.endswith("/" + name) for n in names):
                problems.append(f"missing {name} in {dist_info}")
        metadata = f"{dist_info}/METADATA"
        if metadata not in names:
            problems.append(f"missing {metadata} (another version than {version}?)")
        elif email.message_from_bytes(zf.read(metadata))["Version"] != version:
            problems.append(f"{metadata} does not say Version: {version}")
    return problems


def _wheel_command(src_root: Path, out_dir: Path) -> list[str]:
    uv = shutil.which("uv")
    if uv:
        return [uv, "build", "--wheel", "--out-dir", str(out_dir), str(src_root)]
    return [sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", str(out_dir), str(src_root)]


def make_wheel(out_dir: Path | None = None) -> Path:
    """Builds and checks the wheel of the commit HEAD; returns its path."""
    commit, date = _clean_commit()
    out_dir = Path(out_dir) if out_dir else RELEASES_DIR / (release_name(commit, date) + "-wheel")
    _empty_out_dir(out_dir)
    with tempfile.TemporaryDirectory(prefix="stitchcut-wheel-") as tmp:
        src_root = export_commit(commit, Path(tmp) / "src")
        built = Path(tmp) / "out"
        cmd = _wheel_command(src_root, built)
        print(f"[Build] Building the wheel: {' '.join(cmd)}")
        subprocess.run(cmd, check=True, cwd=tmp)
        wheels = sorted(built.glob("*.whl"))
        if len(wheels) != 1:
            raise BuildError(f"expected one wheel, got {[w.name for w in wheels]}")
        problems = wheel_problems(wheels[0])
        if problems:
            raise BuildError(f"{wheels[0].name}:\n  " + "\n  ".join(problems))
        out_dir.mkdir(parents=True, exist_ok=True)
        return Path(shutil.copy2(wheels[0], out_dir / wheels[0].name))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="folder for the release files or the wheel (empty or new; "
                        "default: release/StitchCut-<version>-<commit>-<date>[-wheel])")
    parser.add_argument("--sources", type=Path, help=f"folder with the Qt source archives (default: {DEFAULT_SOURCES})")
    parser.add_argument("--wheel", action="store_true", help="build and check the wheel instead")
    parser.add_argument("--dist-dir", type=Path, help="build only the release folder, from the working folder as it is")
    parser.add_argument("--work-dir", type=Path, help="with --dist-dir: folder for PyInstaller's work files")
    args = parser.parse_args(argv)
    try:
        if args.dist_dir or args.work_dir:
            build_binary(args.dist_dir, args.work_dir)
            return 0
        paths = [make_wheel(args.out)] if args.wheel else make_release(args.out, args.sources)
    except (BuildError, release_assets.AssetError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[Build] Error: {exc}", file=sys.stderr)
        return 1
    for path in paths:
        print(f"[Build] {path}  sha256 {release_assets.sha256_of(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
