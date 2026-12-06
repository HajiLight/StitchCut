"""What goes into the release package besides the program, and what must stay out of it.

Used by StitchCut.spec (so every PyInstaller build of the spec has it) and by tools/build_release.py:

* ``filter_binaries`` takes out of the package the libraries the program does not use and whose
  license would add duties, and stops the build when a library comes from outside this Python
  and its packages (PyInstaller also looks on PATH, and once took OpenSSL from Git for Windows);
* ``filter_datas`` takes out the data files the program never reads (EXCLUDED_DATAS: Qt's
  translations other than the one the program loads, the .ts source of the Polish texts, copies
  of the program's modules, the sources of the icon);
* ``add_license_files`` puts LICENSE.txt, THIRD_PARTY_NOTICES.md and the "licenses" folder next
  to StitchCut.exe;
* ``check_package`` says what is wrong with a built package: a file of the program or a license
  file missing (REQUIRED_FILES), a copy that differs from the repository, a file that differs from
  the package's PACKAGE_CONTENTS.md, a file that no entry of ``PACKAGE_PARTS`` describes, an excluded
  library that came back;
* ``write_inventory`` lists every file of a built package with its origin, version and license.

The versions in THIRD_PARTY_NOTICES.md are the ones of DOCUMENTED_VERSIONS; ``check_versions``
stops the build when the build environment has others, so the notices cannot go out of date.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch
import hashlib
import importlib.metadata
from pathlib import Path
import platform
import re
import shutil
import sys
import sysconfig

REPO_ROOT = Path(__file__).resolve().parent.parent
LICENSES_DIR = REPO_ROOT / "stitchcut" / "licenses"

# Next to StitchCut.exe: name in the package -> file in the repository.
TOP_LEVEL_FILES = {
    "LICENSE.txt": REPO_ROOT / "LICENSE",
    "THIRD_PARTY_NOTICES.md": REPO_ROOT / "THIRD_PARTY_NOTICES.md",
}
# Full license texts in stitchcut/licenses, copied to <package>/licenses.
LICENSE_TEXTS = (
    "LICENSE.txt",
    "THIRD_PARTY_NOTICES.md",
    "LGPL-3.0.txt",
    "GPL-3.0.txt",
    "PyInstaller-COPYING.txt",
    "Python-LICENSE.txt",
    "Python-incorporated-software.txt",
    "platformdirs-LICENSE.txt",
    "Qt-third-party.txt",
)

# The versions THIRD_PARTY_NOTICES.md speaks of.  "PySide6" is the version of Qt for Python; the
# package itself is PySide6_Essentials (pyproject.toml), and the PySide6 and PySide6_Addons packages
# are checked only when installed (OPTIONAL_PACKAGES).
DOCUMENTED_VERSIONS = {
    "Python": "3.11.9",
    "PySide6": "6.12.0",
    "PySide6_Essentials": "6.12.0",
    "PySide6_Addons": "6.12.0",
    "shiboken6": "6.12.0",
    "pyinstaller": "6.22.3",
    "platformdirs": "4.13.7",
}

# Libraries left out of the package (lower-case file name -> why).  The program is a Qt Widgets
# program: it does not use Qt Quick, QML, PDF, OpenGL, the virtual keyboard or TLS.
EXCLUDED_BINARIES = {
    "qt6virtualkeyboard.dll": "Qt Virtual Keyboard is available only under GPLv3 or a commercial license, not LGPLv3",
    "qtvirtualkeyboardplugin.dll": "plugin of Qt Virtual Keyboard (GPLv3 or commercial)",
    "qt6pdf.dll": "Qt PDF (with PDFium) is not used",
    "qpdf.dll": "image plugin of Qt PDF, not used",
    "qt6quick.dll": "Qt Quick is not used (needed only by the virtual keyboard)",
    "qt6qml.dll": "QML is not used (needed only by Qt Quick)",
    "qt6qmlmeta.dll": "QML is not used",
    "qt6qmlmodels.dll": "QML is not used",
    "qt6qmlworkerscript.dll": "QML is not used",
    "qt6opengl.dll": "Qt OpenGL is not used (needed only by Qt Quick)",
    "opengl32sw.dll": "software OpenGL (Mesa llvmpipe) is not used by a Qt Widgets program",
    # Image-format plugins of PyInstaller's Qt hook that the program never loads: it shows only the
    # .ico of the window (qico.dll) and SVG icons (qsvg.dll, qsvgicon.dll).  They would add the
    # duties of libjpeg (IJG), libtiff and libwebp.
    "qgif.dll": "GIF image plugin: the program shows no GIF images",
    "qicns.dll": "ICNS image plugin (qtimageformats): the program shows no ICNS images",
    "qjpeg.dll": "JPEG image plugin with libjpeg-turbo: the program shows no JPEG images (the IJG license asks for a notice)",
    "qtga.dll": "TGA image plugin (qtimageformats): the program shows no TGA images",
    "qtiff.dll": "TIFF image plugin (qtimageformats, with libtiff and libjpeg): the program shows no TIFF images",
    "qwbmp.dll": "WBMP image plugin (qtimageformats): the program shows no WBMP images",
    "qwebp.dll": "WebP image plugin (qtimageformats, with libwebp): the program shows no WebP images",
    "libssl-3-x64.dll": "OpenSSL for the Qt TLS plugin: not in PySide6, PyInstaller takes it from PATH; TLS is not used",
    "libcrypto-3-x64.dll": "OpenSSL for the Qt TLS plugin: not in PySide6, PyInstaller takes it from PATH; TLS is not used",
}


# The translations of Qt itself that the program loads (StitchCutTranslator in
# stitchcut/i18n/catalog.py: Polish texts of Qt's dialogs and buttons; English needs none).
QT_TRANSLATIONS_USED = ("qtbase_pl.qm",)

# Data files left out of the package: pattern of the path inside _internal (with "/") -> why.
# A file matching a pattern is left out unless it is one of QT_TRANSLATIONS_USED.
EXCLUDED_DATAS = {
    "PySide6/translations/*": "Qt's own translations: the program speaks Polish and English and loads only "
                              + ", ".join(QT_TRANSLATIONS_USED) + "; the others are other languages, the "
                              "catalogs qt_*.qm that only point to qtbase_*.qm and modules the program does not have",
    "stitchcut/i18n/*.ts": "source of stitchcut_pl.qm (tools/sync_translations.py); the program reads only the .qm",
    "stitchcut/*/*.py": "copies of program modules; the program runs the compiled modules inside StitchCut.exe",
    "stitchcut/resources/*.png": "made from the icon source by tools/make_icon.py; the program uses stitchcut.ico",
    "stitchcut/resources/*.svg": "source of the icon for tools/make_icon.py; the program uses stitchcut.ico",
}


def excluded_data_reason(relative: str) -> str | None:
    """Why a data file (path inside _internal, "/" or "\\") stays out of the package; None when it goes in."""
    relative = relative.replace("\\", "/")
    if relative.startswith("PySide6/translations/") and relative.rsplit("/", 1)[-1] in QT_TRANSLATIONS_USED:
        return None
    for pattern, why in EXCLUDED_DATAS.items():
        if matches(relative, pattern):
            return why
    return None


@dataclass(frozen=True)
class Part:
    """A part of the package: its files, where they come from, version, license."""

    patterns: tuple[str, ...]
    name: str
    version: str
    license: str
    texts: str  # where the full license text is, in the package
    origin: str  # where the files come from
    evidence: str  # where the version and the license were read


_PY = DOCUMENTED_VERSIONS["Python"]
_QT = DOCUMENTED_VERSIONS["PySide6"]
_QT_LICENSE = "LGPL-3.0-only (Qt offers LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only; StitchCut uses it under LGPLv3)"
_QT_TEXTS = "licenses/LGPL-3.0.txt, licenses/GPL-3.0.txt"
_QT_EVIDENCE = "License field of the wheel METADATA; Qt 6.12 documentation of each module; PE version info of the DLL"

# Qt files by name, not by pattern: a new Qt module or plugin needs a decision first.  Some Qt
# modules exist only under GPLv3 or a commercial license (e.g. Qt Charts, Qt Virtual Keyboard), and a
# pattern like Qt6*.dll would describe them as LGPLv3.  These are the modules the program imports
# (QtCore, QtGui, QtWidgets, QtNetwork; Qt6Svg for the SVG icon engine) and the plugins PyInstaller's
# hook for them adds (without EXCLUDED_BINARIES), all from qtbase and qtsvg of PySide6_Essentials.
PYSIDE6_MODULES = ("QtCore", "QtGui", "QtNetwork", "QtWidgets")
QT_LIBRARIES = ("Qt6Core.dll", "Qt6Gui.dll", "Qt6Network.dll", "Qt6Svg.dll", "Qt6Widgets.dll")
QT_PLUGINS = (
    "generic/qtuiotouchplugin.dll",
    "iconengines/qsvgicon.dll",
    "imageformats/qico.dll", "imageformats/qsvg.dll",
    "networkinformation/qnetworklistmanager.dll",
    "platforms/qdirect2d.dll", "platforms/qminimal.dll", "platforms/qoffscreen.dll", "platforms/qwindows.dll",
    "styles/qmodernwindowsstyle.dll",
    "tls/qcertonlybackend.dll", "tls/qopensslbackend.dll", "tls/qschannelbackend.dll",
)
QT_FILES = (*(f"_internal/PySide6/{name}" for name in QT_LIBRARIES),
            *(f"_internal/PySide6/plugins/{name}" for name in QT_PLUGINS),
            *(f"_internal/PySide6/translations/{name}" for name in QT_TRANSLATIONS_USED))

# Without these the package is not the program (check_package): the program, Python, the Qt it
# imports, the Windows platform plugin, the program's own data, and the license texts the About
# window opens.
REQUIRED_FILES = (
    "StitchCut.exe", "PACKAGE_CONTENTS.md",
    "_internal/base_library.zip", "_internal/python3.dll", "_internal/python311.dll",
    "_internal/PySide6/pyside6.abi3.dll", *(f"_internal/PySide6/{m}.pyd" for m in PYSIDE6_MODULES),
    *(f"_internal/PySide6/{name}" for name in QT_LIBRARIES),
    "_internal/PySide6/plugins/platforms/qwindows.dll", "_internal/PySide6/plugins/imageformats/qico.dll",
    *(f"_internal/PySide6/translations/{name}" for name in QT_TRANSLATIONS_USED),
    "_internal/shiboken6/Shiboken.pyd", "_internal/shiboken6/shiboken6.abi3.dll",
    "_internal/stitchcut/i18n/stitchcut_pl.qm", "_internal/stitchcut/resources/stitchcut.ico",
)
# Files of the package that are copies of files of the repository (package path -> repository file).
# The About window reads the copyright line from _internal/stitchcut/licenses/THIRD_PARTY_NOTICES.md.
PROGRAM_DATA_COPIES = {
    "_internal/stitchcut/i18n/stitchcut_pl.qm": REPO_ROOT / "stitchcut" / "i18n" / "stitchcut_pl.qm",
    "_internal/stitchcut/resources/stitchcut.ico": REPO_ROOT / "stitchcut" / "resources" / "stitchcut.ico",
    **{f"_internal/stitchcut/licenses/{name}": LICENSES_DIR / name for name in LICENSE_TEXTS},
}

# The first part whose pattern matches a file describes it.  Patterns are relative to the package
# folder, with "/".
PACKAGE_PARTS: tuple[Part, ...] = (
    Part(("LICENSE.txt", "THIRD_PARTY_NOTICES.md", "PACKAGE_CONTENTS.md", "licenses/*"),
         "License texts and notices", "-", "the license of each text", "-", "repository: LICENSE, THIRD_PARTY_NOTICES.md, stitchcut/licenses",
         "-"),
    Part(tuple(PROGRAM_DATA_COPIES),
         "StitchCut (translations, icon, license texts)", "see pyproject.toml", "MIT", "LICENSE.txt",
         "repository: stitchcut/i18n, stitchcut/resources, stitchcut/licenses", "LICENSE, pyproject.toml"),
    Part(("StitchCut.exe",),
         "StitchCut.exe: PyInstaller bootloader with the program in it", DOCUMENTED_VERSIONS["pyinstaller"],
         "bootloader: GPL-2.0-or-later WITH Bootloader-exception; PyInstaller loader modules: the same; "
         "PyInstaller run-time hooks pyi_rth_*, _pyi_rth_utils: Apache-2.0; inside also: StitchCut (MIT), "
         f"Python {_PY} standard library (PSF-2.0), platformdirs (MIT), Python modules of PySide6 and shiboken6 (LGPL-3.0-only)",
         "licenses/PyInstaller-COPYING.txt, LICENSE.txt, licenses/Python-LICENSE.txt, licenses/platformdirs-LICENSE.txt, licenses/LGPL-3.0.txt",
         "PyInstaller (bootloader from the pyinstaller wheel), modules listed in PYZ-00.toc and PKG-00.toc of the build",
         "COPYING.txt of the pyinstaller wheel (dist-info/licenses)"),
    Part(("_internal/base_library.zip",),
         f"Python {_PY} standard library (compiled)", _PY, "PSF-2.0", "licenses/Python-LICENSE.txt",
         f"Python {_PY} installation (Lib)", "LICENSE.txt of the Python installation"),
    Part(("_internal/python3.dll", "_internal/python311.dll", "_internal/*.pyd"),
         f"Python {_PY} interpreter and extension modules", _PY,
         "PSF-2.0; python311.dll contains zlib 1.3.1 (zlib license); _bz2.pyd bzip2 1.0.8 (bzip2 license); "
         "pyexpat.pyd expat 2.6.0 (MIT); _decimal.pyd libmpdec 2.5.1 (BSD-2-Clause); _lzma.pyd liblzma (version not "
         "stated in the file, license not listed by Python); _ctypes.pyd uses libffi-8.dll",
         "licenses/Python-LICENSE.txt, licenses/Python-incorporated-software.txt",
         f"Python {_PY} installation (python311.dll, DLLs)",
         "PE version info; zlib.ZLIB_RUNTIME_VERSION, pyexpat.EXPAT_VERSION, decimal.__libmpdec_version__ of the same Python"),
    Part(("_internal/libssl-3.dll", "_internal/libcrypto-3.dll"),
         "OpenSSL (used by Python modules _ssl and _hashlib)", "3.0.13", "Apache-2.0",
         "licenses/Python-LICENSE.txt (OpenSSL section), licenses/Python-incorporated-software.txt",
         f"Python {_PY} installation (DLLs)", "PE version info; ssl.OPENSSL_VERSION"),
    Part(("_internal/libffi-8.dll",),
         "libffi (used by Python module _ctypes)", "not stated in the file", "MIT",
         "licenses/Python-LICENSE.txt (libffi section), licenses/Python-incorporated-software.txt",
         f"Python {_PY} installation (DLLs)", "LICENSE.txt of the Python installation"),
    Part(("_internal/VCRUNTIME140.dll", "_internal/VCRUNTIME140_1.dll"),
         "Microsoft Visual C++ runtime (copy from Python)", "14.38.33126.1", "Microsoft Distributable Code",
         "licenses/Python-LICENSE.txt (Additional Conditions for this Windows binary build), THIRD_PARTY_NOTICES.md",
         f"Python {_PY} installation", "PE version info; LICENSE.txt of the Python installation"),
    Part(("_internal/PySide6/MSVCP140*.dll", "_internal/PySide6/VCRUNTIME140*.dll",
          "_internal/shiboken6/MSVCP140*.dll", "_internal/shiboken6/VCRUNTIME140*.dll"),
         "Microsoft Visual C++ runtime (copy from the PySide6 and shiboken6 wheels)", "14.44.35211.0",
         "Microsoft Distributable Code", "THIRD_PARTY_NOTICES.md",
         "wheels PySide6_Essentials and shiboken6", "PE version info"),
    Part(QT_FILES, "Qt", _QT, _QT_LICENSE, _QT_TEXTS, "wheel PySide6_Essentials", _QT_EVIDENCE),
    Part(("_internal/PySide6/pyside6.abi3.dll", *(f"_internal/PySide6/{m}.pyd" for m in PYSIDE6_MODULES)),
         "PySide6", _QT, _QT_LICENSE, _QT_TEXTS, "wheel PySide6_Essentials", "License field of the wheel METADATA"),
    Part(("_internal/shiboken6/Shiboken.pyd", "_internal/shiboken6/shiboken6.abi3.dll"),
         "shiboken6", DOCUMENTED_VERSIONS["shiboken6"], _QT_LICENSE, _QT_TEXTS, "wheel shiboken6",
         "License field of the wheel METADATA"),
)


def matches(relative: str, pattern: str) -> bool:
    """Like a glob: "*" stays within one folder; a last "**" takes everything below."""
    parts, wanted = relative.split("/"), pattern.split("/")
    if wanted[-1] == "**":
        head = wanted[:-1]
        return len(parts) > len(head) and all(fnmatch(p, w) for p, w in zip(parts, head))
    return len(parts) == len(wanted) and all(fnmatch(p, w) for p, w in zip(parts, wanted))


def part_of(relative: str) -> Part | None:
    for part in PACKAGE_PARTS:
        if any(matches(relative, pattern) for pattern in part.patterns):
            return part
    return None


def _norm(path: str | Path) -> str:
    return str(Path(path).resolve()).casefold()


def allowed_roots() -> list[str]:
    """Libraries may come only from this Python and its installed packages."""
    roots = {sysconfig.get_paths()["purelib"], sysconfig.get_paths()["platlib"], sys.base_prefix, sys.prefix}
    return sorted({_norm(r) for r in roots})


def filter_binaries(binaries: list) -> list:
    """PyInstaller's binaries TOC without EXCLUDED_BINARIES; stops at a library from elsewhere."""
    roots = allowed_roots()
    kept = []
    for entry in binaries:
        dest, src = entry[0], entry[1]
        if Path(dest).name.casefold() in EXCLUDED_BINARIES:
            continue
        source = _norm(src)
        if not any(source.startswith(root + "\\") or source.startswith(root + "/") for root in roots):
            raise SystemExit(
                f"[release_files] {dest} would come from {src}, outside this Python and its packages. "
                "Its license and version are not documented; add it to EXCLUDED_BINARIES or document it."
            )
        kept.append(entry)
    return kept


