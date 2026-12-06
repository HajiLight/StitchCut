#!/usr/bin/env python3
"""Makes the files of a GitHub release of StitchCut (its "Assets").

    python tools/release_assets.py --sources DIR --out DIR [--package DIR]
    python tools/release_assets.py --download DIR

Without --package it does what tools/build_release.py does (the usual way to make a release):
builds the release folder from the commit HEAD, and stops when tracked files have changes.

The Assets of one release are:

- StitchCut-<version>-windows-x64.zip: the release folder (built now by tools/build_release.py,
  or the one given with --package), with the commit and date of the build in its comment;
- Qt-6.12.0-and-PySide6-6.12.0-sources.zip: the official, unchanged source archives of the Qt
  modules and of PySide6/shiboken6 whose libraries are in the release folder, with the checksum
  files of the Qt Project.  The Qt libraries are used under the GNU LGPL version 3, which brings in
  section 6 of the GNU GPL version 3: whoever passes the libraries on in object code also offers
  their source code, here "in the same way through the same place" (6(d));
- SHA256SUMS.txt: the SHA-256 of both ZIP files.

--download fetches the source archives and the checksum files from download.qt.io into an empty
folder.  Before anything is written, every archive is checked against the checksum files, and
stitchcut/licenses/Qt-third-party.txt against what tools/qt_third_party_notices.py makes from the
archives, so a release never ships notices of other Qt sources.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from pathlib import Path
import subprocess
import sys
import urllib.request
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(1, str(REPO_ROOT))
import qt_third_party_notices  # noqa: E402
import release_files  # noqa: E402
from stitchcut import __version__  # noqa: E402
from stitchcut.licenses import QT_SOURCES_ASSET  # noqa: E402

QT_VERSION = release_files.DOCUMENTED_VERSIONS["PySide6"]
QT_URL = f"https://download.qt.io/official_releases/qt/{QT_VERSION.rsplit('.', 1)[0]}/{QT_VERSION}/submodules"
PYSIDE_URL = f"https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-{QT_VERSION}-src"
SUMS_FILE = "SHA256SUMS.txt"


@dataclass(frozen=True)
class SourceFile:
    name: str
    url: str
    checksum_file: str  # the file of the Qt Project that holds its checksum
    algorithm: str      # md5 or sha256


QT_MD5SUMS = "md5sums.txt"
PYSIDE_SHA256 = f"pyside-setup-everywhere-src-{QT_VERSION}.tar.xz.sha256"
CHECKSUM_FILES = {QT_MD5SUMS: f"{QT_URL}/{QT_MD5SUMS}", PYSIDE_SHA256: f"{PYSIDE_URL}/{PYSIDE_SHA256}"}

SOURCES = tuple(
    [SourceFile(f"{module}-everywhere-src-{QT_VERSION}.tar.xz", f"{QT_URL}/{module}-everywhere-src-{QT_VERSION}.tar.xz", QT_MD5SUMS, "md5")
     for module in ("qtbase", "qtsvg", "qttranslations")]
    + [SourceFile(f"pyside-setup-everywhere-src-{QT_VERSION}.tar.xz", f"{PYSIDE_URL}/pyside-setup-everywhere-src-{QT_VERSION}.tar.xz", PYSIDE_SHA256, "sha256")]
)

SOURCES_README = f"""Source code of Qt {QT_VERSION} and PySide6/shiboken6 {QT_VERSION} for the StitchCut release

StitchCut uses these libraries under the GNU Lesser General Public License version 3
(licenses/LGPL-3.0.txt and licenses/GPL-3.0.txt in the release folder).  This ZIP holds the
official source archives of the Qt Project, unchanged, for the libraries in the release folder:

""" + "".join(f"  {s.name}\n      from {s.url}\n" for s in SOURCES) + f"""
and the checksum files of the Qt Project they can be checked with:

