"""Building a release: one version everywhere, only from a commit, only what the program uses.

Before, the About window had its own "0.1.0" written twice, tools/build_release.py built from the
working folder with whatever changes it had and made no ZIP, the old ZIP in dist could not be
told apart from a new one, PyInstaller was not among the dependencies, the wheel had neither the
Polish texts nor the icon, and the package carried the .ts source and about 170 translation
files of Qt for languages the program does not speak.
"""

from __future__ import annotations

import datetime
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
import zipfile

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import build_release  # noqa: E402
import qt_third_party_notices  # noqa: E402
import release_assets  # noqa: E402
import release_files  # noqa: E402

from stitchcut import __version__  # noqa: E402
from tests.release.fake_package import make_package  # noqa: E402
from tests.release.test_qt_sources_and_release_assets import _fake_sources  # noqa: E402

PYPROJECT = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


# --- one version ----------------------------------------------------------------------------------

def test_pyproject_and_the_program_have_the_same_version():
    assert PYPROJECT["project"]["version"] == __version__


def test_the_changelog_starts_with_this_version():
    headings = [line for line in (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
                if line.startswith("## ")]
    assert headings[0].split()[1] == __version__


def test_the_package_and_the_release_folder_are_named_with_the_version():
    assert release_assets.program_zip_name() == f"StitchCut-{__version__}-windows-x64.zip"
    assert build_release.release_name("abc1234", "2026-11-23") == f"StitchCut-{__version__}-abc1234-2026-11-23"


def test_the_about_window_shows_the_version_of_the_program(monkeypatch):
    from stitchcut.i18n.catalog import set_application_language
    from stitchcut.ui import about_dialog

    for version in (__version__, "9.8.7"):
        monkeypatch.setattr(about_dialog, "__version__", version)
        for lang, word in (("en", "Version"), ("pl", "Wersja")):
            set_application_language(lang)
            try:
                dlg = about_dialog.AboutDialog()
                assert dlg.lbl_version.text().startswith(f"{word} {version} (Qt "), dlg.lbl_version.text()
                dlg.close()
            finally:
                set_application_language("en")


# --- R-43: PyInstaller and the wheel ----------------------------------------------------------------

def test_pyinstaller_is_a_development_dependency_of_the_documented_version():
    import importlib.metadata

    wanted = f"pyinstaller=={release_files.DOCUMENTED_VERSIONS['pyinstaller']}"
    assert wanted in PYPROJECT["project"]["optional-dependencies"]["dev"]
    assert importlib.metadata.version("pyinstaller") == release_files.DOCUMENTED_VERSIONS["pyinstaller"]


def test_the_wheel_gets_the_translations_and_the_icon(tmp_path):
    """What setuptools puts into the wheel (build_py); the real .whl: wheel_problems below and the release."""
    res = subprocess.run([sys.executable, "-c", "from setuptools import setup; setup()", "build_py",
                          "--build-lib", str(tmp_path)], cwd=REPO_ROOT, capture_output=True, text=True, timeout=300)
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
    for name in build_release.WHEEL_DATA:
        assert (tmp_path / name).read_bytes() == (REPO_ROOT / name).read_bytes(), name
    assert not list(tmp_path.rglob("*.ts"))


def _wheel(path: Path, files: dict[str, bytes], version: str = __version__, newline: str = "\n") -> Path:
    dist_info = f"stitchcut-{version}.dist-info"
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        metadata = f"Metadata-Version: 2.4\nName: stitchcut\nVersion: {version}\nSummary: x\n\n"
        zf.writestr(f"{dist_info}/METADATA", metadata.replace("\n", newline))
        zf.writestr(f"{dist_info}/licenses/LICENSE", "MIT")
        zf.writestr(f"{dist_info}/licenses/THIRD_PARTY_NOTICES.md", "notices")
    return path


def _wheel_files() -> dict[str, bytes]:
    return {name: (REPO_ROOT / name).read_bytes() for name in build_release.WHEEL_DATA}


@pytest.mark.parametrize("newline", ["\n", "\r\n"])  # setuptools on Windows writes METADATA with CRLF
def test_a_complete_wheel_has_no_problem(tmp_path, newline):
    assert build_release.wheel_problems(_wheel(tmp_path / "w.whl", _wheel_files(), newline=newline)) == []


@pytest.mark.parametrize("spoil, expected", [
    (lambda files: files.pop("stitchcut/i18n/stitchcut_pl.qm"), "missing stitchcut/i18n/stitchcut_pl.qm"),
    (lambda files: files.pop("stitchcut/resources/stitchcut.ico"), "missing stitchcut/resources/stitchcut.ico"),
    (lambda files: files.pop("stitchcut/licenses/LGPL-3.0.txt"), "missing stitchcut/licenses/LGPL-3.0.txt"),
    (lambda files: files.update({"stitchcut/i18n/stitchcut_pl.qm": b"old"}), "stitchcut_pl.qm differs"),
])
def test_a_wheel_without_its_data_is_reported(tmp_path, spoil, expected):
    files = _wheel_files()
    spoil(files)
    problems = build_release.wheel_problems(_wheel(tmp_path / "w.whl", files))
    assert any(expected in p for p in problems), problems


def test_a_wheel_of_another_version_is_reported(tmp_path):
    problems = build_release.wheel_problems(_wheel(tmp_path / "w.whl", _wheel_files(), version="0.0.9"))
    assert any("METADATA" in p for p in problems) and any("LICENSE" in p for p in problems), problems


# --- R-48: only what the program uses ---------------------------------------------------------------

@pytest.mark.parametrize("relative", [
    "PySide6/translations/qtbase_de.qm", "PySide6/translations/qt_pl.qm", "PySide6/translations/qt_help_pl.qm",
    r"PySide6\translations\qtbase_en.qm", "stitchcut/i18n/stitchcut_pl.ts", "stitchcut/i18n/catalog.py",
    "stitchcut/licenses/__init__.py", "stitchcut/resources/stitchcut_256.png", "stitchcut/resources/stitchcut_icon.svg",
])
def test_what_the_program_does_not_read_is_left_out_with_a_reason(relative):
    reason = release_files.excluded_data_reason(relative)
    assert reason and len(reason) > 20
    assert release_files.filter_datas([(relative, "x", "DATA")]) == []


@pytest.mark.parametrize("relative", [
    "PySide6/translations/qtbase_pl.qm", r"stitchcut\i18n\stitchcut_pl.qm", "stitchcut/resources/stitchcut.ico",
    *(f"stitchcut/licenses/{name}" for name in release_files.LICENSE_TEXTS),
])
def test_what_the_program_reads_goes_in(relative):
    assert release_files.excluded_data_reason(relative) is None
    assert release_files.filter_datas([(relative, "x", "DATA")]) == [(relative, "x", "DATA")]


def test_the_qt_translations_the_program_loads_are_the_ones_kept(monkeypatch):
    from PySide6.QtCore import QTranslator

    from stitchcut.i18n import catalog

    loaded = []

    class Recording(QTranslator):
        def load(self, name, folder="", *args):  # noqa: A003 - the Qt name
            ok = super().load(name, folder, *args)
            loaded.append((name, ok))
            return ok

    monkeypatch.setattr(catalog, "QTranslator", Recording)
    catalog.StitchCutTranslator("pl")
    assert loaded and all(ok for _name, ok in loaded), loaded
    for name, _ok in loaded:
        assert f"{name}.qm" in release_files.QT_TRANSLATIONS_USED
        assert release_files.excluded_data_reason(f"PySide6/translations/{name}.qm") is None


@pytest.mark.parametrize("relative", ["_internal/PySide6/translations/qtbase_de.qm",
                                      "_internal/stitchcut/i18n/stitchcut_pl.ts"])
def test_a_left_out_file_that_comes_back_is_reported(tmp_path, relative):
    for name in ("StitchCut.exe", "_internal/python311.dll", relative):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    release_files.add_license_files(tmp_path)
    problems = release_files.check_package(tmp_path)
    assert [p for p in problems if p.startswith(f"{relative} is excluded")], problems


# --- a release only from a commit -------------------------------------------------------------------

def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false",
                           *args], cwd=repo, capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A small git repository in place of the real one, with one commit."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "a.txt").write_text("committed\n", encoding="utf-8")
    _git(root, "add", "a.txt")
    _git(root, "commit", "-q", "-m", "first")
    monkeypatch.setattr(build_release, "REPO_ROOT", root)
    return root