def filter_datas(datas: list) -> list:
    """Data files without compiled Python caches left in the source folders and without EXCLUDED_DATAS."""
    return [entry for entry in datas
            if "__pycache__" not in Path(entry[0]).parts and excluded_data_reason(str(entry[0])) is None]


# Not needed by the program (pip install -e .[dev] does not bring them); when installed, they must
# have the version of the others, so no other Qt gets into the build.
OPTIONAL_PACKAGES = ("PySide6", "PySide6_Addons")


def check_versions() -> list[str]:
    """Differences between the build environment and DOCUMENTED_VERSIONS."""
    problems = []
    if platform.python_version() != DOCUMENTED_VERSIONS["Python"]:
        problems.append(f"Python {platform.python_version()}, documented {DOCUMENTED_VERSIONS['Python']}")
    for dist, expected in DOCUMENTED_VERSIONS.items():
        if dist == "Python":
            continue
        try:
            found = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            if dist not in OPTIONAL_PACKAGES:
                problems.append(f"{dist} is not installed, documented {expected}")
            continue
        if found != expected:
            problems.append(f"{dist} {found}, documented {expected}")
    return problems


def add_license_files(app_dir: Path) -> None:
    """LICENSE.txt and THIRD_PARTY_NOTICES.md next to StitchCut.exe, the full texts in licenses/."""
    app_dir = Path(app_dir)
    for name, source in TOP_LEVEL_FILES.items():
        shutil.copyfile(source, app_dir / name)
    target = app_dir / "licenses"
    target.mkdir(exist_ok=True)
    for name in LICENSE_TEXTS:
        shutil.copyfile(LICENSES_DIR / name, target / name)


