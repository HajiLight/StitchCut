# Third-Party Notices and Licenses

StitchCut is licensed under the MIT License (`LICENSE`, in the release folder `LICENSE.txt`).
This file lists the software of other authors that the Windows release folder of StitchCut
contains (`StitchCut.exe` and `_internal`), its version, its license, and where its source code is.

- Full license texts: the `licenses` folder next to `StitchCut.exe` (in the repository: `stitchcut/licenses`).
- Every file of the release folder, with its part, size and checksum: `PACKAGE_CONTENTS.md` next to
  `StitchCut.exe` (made by `tools/release_files.py` at each build).
- The versions below are checked by the build: it stops when the build environment has other ones.

FFmpeg is **not** part of StitchCut or of its release folder (section 8).

---

## 1. Qt 6.12.0

- **What:** the Qt libraries in `_internal\PySide6`: `Qt6Core.dll`, `Qt6Gui.dll`, `Qt6Widgets.dll`,
  `Qt6Network.dll`, `Qt6Svg.dll`, the plugins in `_internal\PySide6\plugins` (platforms, styles,
  the ICO and SVG image formats, icon engines, TLS, network information, TUIO touch) and the Polish translation of
  Qt's own texts, `_internal\PySide6\translations\qtbase_pl.qm`. They come from the
  `PySide6_Essentials` 6.12.0 wheel of PyPI.
- **Copyright:** Copyright (C) The Qt Company Ltd. and other contributors.
- **License:** Qt is offered under LGPL-3.0-only, GPL-2.0-only or GPL-3.0-only (or a commercial
  license). StitchCut uses Qt under the **GNU Lesser General Public License version 3** (LGPLv3).
  Texts: `licenses/LGPL-3.0.txt` and `licenses/GPL-3.0.txt` (the LGPLv3 adds permissions to the GPLv3,
  so both texts belong together).
- **Using your own Qt:** StitchCut is linked to Qt dynamically. The Qt libraries are separate DLL files
  in `_internal\PySide6`, and StitchCut works with any interface-compatible build of Qt 6.12 put in their
  place under the same file names. StitchCut does not check or lock these files. The MIT License of
  StitchCut does not restrict modifying Qt or reverse engineering for debugging such modifications.
- **Source code:** every GitHub release of StitchCut has, next to the program ZIP, the file
  `Qt-6.12.0-and-PySide6-6.12.0-sources.zip` in its Assets: the official source archives below,
  unchanged, with the checksum files of the Qt Project (`md5sums.txt` and the `.sha256` file of
  pyside-setup), made by `tools/release_assets.py`. The same archives are on the Qt Project's server:
  - <https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/qtbase-everywhere-src-6.12.0.tar.xz>
    (Qt Core, Gui, Widgets, Network, the platform, style, TLS, image-format ICO, network
    information and TUIO plugins)
  - <https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/qtsvg-everywhere-src-6.12.0.tar.xz>
    (Qt SVG and its plugins)
  - <https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/qttranslations-everywhere-src-6.12.0.tar.xz>
    (translations)
  - Git: <https://code.qt.io/cgit/qt/qtbase.git/tag/?h=v6.12.0> and the repositories of the other modules.
- **Third-party code inside Qt:** Qt contains code of other authors under their own licenses (for
  example zlib, PCRE2, HarfBuzz, FreeType, libpng, the Public Suffix List).
  `licenses/Qt-third-party.txt` lists each of them with its version, use in Qt, license and copyright,
  and has the full license texts: copied word for word by `tools/qt_third_party_notices.py` from the
  `qt_attribution.json` files and license files of the source archives above (it includes entries
  Qt uses only on other systems or for its tests and tools). The Qt documentation has the same list:
  <https://doc.qt.io/qt-6/licenses-used-in-qt.html>.

Not part of the release folder, although the PySide6 wheels have them: Qt Virtual Keyboard (offered
only under GPLv3 or a commercial license), Qt PDF, Qt Quick and QML, Qt OpenGL, the software OpenGL
library `opengl32sw.dll` (Mesa llvmpipe), OpenSSL for the Qt TLS plugin, and the image-format plugins
GIF, JPEG, ICNS, TGA, TIFF, WBMP and WebP (with libjpeg, libtiff and libwebp). StitchCut does not use them;
the build leaves them out (`tools/release_files.py`). Qt uses the ICU library of Windows
(`icuuc.dll` in the Windows system folder); ICU is not part of the release folder.

