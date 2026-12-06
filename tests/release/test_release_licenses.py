"""License files of StitchCut and of the software in its package.

Before, the release folder had no license file at all, the About window said only "MIT", and the
package carried Qt Virtual Keyboard (GPLv3 or commercial only), Qt PDF, Qt Quick and OpenSSL that
PyInstaller had taken from Git for Windows on PATH.  tools/release_files.py decides what goes in;
these tests hold it to that, and the slow ones build the real package and the real wheel.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import os
import shutil
from pathlib import Path
import subprocess
import sys
import sysconfig

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import build_release  # noqa: E402
import release_files  # noqa: E402

from stitchcut.licenses import LICENSES_DIR, license_folder  # noqa: E402
from tests.release.fake_package import make_package  # noqa: E402


# --- the texts --------------------------------------------------------------------------------

def test_the_package_copies_of_license_and_notices_equal_the_files_of_the_repository():
    assert (LICENSES_DIR / "LICENSE.txt").read_bytes() == (REPO_ROOT / "LICENSE").read_bytes()
    assert (LICENSES_DIR / "THIRD_PARTY_NOTICES.md").read_bytes() == (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_bytes()


def test_every_license_text_is_there():
    for name in release_files.LICENSE_TEXTS:
        assert (LICENSES_DIR / name).stat().st_size > 1000, name


def _words(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").split()


def test_the_gnu_texts_are_the_official_ones():
    gpl = (LICENSES_DIR / "GPL-3.0.txt").read_text(encoding="utf-8")
    lgpl = (LICENSES_DIR / "LGPL-3.0.txt").read_text(encoding="utf-8")
    assert gpl.split()[:7] == ["GNU", "GENERAL", "PUBLIC", "LICENSE", "Version", "3,", "29"]
    assert "END OF TERMS AND CONDITIONS" in gpl
    assert lgpl.split()[:8] == ["GNU", "LESSER", "GENERAL", "PUBLIC", "LICENSE", "Version", "3,", "29"]
    assert "6. Revised Versions of the GNU Lesser General Public License." in lgpl
    # The GPLv3 as GNU projects ship it (COPYING of FFmpeg and GCC, the same md5; line ends aside).
    normalized = "\n".join(line.rstrip() for line in gpl.replace("\r\n", "\n").split("\n"))
    assert hashlib.md5(normalized.encode()).hexdigest() == "d32239bcb673463ab874e80d47fae504"


def _installed_license(dist: str, name: str) -> Path | None:
    try:
        files = importlib.metadata.distribution(dist).files or []
    except importlib.metadata.PackageNotFoundError:
        return None
    for f in files:
        if f.name == name and "licenses" in f.parts:
            return Path(f.locate())
    return None


@pytest.mark.parametrize(("dist", "name", "ours"), [
    ("pyinstaller", "COPYING.txt", "PyInstaller-COPYING.txt"),
    ("platformdirs", "LICENSE", "platformdirs-LICENSE.txt"),
])
def test_package_licenses_are_the_files_of_the_installed_packages(dist, name, ours):
    installed = _installed_license(dist, name)
    if installed is None:
        pytest.skip(f"{dist} is not installed")
    assert _words(LICENSES_DIR / ours) == _words(installed)


def test_the_python_license_is_the_one_of_this_python():
    installed = Path(sys.base_prefix) / "LICENSE.txt"
    if not installed.is_file():
        pytest.skip("this Python has no LICENSE.txt")
    if sys.version.split()[0] != release_files.DOCUMENTED_VERSIONS["Python"]:
        pytest.skip("another Python than the documented one")
    assert _words(LICENSES_DIR / "Python-LICENSE.txt") == _words(installed)
    text = (LICENSES_DIR / "Python-incorporated-software.txt").read_text(encoding="utf-8")
    for section in ("OpenSSL", "expat", "libffi", "zlib", "libmpdec"):
        assert f"\n{section}\n---" in text, section


def test_the_notices_name_the_versions_the_build_checks():
    notices = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    versions = release_files.DOCUMENTED_VERSIONS
    for heading in (f"## 1. Qt {versions['PySide6']}", f"PySide6 {versions['PySide6']} and shiboken6 {versions['shiboken6']}",
                    f"## 3. Python {versions['Python']}", f"## 5. PyInstaller {versions['pyinstaller']}",
                    f"## 6. platformdirs {versions['platformdirs']}"):
        assert heading in notices, heading
    for name in release_files.LICENSE_TEXTS[2:]:
        assert f"licenses/{name}" in notices, name
    assert "FFmpeg is **not** part of StitchCut" in notices


def test_this_environment_has_the_documented_versions():
    assert release_files.check_versions() == []


# --- what goes into the package -----------------------------------------------------------------

def test_libraries_from_outside_this_python_stop_the_build(tmp_path):
    purelib = Path(sysconfig.get_paths()["purelib"])
    inside = (r"PySide6\Qt6Core.dll", str(purelib / "PySide6" / "Qt6Core.dll"), "BINARY")
    excluded = (r"PySide6\Qt6VirtualKeyboard.dll", str(purelib / "PySide6" / "Qt6VirtualKeyboard.dll"), "BINARY")
    from_path = ("libssl-3-x64.dll", r"C:\Program Files\Git\ucrt64\bin\libssl-3-x64.dll", "BINARY")
    elsewhere = ("libfoo.dll", str(tmp_path / "libfoo.dll"), "BINARY")
    assert release_files.filter_binaries([inside, excluded, from_path]) == [inside]
    with pytest.raises(SystemExit, match="libfoo.dll"):
        release_files.filter_binaries([inside, elsewhere])


def test_the_gpl_only_virtual_keyboard_is_excluded():
    assert "GPLv3" in release_files.EXCLUDED_BINARIES["qt6virtualkeyboard.dll"]
    assert "qtvirtualkeyboardplugin.dll" in release_files.EXCLUDED_BINARIES


def test_compiled_caches_of_the_source_folders_stay_out():
    datas = [(r"stitchcut\i18n\stitchcut_pl.qm", "x", "DATA"),
             (r"stitchcut\i18n\__pycache__\catalog.cpython-314.pyc", "x", "DATA")]
    assert release_files.filter_datas(datas) == datas[:1]


def test_a_complete_package_has_no_problem(tmp_path):
    app = make_package(tmp_path, ["_internal/PySide6/plugins/imageformats/qsvg.dll", "_internal/_ssl.pyd"])
    assert release_files.check_package(app) == []
    assert (app / "LICENSE.txt").read_bytes() == (REPO_ROOT / "LICENSE").read_bytes()
    assert (app / "licenses" / "LGPL-3.0.txt").read_bytes() == (LICENSES_DIR / "LGPL-3.0.txt").read_bytes()


@pytest.mark.parametrize(("change", "expected"), [
    (lambda app: (app / "licenses" / "GPL-3.0.txt").unlink(), "missing licenses/GPL-3.0.txt"),
    (lambda app: (app / "THIRD_PARTY_NOTICES.md").unlink(), "missing THIRD_PARTY_NOTICES.md"),
    (lambda app: (app / "LICENSE.txt").write_text("changed"), "LICENSE.txt differs"),
    (lambda app: (app / "_internal" / "PySide6").mkdir(exist_ok=True)
     or (app / "_internal" / "PySide6" / "Qt6VirtualKeyboard.dll").write_bytes(b"x"), "is excluded"),
    (lambda app: (app / "_internal" / "unknown.dll").write_bytes(b"x"), "not described"),
    # E-06 (decision of the author): the image plugins the program never loads stay out.
    *[(lambda app, name=name: (app / "_internal" / "PySide6" / "plugins" / "imageformats" / name).write_bytes(b"x"),
       f"imageformats/{name} is excluded")
      for name in ("qgif.dll", "qicns.dll", "qjpeg.dll", "qtga.dll", "qtiff.dll", "qwbmp.dll", "qwebp.dll")],
    (lambda app: (app / "_internal" / "PySide6" / "plugins" / "x" / "y" / "z.dll").parent.mkdir(parents=True)
     or (app / "_internal" / "PySide6" / "plugins" / "x" / "y" / "z.dll").write_bytes(b"x"), "not described"),
    # Redteam 3, E-01: the program itself, or a part of it, missing or changed after the list was made.
    (lambda app: (app / "StitchCut.exe").unlink(), "missing StitchCut.exe"),
    (lambda app: shutil.rmtree(app / "_internal"), "missing _internal/python311.dll"),
    (lambda app: (app / "PACKAGE_CONTENTS.md").unlink(), "missing PACKAGE_CONTENTS.md"),
    (lambda app: (app / "_internal" / "PySide6" / "Qt6Core.dll").unlink(), "missing _internal/PySide6/Qt6Core.dll"),
    (lambda app: (app / "_internal" / "PySide6" / "plugins" / "platforms" / "qwindows.dll").unlink(),
     "missing _internal/PySide6/plugins/platforms/qwindows.dll"),
    (lambda app: (app / "_internal" / "stitchcut" / "i18n" / "stitchcut_pl.qm").unlink(),
     "missing _internal/stitchcut/i18n/stitchcut_pl.qm"),
    (lambda app: (app / "_internal" / "PySide6" / "Qt6Core.dll").write_bytes(b"123456789"),
     "Qt6Core.dll differs from its line in PACKAGE_CONTENTS.md"),
    (lambda app: (app / "_internal" / "stitchcut" / "licenses" / "THIRD_PARTY_NOTICES.md").write_text("old"),
     "_internal/stitchcut/licenses/THIRD_PARTY_NOTICES.md differs from stitchcut/licenses/THIRD_PARTY_NOTICES.md"),
    (lambda app: (app / "_internal" / "shiboken6" / "ffmpeg.exe").write_bytes(b"x"), "not in PACKAGE_CONTENTS.md"),
    (lambda app: (app / "_internal" / "stitchcut" / "resources" / "notes.txt").write_text("x"), "not described"),
    # E-04: a Qt module or plugin that is not one of the listed LGPLv3 ones (Qt Charts: GPLv3 only).
    (lambda app: (app / "_internal" / "PySide6" / "Qt6Charts.dll").write_bytes(b"x"),
     "_internal/PySide6/Qt6Charts.dll is not described"),
    (lambda app: (app / "_internal" / "PySide6" / "plugins" / "multimedia").mkdir()
     or (app / "_internal" / "PySide6" / "plugins" / "multimedia" / "ffmpegmediaplugin.dll").write_bytes(b"x"),
     "ffmpegmediaplugin.dll is not described"),
])
def test_a_package_with_a_gap_is_reported(tmp_path, change, expected):
    app = make_package(tmp_path)
    change(app)
    problems = release_files.check_package(app)
    assert any(expected in p for p in problems), problems


def test_every_file_gets_the_right_part():
    def part(relative):
        found = release_files.part_of(relative)
        return found.name if found else None
    assert part("_internal/PySide6/QtCore.pyd") == "PySide6"  # not the Python *.pyd of _internal
    assert part("_internal/_ssl.pyd").startswith("Python")
    assert part("_internal/PySide6/Qt6Core.dll") == "Qt"
    assert part("_internal/shiboken6/MSVCP140.dll").startswith("Microsoft")
    assert part("_internal/stitchcut/licenses/LICENSE.txt").startswith("StitchCut")
    assert part("licenses/LICENSE.txt") == "License texts and notices"
    assert part("_internal/other.dll") is None


# --- the About window -----------------------------------------------------------------------------

def test_the_about_window_names_the_licenses_and_where_their_texts_are(monkeypatch):
    from stitchcut.i18n.catalog import set_application_language
    from stitchcut.ui import about_dialog
    from stitchcut.ui.about_dialog import AboutDialog

    opened = []
    monkeypatch.setattr(about_dialog, "show_in_file_manager", lambda target: opened.append(Path(target)))
    for lang, lgpl in (("en", "GNU Lesser General Public License version 3"),
                       ("pl", "GNU Lesser General Public License w wersji 3")):
        set_application_language(lang)
        try:
            dlg = AboutDialog()
            assert lgpl in dlg.lbl_tech.text()
            assert "The Qt Company Ltd." in dlg.lbl_tech.text()  # LGPLv3 4(c): the copyright notice of Qt
            assert "Python" in dlg.lbl_tech.text() and "THIRD_PARTY_NOTICES.md" in dlg.lbl_tech.text()
            assert "FFmpeg" in dlg.lbl_ffmpeg.text()
            assert str(LICENSES_DIR) in dlg.lbl_licenses_folder.text()
            assert "GPL" in dlg.lbl_licenses_folder.text()
            first_line = next(l for l in (REPO_ROOT / "LICENSE").read_text(encoding="utf-8").splitlines()
                              if l.startswith("Copyright"))
            assert dlg.lbl_copyright.text() == first_line
            dlg.btn_open_licenses.click()
            dlg.close()
        finally:
            set_application_language("en")
    assert opened == [LICENSES_DIR, LICENSES_DIR]
    assert (opened[0] / "LGPL-3.0.txt").is_file() and (opened[0] / "GPL-3.0.txt").is_file()


def test_a_failure_to_open_the_folder_is_said_not_raised(monkeypatch):
    from stitchcut.ui import about_dialog
    from stitchcut.ui.about_dialog import AboutDialog

    warned = []

    def fail(_target):
        raise OSError(1155, "No application is associated")

    monkeypatch.setattr(about_dialog, "show_in_file_manager", fail)
    monkeypatch.setattr(about_dialog, "warn_could_not_open", lambda *args, **kwargs: warned.append(args[1]))
    dlg = AboutDialog()
    dlg.btn_open_licenses.click()
    dlg.close()
    assert warned == [LICENSES_DIR]


def test_the_release_program_sends_people_to_the_folder_next_to_the_exe(tmp_path, monkeypatch):
    (tmp_path / "licenses").mkdir()
    (tmp_path / "licenses" / "THIRD_PARTY_NOTICES.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "StitchCut.exe"))
    assert license_folder() == (tmp_path / "licenses").resolve()
    (tmp_path / "licenses" / "THIRD_PARTY_NOTICES.md").unlink()
    assert license_folder() == LICENSES_DIR  # a broken package still shows the texts it has


# --- the real package and the real wheel ----------------------------------------------------------

@pytest.mark.slow
def test_the_built_package_has_the_licenses_and_only_described_files(tmp_path):
    assert build_release.main(["--dist-dir", str(tmp_path / "dist"), "--work-dir", str(tmp_path / "work")]) == 0
    app = tmp_path / "dist" / "StitchCut"
    assert release_files.check_package(app) == []
    for name in ("LICENSE.txt", "THIRD_PARTY_NOTICES.md", "PACKAGE_CONTENTS.md", "licenses/LGPL-3.0.txt",
                 "licenses/GPL-3.0.txt", "licenses/Python-LICENSE.txt", "licenses/PyInstaller-COPYING.txt"):
        assert (app / name).is_file(), name
    names = {p.name.casefold() for p in app.rglob("*") if p.is_file()}
    assert not names & set(release_files.EXCLUDED_BINARIES)
    assert not [p for p in app.rglob("__pycache__")]
    inventory = (app / "PACKAGE_CONTENTS.md").read_text(encoding="utf-8")
    assert "NOT DESCRIBED" not in inventory
    files_table, left_out = inventory.split("## Left out of the package")
    assert files_table.count("\n| `") == len(release_files.package_files(app)) - 1  # every file but itself
    assert left_out.count("\n| `") == len(release_files.EXCLUDED_BINARIES) + len(release_files.EXCLUDED_DATAS)

    # The program starts without what was left out, and with a changed Qt library in place of the
    # original (nothing checks or locks the Qt files: LGPLv3 lets the user replace them).
    qt_svg = app / "_internal" / "PySide6" / "Qt6Svg.dll"
    data = bytearray(qt_svg.read_bytes())
    marker = "The Qt Company Ltd.".encode("utf-16-le")
    at = data.find(marker)
    assert at > 0
    data[at:at + len(marker)] = "The Qt Kompany Ltd.".encode("utf-16-le")
    qt_svg.write_bytes(bytes(data))
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    env = dict(os.environ, WIN_PD_OVERRIDE_LOCAL_APPDATA=str(appdata))
    res = subprocess.run([str(app / "StitchCut.exe"), "--smoke-test"], env=env, timeout=120)
    assert res.returncode == 0
    log = (appdata / "StitchCut" / "StitchCut" / "logs" / "stitchcut.log").read_text(encoding="utf-8")
    assert "MainWindow initialized successfully" in log


def test_the_wheel_gets_the_license_texts(tmp_path):
    """What setuptools puts into the wheel: the package files (build_py) and the .dist-info license files.

    Building the .whl itself needs the "wheel" package, which this environment does not have
    (installing it means a download); the full wheel is checked with the release.
    """
    res = subprocess.run([sys.executable, "-c", "from setuptools import setup; setup()", "build_py",
                          "--build-lib", str(tmp_path)], cwd=REPO_ROOT, capture_output=True, text=True, timeout=300)
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
    for name in release_files.LICENSE_TEXTS:
        assert (tmp_path / "stitchcut" / "licenses" / name).read_bytes() == (LICENSES_DIR / name).read_bytes(), name

    from setuptools.config.pyprojecttoml import apply_configuration
    from setuptools.dist import Distribution

    dist = apply_configuration(Distribution(), str(REPO_ROOT / "pyproject.toml"))
    assert set(dist.metadata.license_files) == {"LICENSE", "THIRD_PARTY_NOTICES.md"}


def test_the_notices_say_how_to_use_changed_python_modules_of_pyside6():
    """Redteam 3, E-05: the Python modules of PySide6 and shiboken6 (LGPLv3) are inside StitchCut.exe,
    not separate files; the notices name the way LGPLv3 4(d)(0) gives: building from the source code."""
    notices = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    section = notices.split("## 2. PySide6")[1].split("## 3.")[0]
    flat = " ".join(section.split())
    assert "compiled into `StitchCut.exe`" in flat
    assert "build StitchCut from the source code of its repository" in flat and "4(d)(0)" in flat
    assert (LICENSES_DIR / "THIRD_PARTY_NOTICES.md").read_bytes() == (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_bytes()