def package_files(app_dir: Path) -> list[str]:
    app_dir = Path(app_dir)
    return sorted(p.relative_to(app_dir).as_posix() for p in app_dir.rglob("*") if p.is_file())


def check_package(app_dir: Path) -> list[str]:
    """What is wrong with a built package; an empty list when nothing."""
    app_dir = Path(app_dir)
    problems = []
    for name, source in TOP_LEVEL_FILES.items():
        built = app_dir / name
        if not built.is_file():
            problems.append(f"missing {name}")
        elif built.read_bytes() != source.read_bytes():
            problems.append(f"{name} differs from {source.name} of the repository")
    for name in LICENSE_TEXTS:
        built = app_dir / "licenses" / name
        if not built.is_file():
            problems.append(f"missing licenses/{name}")
        elif built.read_bytes() != (LICENSES_DIR / name).read_bytes():
            problems.append(f"licenses/{name} differs from stitchcut/licenses/{name}")
    for relative in REQUIRED_FILES:
        if not (app_dir / relative).is_file():
            problems.append(f"missing {relative}")
    for relative, source in PROGRAM_DATA_COPIES.items():
        built = app_dir / relative
        if not built.is_file():
            if relative not in REQUIRED_FILES:
                problems.append(f"missing {relative}")
        elif built.read_bytes() != source.read_bytes():
            problems.append(f"{relative} differs from {source.relative_to(REPO_ROOT).as_posix()} of the repository")
    problems += inventory_differences(app_dir)
    for relative in package_files(app_dir):
        if Path(relative).name.casefold() in EXCLUDED_BINARIES:
            problems.append(f"{relative} is excluded: {EXCLUDED_BINARIES[Path(relative).name.casefold()]}")
        elif relative.startswith("_internal/") and excluded_data_reason(relative[len("_internal/"):]):
            problems.append(f"{relative} is excluded: {excluded_data_reason(relative[len('_internal/'):])}")
        elif part_of(relative) is None:
            problems.append(f"{relative} is not described in PACKAGE_PARTS (tools/release_files.py)")
        elif "__pycache__" in relative:
            problems.append(f"{relative}: compiled cache of the source folder")
    return problems