def test_a_release_is_not_built_from_uncommitted_changes(repo, tmp_path, monkeypatch):
    def must_not_build(*args, **kwargs):
        raise AssertionError("PyInstaller was started")

    monkeypatch.setattr(build_release, "run_pyinstaller", must_not_build)
    (repo / "a.txt").write_text("changed\n", encoding="utf-8")
    out = tmp_path / "out"
    with pytest.raises(build_release.BuildError, match="not committed"):
        build_release.make_release(out)
    with pytest.raises(build_release.BuildError, match="not committed"):
        build_release.make_wheel(out)
    assert build_release.main(["--out", str(out)]) == 1
    assert not out.exists()


def test_a_release_is_not_built_while_a_file_of_the_program_is_untracked(repo, tmp_path, monkeypatch):
    """Redteam 3, E-02: the tests use the working folder, the release only the commit; a module the
    commit imports but git does not have would pass the tests and be missing from StitchCut.exe."""
    monkeypatch.setattr(build_release, "run_pyinstaller", lambda *a, **k: pytest.fail("PyInstaller was started"))
    (repo / "stitchcut" / "core").mkdir(parents=True)
    (repo / "stitchcut" / "core" / "new_module.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "notes.txt").write_text("not part of the program\n", encoding="utf-8")
    assert build_release.untracked_program_files() == ["stitchcut/core/new_module.py"]
    for make in (build_release.make_release, build_release.make_wheel):
        with pytest.raises(build_release.BuildError, match="new_module.py"):
            make(tmp_path / "out")
    (repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "stitchcut/core/new_module.py")
    _git(repo, "commit", "-q", "-m", "module")
    (repo / "stitchcut" / "core" / "__pycache__").mkdir()
    (repo / "stitchcut" / "core" / "__pycache__" / "new_module.cpython-311.pyc").write_bytes(b"x")
    assert build_release.untracked_program_files() == []  # ignored files do not count


def test_a_module_of_the_program_that_pyinstaller_did_not_find_stops_the_release(tmp_path):
    warn = tmp_path / "StitchCut" / "warn-StitchCut.txt"
    warn.parent.mkdir()
    warn.write_text("This file lists modules PyInstaller was not able to find.\n\n"
                    "missing module named pwd - imported by posixpath (delayed, conditional, optional)\n"
                    "missing module named stitchcut.core.new_module - imported by stitchcut.core.models (delayed)\n"
                    "missing module named 'stitchcut.ui.extra' - imported by stitchcut.main (top-level)\n"
                    "missing module named stitchcutter - imported by x (optional)\n", encoding="utf-8")
    problems = build_release.missing_program_modules(tmp_path)
    assert problems == ["PyInstaller did not find stitchcut.core.new_module, which the program imports",
                        "PyInstaller did not find stitchcut.ui.extra, which the program imports"]
    warn.write_text("missing module named pwd - imported by posixpath\n", encoding="utf-8")
    assert build_release.missing_program_modules(tmp_path) == []
    warn.unlink()
    assert "is missing" in build_release.missing_program_modules(tmp_path)[0]


def test_the_export_holds_the_commit_and_not_the_working_files(repo, tmp_path):
    (repo / "a.txt").write_text("changed\n", encoding="utf-8")
    (repo / "untracked.txt").write_text("not in git\n", encoding="utf-8")
    export = build_release.export_commit(build_release.head_commit(), tmp_path / "export")
    assert (export / "a.txt").read_text(encoding="utf-8") == "committed\n"
    assert sorted(p.name for p in export.iterdir()) == ["a.txt"]
    assert build_release.uncommitted_changes() == [" M a.txt"]


def test_git_keeps_the_license_texts_byte_for_byte():
    """No line-end conversion: a clone and an export of a commit have the bytes of the working folder."""
    files = ["LICENSE", "THIRD_PARTY_NOTICES.md", *(f"stitchcut/licenses/{n}" for n in release_files.LICENSE_TEXTS)]
    out = subprocess.run(["git", "check-attr", "text", "--", *files], cwd=REPO_ROOT, capture_output=True,
                         text=True, check=True).stdout.splitlines()
    assert out == [f"{name}: text: unset" for name in files]


def test_a_release_names_its_commit_and_date(repo, tmp_path, monkeypatch):
    """The whole release with a stand-in for PyInstaller: name, ZIP comment, PACKAGE_CONTENTS.md."""
    notices_file = tmp_path / "Qt-third-party.txt"
    monkeypatch.setattr(qt_third_party_notices, "OUT_FILE", notices_file)
    sources = _fake_sources(tmp_path / "sources", notices_file)
    monkeypatch.setattr(build_release, "check_translations", lambda src_root: [])
    monkeypatch.setattr(build_release, "check_modules_come_from", lambda work_dir, src_root: [])
    monkeypatch.setattr(build_release, "missing_program_modules", lambda work_dir: [])  # no PyInstaller here
    built_from = []

    def fake_pyinstaller(src_root, dist_dir, work_dir, env=None):
        built_from.append((Path(src_root), (Path(src_root) / "a.txt").read_text(encoding="utf-8")))
        app = Path(dist_dir) / "StitchCut"
        os.environ.update(env)  # what StitchCut.spec does with them: release_files.build_stamp()
        try:
            commit, date = release_files.build_stamp()
        finally:
            for name in (release_files.BUILD_COMMIT_VARIABLE, release_files.BUILD_DATE_VARIABLE):
                os.environ.pop(name)
        return make_package(app, commit=commit, date=date)

    monkeypatch.setattr(build_release, "run_pyinstaller", fake_pyinstaller)
    (repo / "untracked.txt").write_text("not in git\n", encoding="utf-8")  # untracked files do not stop it
    monkeypatch.setattr(build_release, "RELEASES_DIR", tmp_path / "release")
    commit, today = build_release.head_commit(), datetime.date.today().isoformat()

    paths = build_release.make_release(sources_dir=sources)

    out = tmp_path / "release" / f"StitchCut-{__version__}-{commit}-{today}"
    assert [p.parent for p in paths] == [out] * 3
    assert [p.name for p in paths] == [release_assets.program_zip_name(), release_assets.QT_SOURCES_ASSET, "SHA256SUMS.txt"]
    assert built_from[0][0] != repo and built_from[0][1] == "committed\n"
    with zipfile.ZipFile(paths[0]) as zf:
        assert zf.comment.decode("utf-8") == f"StitchCut {__version__}, commit {commit}, built {today}"
        contents = zf.read("StitchCut/PACKAGE_CONTENTS.md").decode("utf-8")
    assert f"(commit {commit}, built {today})" in contents
    with pytest.raises(build_release.BuildError, match="is not empty"):
        build_release.make_release(sources_dir=sources)


def test_a_release_needs_complete_qt_sources(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(build_release, "run_pyinstaller", lambda *a, **k: pytest.fail("PyInstaller was started"))
    (tmp_path / "sources").mkdir()
    with pytest.raises(build_release.BuildError, match="Qt source archives"):
        build_release.make_release(tmp_path / "out", tmp_path / "sources")


def test_the_qt_sources_are_looked_for_next_to_the_repository_under_the_qt_version():
    version = release_files.DOCUMENTED_VERSIONS["PySide6"]
    assert build_release.DEFAULT_SOURCES == REPO_ROOT.parent / f"StitchCut-qt-sources-{version}"


def test_modules_from_outside_the_export_are_reported(tmp_path):
    src = tmp_path / "src"
    toc = tmp_path / "work" / "StitchCut" / "PYZ-00.toc"
    toc.parent.mkdir(parents=True)
    entries = [("stitchcut", str(src / "stitchcut" / "__init__.py"), "PYMODULE"),
               ("stitchcut.ui", str(src / "stitchcut" / "ui" / "__init__.py"), "PYMODULE"),
               ("PySide6", r"C:\elsewhere\PySide6\__init__.py", "PYMODULE")]
    toc.write_text(repr(("PYZ-00.pyz", entries)), encoding="utf-8")
    assert build_release.check_modules_come_from(tmp_path / "work", src) == []
    entries[1] = ("stitchcut.ui", str(REPO_ROOT / "stitchcut" / "ui" / "__init__.py"), "PYMODULE")
    toc.write_text(repr(("PYZ-00.pyz", entries)), encoding="utf-8")
    assert build_release.check_modules_come_from(tmp_path / "work", src) == [
        f"stitchcut.ui was taken from {entries[1][1]}, not from {src}"]


def test_a_qm_file_that_is_not_the_compiled_ts_stops_the_release(tmp_path):
    if not build_release._lrelease():
        pytest.skip("pyside6-lrelease is not available")
    (tmp_path / "stitchcut" / "i18n").mkdir(parents=True)
    for name in (build_release.TS_FILE, build_release.QM_FILE):
        shutil.copyfile(REPO_ROOT / name, tmp_path / name)
    assert build_release.check_translations(tmp_path) == []
    (tmp_path / build_release.QM_FILE).write_bytes((REPO_ROOT / build_release.QM_FILE).read_bytes()[:-1])
    assert "is not the compiled" in build_release.check_translations(tmp_path)[0]


# --- PySide6_Essentials: only the Qt the program uses -------------------------------------------

def _qt_modules_imported() -> dict[str, set[str]]:
    import ast

    files = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO_ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    found: dict[str, set[str]] = {}
    for name in files:
        path = REPO_ROOT / name
        if not path.is_file():
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            modules = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module] + ([f"PySide6.{a.name}" for a in node.names] if node.module == "PySide6" else [])
            for module in modules:
                parts = module.split(".")
                if parts[0] == "PySide6" and len(parts) > 1 and parts[1].startswith("Qt"):
                    found.setdefault(parts[1], set()).add(name)
    return found


def test_the_dependency_is_pyside6_essentials_from_the_tested_version_on():
    """6.5 was promised but never run: in Stage 9 it failed 871 of 2259 tests.  The lowest version
    asked for is the one the tests run on and the notices document."""
    tested = release_files.DOCUMENTED_VERSIONS["PySide6_Essentials"]
    dependencies = PYPROJECT["project"]["dependencies"]
    assert f"PySide6_Essentials>={tested}" in dependencies
    assert not [d for d in dependencies if d.split(">")[0].split("=")[0].strip().lower() == "pyside6"]
    assert f"PySide6_Essentials>={tested}" in (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").split()


def test_platformdirs_from_the_tested_version_on():
    """3.0.0 was promised; before 4.8.0 the data folder does not follow WIN_PD_OVERRIDE_LOCAL_APPDATA,
    so tests of the program in a process of its own would write into the real data folder."""
    wanted = f"platformdirs>={release_files.DOCUMENTED_VERSIONS['platformdirs']}"
    assert wanted in PYPROJECT["project"]["dependencies"]
    assert wanted in (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").split()


def test_every_qt_module_the_code_imports_is_in_pyside6_essentials():
    import importlib.metadata

    essentials = {Path(str(f)).name.split(".")[0] for f in importlib.metadata.distribution("PySide6_Essentials").files
                  if str(f).replace("\\", "/").startswith("PySide6/") and str(f).endswith(".pyd")}
    imported = _qt_modules_imported()
    assert {"QtCore", "QtGui", "QtWidgets", "QtNetwork"} <= set(imported)
    outside = {m: sorted(files) for m, files in imported.items() if m not in essentials}
    assert not outside, outside


def test_pyside6_and_its_addons_are_not_needed_to_build(monkeypatch):
    import importlib.metadata

    real = importlib.metadata.version

    def without(*missing):
        def version(dist):
            if dist in missing:
                raise importlib.metadata.PackageNotFoundError(dist)
            return real(dist)
        return version

    monkeypatch.setattr(importlib.metadata, "version", without("PySide6", "PySide6_Addons"))
    assert release_files.check_versions() == []
    monkeypatch.setattr(importlib.metadata, "version", without("PySide6_Essentials"))
    assert release_files.check_versions() == ["PySide6_Essentials is not installed, documented 6.12.0"]
