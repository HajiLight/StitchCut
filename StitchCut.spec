# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build of StitchCut.  tools/build_release.py runs it; it can also be run directly:
#     pyinstaller StitchCut.spec
# What is left out of the package and why, and the license files added to it: tools/release_files.py.

import sys
from pathlib import Path

sys.path.insert(0, str(Path(SPECPATH) / "tools"))
import release_files  # noqa: E402

_wrong_versions = release_files.check_versions()
if _wrong_versions:
    raise SystemExit(
        "[StitchCut.spec] The build environment differs from THIRD_PARTY_NOTICES.md: "
        + "; ".join(_wrong_versions)
        + ". Update the notices and DOCUMENTED_VERSIONS in tools/release_files.py first."
    )

a = Analysis(
    ['stitchcut/main.py'],
    # The stitchcut of this folder first: tools/build_release.py builds an export of a commit, and
    # the stitchcut installed for development (pip install -e) must not take its place.
    pathex=[SPECPATH],
    binaries=[],
    datas=[
        ('stitchcut/i18n', 'stitchcut/i18n'),
        ('stitchcut/resources', 'stitchcut/resources'),
        ('stitchcut/licenses', 'stitchcut/licenses'),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
a.binaries = release_files.filter_binaries(a.binaries)
a.datas = release_files.filter_datas(a.datas)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='StitchCut',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='stitchcut/resources/stitchcut.ico',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='StitchCut',
)

_app_dir = Path(DISTPATH) / 'StitchCut'
release_files.add_license_files(_app_dir)
_commit, _date = release_files.build_stamp()
release_files.write_inventory(_app_dir, _app_dir / 'PACKAGE_CONTENTS.md', commit=_commit, date=_date)
_problems = release_files.check_package(_app_dir)
if _problems:
    raise SystemExit("[StitchCut.spec] The package is not complete:\n  " + "\n  ".join(_problems))