_INVENTORY_ROW = re.compile(r"^\| `(?P<path>[^`]+)` \| (?P<size>\d+) \| `(?P<digest>[0-9a-f]{16})` \|")


def inventory_differences(app_dir: Path) -> list[str]:
    """Where the files of the package differ from its PACKAGE_CONTENTS.md: a file more, less or changed."""
    app_dir = Path(app_dir)
    inventory = app_dir / "PACKAGE_CONTENTS.md"
    if not inventory.is_file():
        return []  # reported as a missing required file
    listed = {m["path"]: (int(m["size"]), m["digest"]) for line in inventory.read_text(encoding="utf-8").splitlines()
              if (m := _INVENTORY_ROW.match(line))}
    problems = []
    present = [relative for relative in package_files(app_dir) if relative != inventory.name]
    for relative in present:
        if relative not in listed:
            problems.append(f"{relative} is not in PACKAGE_CONTENTS.md")
            continue
        path = app_dir / relative
        size, digest = listed[relative]
        if path.stat().st_size != size or hashlib.sha256(path.read_bytes()).hexdigest()[:16] != digest:
            problems.append(f"{relative} differs from its line in PACKAGE_CONTENTS.md")
    problems += [f"{relative} is in PACKAGE_CONTENTS.md but not in the package" for relative in sorted(set(listed) - set(present))]
    return problems


