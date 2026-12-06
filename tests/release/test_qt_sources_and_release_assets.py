"""Licenses of the code of other authors inside Qt, and the source code of Qt in every release.

The Qt DLLs contain zlib, PCRE2, HarfBuzz, FreeType, libpng, libjpeg and more, whose BSD/MIT
style licenses ask for their notice and text to go with the binaries; before, the release folder
only pointed to the Qt documentation.  stitchcut/licenses/Qt-third-party.txt is now copied from the
official Qt source archives by tools/qt_third_party_notices.py.  The Qt libraries are used under
the LGPLv3, which brings in GPLv3 section 6: tools/release_assets.py puts the unchanged source
archives next to the program ZIP of every GitHub release, with SHA-256 sums, and the notices,
README and About window say so.

With STITCHCUT_QT_SOURCES set to a folder with the real archives, the last test also checks
those archives and that Qt-third-party.txt is exactly what they give.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import zipfile

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import qt_third_party_notices  # noqa: E402
import release_assets  # noqa: E402
import release_files  # noqa: E402

from stitchcut.licenses import LICENSES_DIR, QT_SOURCES_ASSET  # noqa: E402

QT_NOTICES = LICENSES_DIR / "Qt-third-party.txt"


# --- Qt-third-party.txt -----------------------------------------------------------------------------

def test_the_qt_notices_go_into_every_package():
    assert "Qt-third-party.txt" in release_files.LICENSE_TEXTS
    assert QT_NOTICES.is_file()
    notices = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "licenses/Qt-third-party.txt" in notices


@pytest.mark.parametrize("name", [
    "Data Compression Library (zlib)", "PCRE2 ", "HarfBuzz-NG", "Freetype 2", "LibPNG", "LibJPEG-turbo",
    # libtiff and libwebp came only with the plugins of qtimageformats, left out since redteam 3 (E-06).
    "The Public Suffix List", "Unicode Character Database",
    "Python 3.7.0",  # in libshiboken
])
def test_the_qt_notices_name_the_code_of_other_authors_in_the_libraries(name):
    entries = QT_NOTICES.read_text(encoding="utf-8").split(qt_third_party_notices.SEPARATOR)
    assert any(block.lstrip("\n").startswith(name) for block in entries), name


def test_every_qt_notice_entry_has_its_license_text_in_the_file():
    text = QT_NOTICES.read_text(encoding="utf-8")
    entries, _, texts = text.partition(f"{qt_third_party_notices.SEPARATOR}\nLICENSE TEXTS\n")
    assert texts, "no license texts"
    numbers = [line for line in entries.splitlines() if line.startswith("License texts:")]
    assert len(numbers) > 90
    present = set(re.findall(r"^\[(\d+)\] ", texts, re.MULTILINE))
    for line in numbers:
        named = re.findall(r"\[(\d+)\]", line)
        assert named, line
        assert set(named) <= present, line
    for archive in release_assets.SOURCES:
        assert archive.name in text.splitlines()[3], archive.name  # the head names every archive read


def _tar_xz(path: Path, files: dict[str, str]) -> Path:
    with tarfile.open(path, "w:xz") as tar:
        for name, content in files.items():
            data = content.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def test_the_notices_are_copied_word_for_word_and_each_text_once(tmp_path):
    attribution = [
        {"Name": "Foo", "Version": "1.0", "QtUsage": "Used in\tQt Gui.", "License": "MIT License", "LicenseId": "MIT",
         "Copyright": ["Copyright (c) 2001 Foo Author", "Copyright (c) 2002 Other Author"]},
        {"Name": "Bar", "LicenseId": "(Zlib OR MIT) AND BSD-3-Clause", "LicenseFile": "../COMMON-LICENSE",
         "Copyright": "Copyright (c) Bar"},
    ]
    raw_tab = json.dumps(attribution).replace("\\t", "\t")  # Qt's files have raw tabs in strings
    archive = _tar_xz(tmp_path / "qtfoo-src.tar.xz", {
        "qtfoo/LICENSES/MIT.txt": "MIT text\r\n",
        "qtfoo/LICENSES/Zlib.txt": "zlib text\n",
        "qtfoo/src/3rdparty/COMMON-LICENSE": "MIT text\n",  # the same text as LICENSES/MIT.txt
        "qtfoo/src/3rdparty/foo/qt_attribution.json": raw_tab,
    })
    made = qt_third_party_notices.collect([archive])
    assert "Foo 1.0\nQt source archive: qtfoo-src.tar.xz; file: src/3rdparty/foo/qt_attribution.json" in made
    assert "Used in Qt: Used in\tQt Gui." in made
    assert "Copyright (c) 2001 Foo Author\nCopyright (c) 2002 Other Author" in made
    assert made.count("MIT text") == 1 and made.count("zlib text") == 1
    assert "License texts: [1]\n" in made          # Foo: MIT
    assert "License texts: [2], [1]\n" in made     # Bar: Zlib, MIT (BSD-3-Clause has no file here)


@pytest.mark.parametrize("entry, expected", [
    ({"Name": "NoText", "LicenseId": "Unknown-1.0"}, "entries without a license text"),
    ({"Name": "BadFile", "LicenseId": "MIT", "LicenseFile": "NOT-THERE"}, "names NOT-THERE"),
])
def test_an_entry_without_its_license_text_stops_the_script(tmp_path, entry, expected):
    archive = _tar_xz(tmp_path / "q.tar.xz", {"q/LICENSES/MIT.txt": "MIT text\n",
                                              "q/src/x/qt_attribution.json": json.dumps(entry)})
    with pytest.raises(qt_third_party_notices.NoticeError, match=expected):
        qt_third_party_notices.collect([archive])


# --- the source archives and the Assets of a release ------------------------------------------------

def _fake_sources(folder: Path, notices_file: Path) -> Path:
    """Small archives under the real names, the Qt checksum files for them, and their notices."""
    folder.mkdir()
    md5 = []
    for source in release_assets.SOURCES:
        _tar_xz(folder / source.name, {
            f"{source.name[:-7]}/LICENSES/MIT.txt": f"MIT text of {source.name}\n",
            f"{source.name[:-7]}/src/3rdparty/x/qt_attribution.json": json.dumps({"Name": source.name, "LicenseId": "MIT"}),
        })
        data = (folder / source.name).read_bytes()
        if source.algorithm == "md5":
            md5.append(f"{hashlib.md5(data).hexdigest()}  {source.name}\n")
        else:
            (folder / source.checksum_file).write_text(f"{hashlib.sha256(data).hexdigest()}  {source.name}\n")
    (folder / release_assets.QT_MD5SUMS).write_text("0" * 32 + "  qtother-everywhere-src.tar.xz\n" + "".join(md5))
    notices_file.write_text(qt_third_party_notices.collect([folder / s.name for s in release_assets.SOURCES]),
                            encoding="utf-8", newline="\n")
    return folder


def _complete_package(root: Path) -> Path:
    from tests.release.fake_package import make_package
    return make_package(root)


@pytest.fixture
def sources(tmp_path, monkeypatch):
    notices_file = tmp_path / "Qt-third-party.txt"
    monkeypatch.setattr(qt_third_party_notices, "OUT_FILE", notices_file)
    return _fake_sources(tmp_path / "sources", notices_file)


def test_archives_matching_the_checksum_files_of_qt_pass(sources):
    assert release_assets.verify_sources(sources) == []


@pytest.mark.parametrize("damage, expected", [
    (lambda s: (s / "qtsvg-everywhere-src-6.12.0.tar.xz").write_bytes(b"changed"), "qtsvg-everywhere-src-6.12.0.tar.xz: md5"),
    (lambda s: (s / "pyside-setup-everywhere-src-6.12.0.tar.xz").write_bytes(b"changed"), "pyside-setup-everywhere-src-6.12.0.tar.xz: sha256"),
    (lambda s: (s / "qtbase-everywhere-src-6.12.0.tar.xz").unlink(), "missing qtbase-everywhere-src-6.12.0.tar.xz"),
    (lambda s: (s / "md5sums.txt").unlink(), "missing md5sums.txt"),
])
def test_a_changed_or_missing_archive_is_reported(sources, damage, expected):
    damage(sources)
    problems = release_assets.verify_sources(sources)
    assert any(p.startswith(expected) for p in problems), problems


def test_the_assets_are_the_program_zip_the_unchanged_sources_and_their_sums(sources, tmp_path):
    package = _complete_package(tmp_path / "StitchCut")
    program_zip, sources_zip, sums = release_assets.make_assets(package, sources, tmp_path / "assets", version="9.8.7")

    assert program_zip.name == "StitchCut-9.8.7-windows-x64.zip"
    with zipfile.ZipFile(program_zip) as zf:
        names = set(zf.namelist())
        assert {"StitchCut/StitchCut.exe", "StitchCut/LICENSE.txt", "StitchCut/THIRD_PARTY_NOTICES.md",
                "StitchCut/licenses/LGPL-3.0.txt", "StitchCut/licenses/Qt-third-party.txt"} <= names
        assert zf.testzip() is None

    assert sources_zip.name == QT_SOURCES_ASSET
    with zipfile.ZipFile(sources_zip) as zf:
        for name in [*release_assets.CHECKSUM_FILES, *(s.name for s in release_assets.SOURCES)]:
            assert zf.read(name) == (sources / name).read_bytes(), name
        readme = zf.read("README.txt").decode("utf-8")
    assert "LGPL-3.0.txt" in readme
    for source in release_assets.SOURCES:
        assert source.url in readme

    lines = sums.read_text(encoding="utf-8").splitlines()
    assert lines == [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in (program_zip, sources_zip)]


@pytest.mark.parametrize("spoil, expected", [
    (lambda pkg, src, out: (pkg / "licenses" / "Qt-third-party.txt").unlink(), "missing licenses/Qt-third-party.txt"),
    (lambda pkg, src, out: (src / "qttranslations-everywhere-src-6.12.0.tar.xz").write_bytes(b"x"), "qttranslations"),
    (lambda pkg, src, out: qt_third_party_notices.OUT_FILE.write_text("other notices"), "Qt-third-party.txt differs"),
    (lambda pkg, src, out: (out.mkdir(), (out / "old.zip").write_bytes(b"x")), "is not empty"),
])
def test_no_assets_when_something_is_wrong(sources, tmp_path, spoil, expected):
    package = _complete_package(tmp_path / "StitchCut")
    out = tmp_path / "assets"
    spoil(package, sources, out)
    with pytest.raises(release_assets.AssetError, match=expected):
        release_assets.make_assets(package, sources, out)
    assert not out.exists() or [p.name for p in out.iterdir()] == ["old.zip"]


def test_the_sources_asset_has_the_documented_qt_version():
    version = release_files.DOCUMENTED_VERSIONS["PySide6"]
    assert QT_SOURCES_ASSET == f"Qt-{version}-and-PySide6-{version}-sources.zip"
    assert {s.name for s in release_assets.SOURCES} == {
        f"{m}-everywhere-src-{version}.tar.xz" for m in ("qtbase", "qtsvg", "qttranslations", "pyside-setup")}


@pytest.mark.parametrize("document", ["THIRD_PARTY_NOTICES.md", "README.md", "README.pl.md"])
def test_the_documents_say_where_the_qt_source_code_is(document):
    text = (REPO_ROOT / document).read_text(encoding="utf-8")
    assert QT_SOURCES_ASSET in text
    assert "Assets" in text
    assert "https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/" in text


def test_the_about_window_says_where_the_qt_source_code_is():
    from stitchcut.i18n.catalog import set_application_language
    from stitchcut.ui.about_dialog import AboutDialog

    for lang, words in (("en", "Source code of Qt and PySide6"), ("pl", "Kod źródłowy Qt i PySide6")):
        set_application_language(lang)
        try:
            dlg = AboutDialog()
            text = dlg.lbl_sources.text()
            assert words in text and QT_SOURCES_ASSET in text and "download.qt.io" in text, text
            dlg.close()
        finally:
            set_application_language("en")


@pytest.mark.skipif(not os.environ.get("STITCHCUT_QT_SOURCES"), reason="STITCHCUT_QT_SOURCES is not set")
def test_the_real_qt_archives_and_the_notices_made_from_them():
    folder = Path(os.environ["STITCHCUT_QT_SOURCES"])
    assert release_assets.verify_sources(folder) == []
    assert release_assets.check_notices(folder) == []


# --- Microsoft Distributable Code (VC++ runtime) ---------------------------------------------------

def test_the_conditions_of_the_vc_runtime_are_stated_in_the_notices():
    """Python's LICENSE.txt: distributors "must require distributors and external end users to agree"."""
    notices = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    section = notices.split("## 4. Microsoft Visual C++ Runtime", 1)[1].split("\n## 5.", 1)[0]
    assert "you agree to keep the conditions above" in section
    assert "ZIP file without an installer" in section  # said honestly: nothing is clicked to accept