""" + "".join(f"  {name}\n      from {url}\n" for name, url in CHECKSUM_FILES.items()) + """
StitchCut does not change Qt or PySide6.  The Qt libraries in the release folder are the ones of
the PySide6_Essentials and shiboken6 wheels of PyPI, version """ + QT_VERSION + """; THIRD_PARTY_NOTICES.md
says which modules are in it and how to use your own build of them.
"""


class AssetError(Exception):
    """A release that must not be made."""


def program_zip_name(version: str = __version__) -> str:
    return f"StitchCut-{version}-windows-x64.zip"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _official_checksums(sources_dir: Path) -> dict[str, str]:
    """File name -> checksum, from the checksum files of the Qt Project in sources_dir."""
    checksums = {}
    for name in CHECKSUM_FILES:
        path = sources_dir / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2:
                checksums.setdefault(parts[1].lstrip("*"), parts[0].lower())
    return checksums


def verify_sources(sources_dir: Path) -> list[str]:
    """What is wrong with the source archives in sources_dir; an empty list when nothing."""
    sources_dir = Path(sources_dir)
    problems = [f"missing {name} (from {url})" for name, url in CHECKSUM_FILES.items() if not (sources_dir / name).is_file()]
    checksums = _official_checksums(sources_dir)
    for source in SOURCES:
        path = sources_dir / source.name
        if not path.is_file():
            problems.append(f"missing {source.name} (from {source.url})")
            continue
        expected = checksums.get(source.name)
        if not expected:
            problems.append(f"{source.checksum_file} has no checksum of {source.name}")
            continue
        digest = hashlib.new(source.algorithm)
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            problems.append(f"{source.name}: {source.algorithm} {digest.hexdigest()} is not the {expected} of {source.checksum_file}")
    return problems


def check_notices(sources_dir: Path) -> list[str]:
    """Whether stitchcut/licenses/Qt-third-party.txt is what these archives give."""
    made = qt_third_party_notices.collect([Path(sources_dir) / s.name for s in SOURCES])
    if made != qt_third_party_notices.OUT_FILE.read_text(encoding="utf-8"):
        return [f"{qt_third_party_notices.OUT_FILE.name} differs from these archives; run tools/qt_third_party_notices.py"]
    return []


def download_sources(sources_dir: Path) -> list[Path]:
    """Downloads the archives and checksum files into an empty or new folder."""
    sources_dir = Path(sources_dir)
    if sources_dir.exists() and any(sources_dir.iterdir()):
        raise AssetError(f"{sources_dir} is not empty")
    sources_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, url in [*CHECKSUM_FILES.items(), *((s.name, s.url) for s in SOURCES)]:
        print(f"[Release] Downloading {url}")
        with urllib.request.urlopen(url, timeout=120) as response, open(sources_dir / name, "wb") as f:
            while block := response.read(1 << 20):
                f.write(block)
        written.append(sources_dir / name)
    return written


def _zip_folder(folder: Path, zip_path: Path, comment: str = "") -> None:
    with zipfile.ZipFile(zip_path, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.comment = comment.encode("utf-8")
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            zf.write(path, (Path(folder.name) / path.relative_to(folder)).as_posix())


def make_assets(package_dir: Path, sources_dir: Path, out_dir: Path, version: str = __version__,
                comment: str = "") -> list[Path]:
    """Writes the three Assets into out_dir (empty or new); returns their paths.

    comment goes into the program ZIP (tools/build_release.py: version, commit and date).
    """
    package_dir, sources_dir, out_dir = Path(package_dir), Path(sources_dir), Path(out_dir)
    problems = release_files.check_package(package_dir)
    problems += verify_sources(sources_dir)
    if not problems:
        problems += check_notices(sources_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        problems.append(f"{out_dir} is not empty")
    if problems:
        raise AssetError("the release cannot be made:\n  " + "\n  ".join(problems))
    out_dir.mkdir(parents=True, exist_ok=True)

    program_zip = out_dir / program_zip_name(version)
    _zip_folder(package_dir, program_zip, comment)

    sources_zip = out_dir / QT_SOURCES_ASSET
    with zipfile.ZipFile(sources_zip, "x", compression=zipfile.ZIP_STORED) as zf:  # .tar.xz does not shrink
        zf.writestr("README.txt", SOURCES_README)
        for name in [*CHECKSUM_FILES, *(s.name for s in SOURCES)]:
            zf.write(sources_dir / name, name)

    sums = out_dir / SUMS_FILE
    sums.write_text("".join(f"{sha256_of(p)}  {p.name}\n" for p in (program_zip, sources_zip)), encoding="utf-8", newline="\n")
    return [program_zip, sources_zip, sums]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--download", type=Path, metavar="DIR", help="download the source archives into DIR (empty or new) and stop")
    parser.add_argument("--sources", type=Path, metavar="DIR", help="folder with the source archives and checksum files")
    parser.add_argument("--out", type=Path, metavar="DIR", help="folder for the Assets (empty or new)")
    parser.add_argument("--package", type=Path, metavar="DIR", help="a built release folder (default: build one now)")
    args = parser.parse_args(argv)
    try:
        if args.download:
            download_sources(args.download)
            problems = verify_sources(args.download)
            if problems:
                raise AssetError("\n  ".join(problems))
            print(f"[Release] Source archives checked: {args.download}")
            return 0
        if not (args.sources and args.out):
            parser.error("--sources and --out are needed (or --download)")
        if args.package:
            paths = make_assets(args.package, args.sources, args.out)
        else:
            import build_release
            paths = build_release.make_release(args.out, args.sources)
    except (AssetError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[Release] Error: {exc}", file=sys.stderr)
        return 1
    for path in paths:
        print(f"[Release] {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