BUILD_COMMIT_VARIABLE = "STITCHCUT_BUILD_COMMIT"
BUILD_DATE_VARIABLE = "STITCHCUT_BUILD_DATE"


def build_stamp() -> tuple[str, str]:
    """The commit and the date of this build, for PACKAGE_CONTENTS.md.

    tools/build_release.py builds an export of a commit, which has no .git, and passes both in the
    environment; a build of the working folder takes them from git and the clock.
    """
    import datetime
    import os

    commit = os.environ.get(BUILD_COMMIT_VARIABLE) or current_commit()
    date = os.environ.get(BUILD_DATE_VARIABLE) or datetime.date.today().isoformat()
    return commit, date


def current_commit() -> str:
    """Short hash of the repository's HEAD, with "+changes" when files differ from it; "" without git."""
    import subprocess

    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
        changed = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO_ROOT,
                                 capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""
    return head + ("+changes" if changed else "")


def _version_info(path: Path) -> str:
    if path.suffix.lower() not in (".dll", ".pyd", ".exe"):
        return ""
    try:
        import pefile  # installed with PyInstaller
    except ImportError:
        return ""
    try:
        pe = pefile.PE(str(path), fast_load=True)
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        values = {}
        for info in getattr(pe, "FileInfo", None) or []:
            for entry in info:
                for table in getattr(entry, "StringTable", None) or []:
                    for key, value in table.entries.items():
                        values[key.decode(errors="replace")] = value.decode(errors="replace")
        pe.close()
    except Exception:  # a file without readable resources has no version info
        return ""
    product = values.get("ProductName", "").strip()
    version = (values.get("ProductVersion") or values.get("FileVersion") or "").strip()
    return f"{product} {version}".strip()


