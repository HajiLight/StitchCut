# Contributing to StitchCut

Bug reports, suggestions and code changes are welcome. This file describes the rules of the code, the development setup and the tests.

---

## Rules of the code

1. **No data loss.** StitchCut works on the user's own recordings. A result is written under a `.tmp_*` name, checked, and only then renamed with `os.replace`; a source file is never changed.
2. **Tests with every change.** Every feature and every fix comes with tests in `tests/` (see [Tests](#tests)). A test for a fix should fail on the code before the fix.
3. **Clear errors.**
   - No broad `except Exception: pass` and no silently swallowed errors. Catch specific exceptions (`OSError`, `ValueError`, `json.JSONDecodeError`, ...).
   - No private or machine-specific paths (`C:\Users\YourName\...`) in code or tests. Use `tmp_path`, the data folder or settings.
   - Production code does not know about tests: no branches for a test platform, no hooks that only tests set. Tests replace what they need (for example a dialog's `exec`) from `tests/`. `tests/program/test_program_code_rules.py` checks the code for such branches.
   - Settings go to `workspace.json` in the data folder, not to `QSettings` or the registry (`tests/program/test_settings_stay_in_the_data_folder.py` and `tests/program/test_program_code_rules.py` check this).

---

## Development setup

Needed: Windows (the only tested system), Python 3.11 or newer, FFmpeg 7.0 or newer with ffprobe on the `PATH`, and Git. The tests run on Python 3.11.9 only; the program also started on 3.14.7 (through `uvx`). PySide6 comes as the `PySide6_Essentials` package, 6.12.0 or newer (6.5 failed the tests).

```bash
git clone https://github.com/HajiLight/StitchCut.git
cd StitchCut
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .[dev]
```

`[dev]` adds pytest, coverage and PyInstaller, which builds `StitchCut.exe` (`python tools/build_release.py`, see [Releases](#releases)).

---

## Repository layout

```
StitchCut/
├── stitchcut/                     # The program
│   ├── core/                      # Models and functions without Qt windows
│   │   ├── audio_metadata.py      # Reading files with ffprobe, damaged samples
│   │   ├── error_text.py          # One sentence for an error of the operating system
│   │   ├── ffmpeg_version.py      # The FFmpeg version and the minimum it must have
│   │   ├── filename_utils.py      # Sorting, name templates, known extensions
│   │   ├── models.py              # Tasks, ranges, stream parameters
│   │   ├── paths.py               # Data folder, network paths
│   │   ├── process_utils.py       # Hidden child processes, work on the Qt thread pool
│   │   ├── time_utils.py          # Times and range lines (also over 100 hours)
│   │   └── wav_samples.py         # Samples of WAV files of every header kind
│   ├── services/                  # Work without windows
│   │   ├── audio_validator.py     # Check of every result
│   │   ├── content_check.py       # Comparison of samples and packets with the sources
│   │   ├── conversion_plan.py     # What a merge does to the sound
│   │   ├── disk_space.py          # Free space before a task
│   │   ├── ffmpeg_builder.py      # FFmpeg commands for merging and cutting
│   │   ├── history_service.py     # history.json
│   │   ├── os_utils.py            # Opening files and folders in Windows
│   │   ├── process_runner.py      # Running FFmpeg with progress
│   │   ├── queue_manager.py       # The queue and queue_state.json
│   │   ├── single_instance.py     # Only one copy of the program per data folder
│   │   └── workspace.py           # workspace.json: session and settings
│   ├── ui/                        # Qt windows and tabs
│   │   ├── main_window.py, merge_view.py, cut_view.py, queue_view.py,
│   │   │   history_view.py, settings_view.py   # The main window and its tabs
│   │   ├── about_dialog.py, conversion_plan_dialog.py, paste_ranges_dialog.py,
│   │   │   welcome_dialog.py, error_display.py # Dialogs
│   │   ├── drop_down.py           # Drop-down list the mouse wheel does not change
│   │   ├── layouts/               # Layouts without texts
│   │   ├── table_columns.py       # Column widths of the tables
│   │   └── theme.py               # Dark and light theme
│   ├── i18n/                      # catalog.py (Polish texts), stitchcut_pl.ts, stitchcut_pl.qm
│   ├── licenses/                  # License texts shown by the About window
│   ├── resources/                 # Icons
│   └── __main__.py, main.py       # Start of the program
├── tools/
│   ├── build_release.py           # Builds a release from a commit (PyInstaller, ZIP, SHA256SUMS.txt)
│   ├── release_assets.py          # ZIP files and SHA256SUMS.txt of a release
│   ├── release_files.py           # PACKAGE_CONTENTS.md of a build
│   ├── qt_third_party_notices.py  # licenses/Qt-third-party.txt
│   ├── sync_translations.py       # catalog.py -> stitchcut_pl.ts -> stitchcut_pl.qm
│   ├── run_tests.py               # pytest with its real exit code in test_wynik.txt
│   ├── coverage_qt_threads.py     # Coverage, also of Qt worker threads
│   └── make_icon.py               # stitchcut.ico from the SVG icon
├── tests/                         # Tests, one folder per function (see CONTRIBUTING.md)
├── docs/                          # User guide, translating, details, package contents, images of the README
├── run.bat                        # Start from source
├── StitchCut.spec                 # PyInstaller settings
└── pyproject.toml                 # Project, dependencies, pytest settings
```

---

## Tests

### Running them

```bash
python tools/run_tests.py
```

This runs the standard suite (about 3000 tests, 20 to 25 minutes on the development computer). It shows pytest's output and writes it to `test_wynik.txt`; the last line of that file is pytest's real exit code, for example `EXIT CODE: 0`. Any arguments are passed to pytest, for example `python tools/run_tests.py tests/cut`.

**Only the exit code says whether a run passed.** The process can crash after the last test has passed, and the summary line cannot show that. In that case the script adds `FAILURE: all tests passed, but the process did not end cleanly.` and exits with a non-zero code itself; Windows crash codes are written readably, for example `EXIT CODE: 3221226505 (0xC0000409)`. Check the code on its own (in PowerShell `$LASTEXITCODE`), not through a pipe such as `| tail`, which replaces it with its own.

Markers (`pyproject.toml`):

- `slow`: 5 long tests: WAV merges over 2 GiB and over 4 GiB, closing the program during the check of a large result, and a real release build. They are left out by default (`-m "not slow"` in `addopts`). Run them with `python tools/run_tests.py -m slow`, or everything with `-m ""`.
- `timing`: 19 tests that assert a time limit (for example that the window stays responsive while 50 files are added or while a network drive does not answer, or that 300 files are joined quickly). They run in every normal run. Leave them out only when measuring coverage, which makes the code several times slower: `-m "not slow and not timing"`.

`tools/coverage_qt_threads.py` measures coverage, also of code that runs on Qt worker threads.

GitHub runs the suite for every push to `main` and every pull request (`.github/workflows/tests.yml`), on Windows, in five parts at the same time and with the library versions of a release. It leaves out `slow` and `timing`: a shared computer is too small for the first and too uneven for the second, so both run on the development computer before a release.

### What they check

- **The sound itself, not only that a file exists.** The tests make their own audio files with FFmpeg (tones of known frequency per file and per channel, impulses at known samples, every WAV header kind) and compare the results: samples byte by byte for lossless results, the tone of each part and each channel for converted ones, the audio packets for copies, the exact sample where a cut starts.
- **Real FFmpeg, real Qt.** Commands run on the installed FFmpeg and ffprobe. Where a test needs FFmpeg to fail in a certain way (a missing encoder, an old version, no output file), it puts a small `.bat` program at the FFmpeg path that gives that answer; most of them pass everything else to the real FFmpeg. Qt runs with the `offscreen` platform, so no display is needed.
- **The real window and queue.** The tests of the tabs open the real `MainWindow` or a real tab, fill in fields, click the buttons, and wait for the real `QueueManager` and `FFmpegProcessRunner` to finish; messages are checked in English and in Polish.
- **Nothing outside the test folders changes.** A fixture in `tests/conftest.py` gives the run its own data folder and fails a test that changes the registry keys `HKCU\Software\StitchCut` or `HKCU\Software\QtProject`.

### Layout of `tests/`

One folder per function of the program:

| Folder | What it covers |
|---|---|
| `cut/` | Cutting: formats, bit depth, ranges to the end, video sources, batches |
| `merge/` | Merging: copy and conversion, channel layouts, sample rates, large files |
| `validation/` | The check of every result: samples, packets, lengths, tolerances |
| `ranges/` | Time fields and pasted range lists |
| `names/` | Result names, templates, collisions, unusual characters |
| `input_files/` | Unreadable, damaged, dropped and locked input files |
| `queue/` | The queue, the FFmpeg runner, progress, cancelling |
| `history/` | The history and its file |
| `session/` | Saving and restoring the session and the queue, damaged state files |
| `tools/` | FFmpeg and ffprobe: paths in Settings, missing tools and encoders, too old FFmpeg |
| `languages/` | Translations, Polish plurals, switching the language |
| `window/` | Layout, keyboard, screen reader names, contrast, responsiveness |
| `program/` | Start and closing, child processes, privacy, rules of the code |
| `release/` | The release build, license files, release assets, `run.bat`, `tools/run_tests.py` |

Shared helpers are in `tests/` itself: `conftest.py` (fixtures), `media_files.py` and `media_fixtures.py` (generated audio, fake FFmpeg), `qt_wait.py` (waiting for the window and the queue), `plan_words.py`, `registry_snapshot.py`.

---

## Releases

### Building `StitchCut.exe`

In the virtual environment, after `pip install -e .[dev]` (it installs PyInstaller 6.22.3, the version named in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)):

```powershell
python tools\build_release.py --dist-dir dist
dist\StitchCut\StitchCut.exe
```

This builds the program folder from the working folder as it is, to try it out.

A release is built only from a commit: the script stops when tracked files have changes that are not committed.

```powershell
python tools\build_release.py
```

It exports the commit into a temporary folder, builds it there and writes `StitchCut-<version>-windows-x64.zip`, the ZIP with the source code of Qt and `SHA256SUMS.txt` into `release\StitchCut-<version>-<commit>-<date>`. The commit and the date are also in `PACKAGE_CONTENTS.md` inside the ZIP and in the comment of the ZIP. The source archives of Qt must be in the folder `StitchCut-qt-sources-6.12.0` next to the repository; `python tools\release_assets.py --download ..\StitchCut-qt-sources-6.12.0` downloads them (about 75 MB). `python tools\build_release.py --wheel` builds the wheel of the commit and checks what is in it.

### Rules of a release

- **Slow tests first.** Run `python tools/run_tests.py -m slow` before every release: the standard suite leaves out the merges over 2 GiB and over 4 GiB.
- **Only from a commit.** The script stops when tracked files have changes that are not committed. It builds an export of the commit, checks that every module in `StitchCut.exe` comes from that export and writes the commit and the date into the name of the output folder, into `PACKAGE_CONTENTS.md` and into the comment of the program ZIP.
- **One version.** `__version__` in `stitchcut/__init__.py`, `version` in `pyproject.toml` and the first heading of `CHANGELOG.md` are the same; the About window and the ZIP name take it from `__version__` (`tests/release/test_build_release.py`).
- **What goes into the package.** `tools/release_files.py` lists every library and data file the build leaves out, each with its reason (`EXCLUDED_BINARIES`, `EXCLUDED_DATAS`), and describes every file that goes in (`PACKAGE_PARTS`). The build stops at a file that is not described.
- **License texts** are kept byte for byte (`.gitattributes`), so the package from an export has the bytes of the working folder.
- **Qt source archives.** They are kept outside the repository, in `StitchCut-qt-sources-<Qt version>` next to it, until the release is published; the script checks them against the checksum files of the Qt Project and against `stitchcut/licenses/Qt-third-party.txt` before it builds. When PySide6 changes version: change `DOCUMENTED_VERSIONS` in `tools/release_files.py` and the notices, download the new archives with `python tools/release_assets.py --download ../StitchCut-qt-sources-<new version>`, write `stitchcut/licenses/Qt-third-party.txt` again with `python -I tools/qt_third_party_notices.py <the archives>`, and change `QT_SOURCES_ASSET` in `stitchcut/licenses/__init__.py` and the links in `THIRD_PARTY_NOTICES.md` and the README. The build stops while any of these does not match.

## Code style

- **Typing**: standard type hints (`from __future__ import annotations`, `Path`, `list[str]`, ...).
- **Formatting**: PEP 8. Keep functions small and clearly scoped.
- **Texts in two languages**: every text of a window is written as `self.tr("...")`, with its Polish text in `stitchcut/i18n/catalog.py`; then run `python tools/sync_translations.py`. [docs/TRANSLATING.md](docs/TRANSLATING.md) describes the details. A test fails when this step is forgotten.
- **Logging**: `logging.getLogger(__name__)`, no `print()` in the program.

---

## Pull requests

1. Make a branch for the change.
2. Write commit messages that say what changed and why.
3. Run `python tools/run_tests.py` and check that the exit code is 0.
4. Describe in the pull request what the change does and how it was checked.