## 2. PySide6 6.12.0 and shiboken6 6.12.0 (Qt for Python)

- **What:** the Python bindings of Qt: `_internal\PySide6\pyside6.abi3.dll`, `_internal\PySide6\Qt*.pyd`,
  `_internal\shiboken6`, and their Python modules inside `StitchCut.exe`. From the `PySide6_Essentials`
  and `shiboken6` 6.12.0 wheels of PyPI.
- **Copyright:** Copyright (C) The Qt Company Ltd. and other contributors.
- **License:** LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only (the `License` field of the wheels);
  StitchCut uses them under the **LGPLv3**, texts `licenses/LGPL-3.0.txt` and `licenses/GPL-3.0.txt`.
  What section 1 says about using your own build applies here too. The Python modules of PySide6 and
  shiboken6 are compiled into `StitchCut.exe` and cannot be replaced there as files: to use changed
  ones, build StitchCut from the source code of its repository (`StitchCut.spec`,
  `tools/build_release.py`, MIT License) with your own PySide6 and shiboken6 (LGPLv3, section 4(d)(0)).
- **Source code:** in the same `Qt-6.12.0-and-PySide6-6.12.0-sources.zip` of the release Assets
  (section 1), and on the Qt Project's server:
  <https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/pyside-setup-everywhere-src-6.12.0.tar.xz>,
  Git: <https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.0>. The code of other authors in
  shiboken6 (parts of Python 3.7) is in `licenses/Qt-third-party.txt` too.

## 3. Python 3.11.9

- **What:** the Python interpreter and standard library: `_internal\python311.dll`, `python3.dll`,
  the `.pyd` modules, `libffi-8.dll`, `libssl-3.dll`, `libcrypto-3.dll`, `base_library.zip`, and the
  compiled standard library inside `StitchCut.exe`. From the Python 3.11.9 installer for Windows (64-bit)
  of python.org (build `tags/v3.11.9:de54cf5`, MSC v.1938).
- **Copyright:** Copyright (c) 2001 Python Software Foundation; All Rights Reserved (and the other
  notices of `licenses/Python-LICENSE.txt`).
- **License:** Python Software Foundation License Version 2, full text with the history of the
  software in `licenses/Python-LICENSE.txt` (the `LICENSE.txt` of the Python installation).
- **Changes made to Python** (PSF License, point 3): none. The interpreter and the standard library
  are used as python.org distributes them; PyInstaller compiles the standard library to bytecode and
  packs it into `base_library.zip` and `StitchCut.exe`.