def write_inventory(app_dir: Path, out_file: Path, commit: str = "", date: str = "") -> None:
    """A Markdown list of every file of the package: size, SHA-256, part, version, license."""
    app_dir = Path(app_dir)
    stamp = ", ".join(part for part in (commit and f"commit {commit}", date and f"built {date}") if part)
    lines = [
        "# StitchCut package contents",
        "",
        "Every file of the release folder, with the part of THIRD_PARTY_NOTICES.md it belongs to.",
        "Made by tools/release_files.py when the package is built" + (f" ({stamp})." if stamp else "."),
        "\"Version info\" is what the file itself says (Windows version resource); the other columns come from",
        "PACKAGE_PARTS in tools/release_files.py, where the evidence of each part is named.",
        "",
        "| File | Bytes | SHA-256 (first 16) | Part | Version info in the file | License | Evidence |",
        "|---|---:|---|---|---|---|---|",
    ]
    for relative in package_files(app_dir):
        if relative == out_file.name:
            continue
        path = app_dir / relative
        part = part_of(relative)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        name = part.name if part else "NOT DESCRIBED"
        license_ = part.license if part else "-"
        evidence = part.evidence if part else "-"
        lines.append(
            f"| `{relative}` | {path.stat().st_size} | `{digest}` | {name} | {_version_info(path) or '-'} | "
            f"{license_} | {evidence} |"
        )
    lines += [
        "",
        "## Left out of the package",
        "",
        "PyInstaller would add these libraries; the build leaves them out (EXCLUDED_BINARIES).",
        "",
        "| File | Why |",
        "|---|---|",
    ]
    lines += [f"| `{name}` | {why} |" for name, why in EXCLUDED_BINARIES.items()]
    lines += [f"| `_internal/{pattern}` | {why} |" for pattern, why in EXCLUDED_DATAS.items()]
    lines.append("")
    Path(out_file).write_text("\n".join(lines), encoding="utf-8", newline="\n")
