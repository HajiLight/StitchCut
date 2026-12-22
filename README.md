# StitchCut

[![Tests](https://github.com/HajiLight/StitchCut/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/HajiLight/StitchCut/actions/workflows/tests.yml) ![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg) ![Platform: Windows](https://img.shields.io/badge/Platform-Windows-brightgreen.svg) ![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg) ![Qt: PySide6 6.12](https://img.shields.io/badge/Qt-PySide6%206.12-green.svg)

[Polska wersja](README.pl.md)

**StitchCut** merges audio files and cuts them into pieces, without re-encoding where the format allows it. Every result is checked before it gets its final name.

![Merging three files: adding them, the conversion plan and the finished result](docs/images/merge-demo.gif)

## Features

- **Merge without re-encoding:** WAV, MP3, Opus, AC-3 and WMA files with the same parameters are joined as they are.
- **Mix different files:** they are converted to a common format, and a plan shows first what changes and whether quality is lost.
- **Cut to the sample:** WAV and FLAC are cut exactly, by one range or a whole pasted list.
- **Checked results:** lossless and copied results are compared with the source files, not just opened.
- **Large files:** tested with WAV merges up to 200 GB.
- **Queue and history**, dark and light theme, English and Polish. Works with the keyboard alone and with Narrator.

From a video file, StitchCut uses only the audio track.

## Screenshots

| Merge | Cut: a pasted list of ranges |
|---|---|
| ![The Merge tab with three files of different formats](docs/images/merge.png) | ![The window for a pasted list of ranges, with the name of every piece](docs/images/cut-ranges.png) |
| **The conversion plan before work starts** | **A finished merge, checked sample by sample** |
| ![The conversion plan: what changes in each file](docs/images/conversion-plan.png) | ![The green banner of a finished merge of three FLAC files](docs/images/merge-done.png) |

## Download

**Windows only:** Windows 10 (version 1809) or newer, 64-bit, and FFmpeg 7.0 or newer.

1. Install FFmpeg: run `winget install Gyan.FFmpeg --source winget` in PowerShell.
2. Download `StitchCut-<version>-windows-x64.zip` from the [latest release](https://github.com/HajiLight/StitchCut/releases/latest).
3. Unpack it and run `StitchCut.exe`. Nothing else is installed.

> **Windows SmartScreen** may say "Windows protected your PC" on the first run, because `StitchCut.exe` has no digital signature. Click **More info**, then **Run anyway**.

To check the download, compare the output of `Get-FileHash` with `SHA256SUMS.txt` from the same release. The [user guide](docs/USER_GUIDE.md) covers other ways to install FFmpeg, the first start and common errors.

## Known limitations

- Mono files in a stereo result are 3 dB quieter (the FFmpeg standard).
- MP3 and Opus files joined without re-encoding have a short silence at each joint, usually up to 50 ms. Choose FLAC or WAV as the target format to avoid it.
- MP3, AAC and other lossy formats cut without re-encoding start and end on a frame of the codec, usually within 50 ms. Choose WAV or FLAC for an exact cut.
- After a lossy conversion only the length of the result is checked.
- Cover art is not carried over to a merged file.

The full list, with measurements, is in [StitchCut in detail](docs/DETAILS.md#known-limitations).

## Development

StitchCut is written in Python with PySide6 (Qt) and runs FFmpeg for all audio work. About 3000 automated tests run the real FFmpeg and compare the sound of the results with the sources.

To run it from source, with Python 3.11 or newer:

```powershell
git clone https://github.com/HajiLight/StitchCut.git
cd StitchCut
.\run.bat
```

Or without cloning: `uvx --from git+https://github.com/HajiLight/StitchCut stitchcut`.

[CONTRIBUTING.md](CONTRIBUTING.md) describes the code, the tests and building a release; [docs/TRANSLATING.md](docs/TRANSLATING.md) describes translations.

## Privacy

StitchCut works only on your computer: no telemetry, no update checks, no accounts. Settings, history and logs are in `%LOCALAPPDATA%\StitchCut\StitchCut`. [Every saved file and how to remove it](docs/DETAILS.md#privacy).

## License

[MIT License](LICENSE). Copyright (c) 2026 HajiLight.

The release also contains Qt and PySide6 6.12 (GNU LGPL version 3), Python and other parts, listed with their licenses in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The source code of Qt and PySide6 is in the Assets of every release (`Qt-6.12.0-and-PySide6-6.12.0-sources.zip`) and on [download.qt.io](https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/).

FFmpeg is not part of StitchCut and has [its own license](https://ffmpeg.org/legal.html).