- **Software incorporated in Python**, texts in `licenses/Python-LICENSE.txt` and
  `licenses/Python-incorporated-software.txt` (the section "Licenses and Acknowledgements for
  Incorporated Software" of the Python 3.11.9 documentation):
  - OpenSSL 3.0.13 (`libssl-3.dll`, `libcrypto-3.dll`): Apache License 2.0.
  - zlib 1.3.1 (in `python311.dll`): zlib license.
  - bzip2 1.0.8 (`_bz2.pyd`): bzip2 license.
  - expat 2.6.0 (`pyexpat.pyd`): MIT license.
  - libmpdec 2.5.1 (`_decimal.pyd`): BSD 2-Clause license.
  - libffi (`libffi-8.dll`): MIT license. Its version is not written in the file.
  - liblzma of XZ Utils (`_lzma.pyd`): its version is not written in the file, and the license
    files of Python do not list it.
- **Source code:** <https://www.python.org/downloads/release/python-3119/>.

## 4. Microsoft Visual C++ Runtime

- **What:** `_internal\VCRUNTIME140.dll` and `VCRUNTIME140_1.dll` (version 14.38.33126.1, copied from
  the Python installation), `_internal\PySide6\MSVCP140.dll`, `MSVCP140_1.dll`, `MSVCP140_2.dll`,
  `VCRUNTIME140.dll`, `VCRUNTIME140_1.dll` and `_internal\shiboken6\MSVCP140.dll`, `VCRUNTIME140.dll`,
  `VCRUNTIME140_1.dll` (version 14.44.35211.0, from the PySide6 and shiboken6 wheels).
- **Copyright:** © Microsoft Corporation. All rights reserved.
- **License:** Microsoft Distributable Code. The conditions are in `licenses/Python-LICENSE.txt`,
  section "Additional Conditions for this Windows binary build". StitchCut keeps them: the copyright,
  trademark and patent notices of these files are not changed; the name StitchCut does not use a
  Microsoft trademark and does not suggest that the program comes from Microsoft; the files run only on
  Windows; StitchCut is not a malicious, deceptive or unlawful program. Whoever passes StitchCut on must
  keep these conditions too.
- **Your agreement:** By using or passing on the Microsoft Visual C++ runtime files of this release
  folder, you agree to keep the conditions above: you do not change their copyright, trademark or patent
  notices, do not use Microsoft's trademarks in a way that suggests the program comes from or is endorsed
  by Microsoft, run them only on Microsoft operating systems, and do not include them in malicious,
  deceptive or unlawful programs. StitchCut is given out as a ZIP file without an installer, so there is
  no separate step where these terms are accepted; this notice is where they are stated.

## 5. PyInstaller 6.22.3

- **What:** the bootloader, which is the program part of `StitchCut.exe`, the PyInstaller loader modules
  (`pyimod01_archive` … `pyimod04_pywin32`) and the run-time hooks `pyi_rth_inspect`,
  `pyi_rth_multiprocessing`, `pyi_rth_pkgutil`, `pyi_rth_pyside6` and `_pyi_rth_utils`, embedded in
  `StitchCut.exe`.
- **Copyright:** Copyright (c) 2010-2023, PyInstaller Development Team; Copyright (c) 2005-2009,
  Giovanni Bajo; based on previous work under copyright (c) 2002 McMillan Enterprises, Inc.
- **License:** GNU General Public License version 2 or later, with the Bootloader Exception: the authors
  "give you unlimited permission to link or embed compiled bootloader and related files into
  combinations with other programs, and to distribute those combinations without any restriction coming
  from the use of those files". The run-time hooks and the additional run-time modules are under the
  Apache License 2.0. Full text: `licenses/PyInstaller-COPYING.txt` (the `COPYING.txt` of the
  PyInstaller wheel, with the texts of the GPLv2 and the Apache License 2.0). The files are not changed.
  The PyInstaller wheel has no `NOTICE` file.
- **Source code:** <https://github.com/pyinstaller/pyinstaller/tree/v6.22.3>.

## 6. platformdirs 4.13.7

- **What:** Python modules inside `StitchCut.exe` (where the data folder of the program is).
- **Copyright:** Copyright (c) 2010-202x The platformdirs developers.
- **License:** MIT License, text `licenses/platformdirs-LICENSE.txt`.
- **Source code:** <https://github.com/tox-dev/platformdirs>.

## 7. Installation from source or a wheel

Installed with `pip` (from source or a wheel), StitchCut contains only its own code, its translations,
icon and the texts of `stitchcut/licenses`. PySide6 (the `PySide6_Essentials` package), shiboken6 and
platformdirs are installed as separate packages with their own license information, and Python is the
user's own.

## 8. FFmpeg (not included)

StitchCut does not contain FFmpeg, in the repository, in the wheel or in the release folder. It runs the
programs `ffmpeg` and `ffprobe` that the user installs (or points to in Settings) as separate processes
and talks to them through their command line and output. Builds of FFmpeg are licensed under the LGPL 2.1
or later, or under the GPL 2 or later (or GPL 3), depending on how they were built; that license applies to
the copy the user installs: <https://ffmpeg.org/legal.html>.

If a release of StitchCut ever contains `ffmpeg.exe` and `ffprobe.exe`, then, for those files: the license
of that exact build must be included, its full source code must be offered (for the GPL and the LGPL), and
the build configuration must be named. A GPL build is a separate program, so the license of StitchCut
does not have to change, but these notices and the About window have to.
