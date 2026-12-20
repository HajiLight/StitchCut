# Changelog

All notable changes of StitchCut are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## 0.1.3 (2026-12-20)

### Changed

- The name of a cut is now the name of the recording, the time, then the label: `recording_00h01m00s-00h02m30s_Intro.wav`. A cut to the end of the recording has the real time of the end in its name. Other patterns can still be chosen.
- A range is two times with a dash or a tab between them. `start` and `end` stand for the beginning and the end of the recording (`start - 04:53:25`, `01:05:35 - end`), and a colon right after the range is allowed. The words `from`, `to`, `od` and `do` are no longer read: a line such as `00:10 to 00:20` is marked as wrong.
- A pasted list comes back when its window is closed without cutting. Lines with errors stay in the window to be corrected.
- "Open Output Folder" opens the folder with the new file selected.
- A long list of ranges shows up faster, and its table shows full headers and the end of long file names.

### Fixed

- A new recording in the Cut tab no longer takes over the label, the range and the output folder of the previous one. A folder chosen by hand stays.
- After a restart, a label with the word `end` or with a time in it no longer changes the saved range.
- A recording, the files to merge or an output folder on an unplugged disk or a server that does not answer are no longer forgotten at the next start. The recording comes back when you return to the window once the disk is there again.
- A damaged file that FFmpeg takes for lyrics is refused. Merging put one second of silence in its place.
- The taskbar shows the StitchCut icon after an update, not an empty one.

## 0.1.2 (2026-12-07)

### Changed

- Cuts from large WAV files are checked much faster. The check now goes straight to the place of the cut instead of reading the source from its beginning, and still compares every sample. Ten seconds from the end of a 200 GB file: under a second instead of 17 minutes.

### Fixed

- The mouse wheel no longer changes a drop-down list under the pointer. Scrolling a tab could pick another file name template, format or bitrate unnoticed, and the program remembered it.
- The command for installing FFmpeg, in the program and in the guides, is now `winget install Gyan.FFmpeg --source winget`. Without the last part, the older winget of a freshly installed Windows 11 stopped with a certificate error.

## 0.1.1 (2026-12-07)

### Fixed

- A result over 2 GiB no longer ends the program. In 0.1.0 StitchCut closed without a message after it had merged or cut and checked such a file, just before the file got its final name; the next start then removed the temporary file. Source files were never changed.

## 0.1.0 (2026-12-06)

The first public release.

### Requirements

- Windows only: Windows 11, 64-bit (the only tested system). Linux and macOS are not supported.
- FFmpeg 7.0 or newer with ffprobe, installed separately (tested with 9.0.2).
- To run from source: Python 3.11 or newer (the tests run on 3.11.9) and PySide6 as the `PySide6_Essentials` package, 6.12.0 or newer (the tested version).

### Merging

- Joins files with the same codec, sample rate, channels and bit depth without re-encoding: WAV (PCM), MP3, Opus, AC-3, E-AC-3, WMA; MP3 and Opus with a short silence at each joint, which the label and the plan state. Encodes M4A (AAC) from several files again (lossy), because a copy has a silence at each joint and a wrong length in its header.
- Encodes FLAC, ALAC and WavPack again without loss; encodes OGG Vorbis again with the quality of the best input, at least q6.
- Converts files with different parameters to a common format and shows a plan of what changes (lossless, not bit-exact, lossy) before it starts.
- Target formats: Auto (the format of the first file), FLAC, WAV, MP3, M4A (AAC), OPUS.
- Sorting by the date in the file name, by modification time, alphabetically or by hand; result names from templates.
- Takes the audio track of video files (MP4, MKV, MOV, WebM, AVI); that sound is always decoded and encoded again (with Auto: AAC to M4A, Opus to OPUS, Vorbis to OGG, MP3 to MP3, FLAC to FLAC, PCM to WAV, other codecs such as AC-3 to OPUS from MKV and WebM, to M4A from MP4, MOV and AVI).

### Cutting

- Range lists typed or pasted: one range per line, times over 100 hours, several separators, optional labels; bad and overlapping lines are marked.
- WAV, FLAC, WavPack and AIFF cut exactly to the sample; other formats copied packet by packet ("Original") or converted to WAV, FLAC, MP3, M4A, OPUS or OGG, with the samples that decoding the whole source gives for the range.
- A cut of a video file keeps the time of the video: where the video has no sound, the cut has silence.
- Cover art and tags of the source are kept where the result can hold them (FLAC, MP3, M4A, AIFF, OGG, OPUS).
- Several output formats in one batch; names that never collide.

### Checking

- Every result is checked before it gets its final name: samples bit for bit (WAV, FLAC, ALAC, WavPack, also floating point), audio packets (copies) or length (lossy conversions).
- A result that fails the check is kept as `VALIDATION_FAILED_*` (`BLAD_WALIDACJI_*` in Polish).
- Files with damaged floating-point samples and files cut off in the middle are refused before work starts; a file is recognised by its content, not by its extension.

### Program

- Background queue with pause, reordering, retry and cancel; history of up to 1000 tasks.
- Free disk space checked before every task; FFmpeg version checked before every task.
- One sentence for every error in the language of the program, the FFmpeg log behind a button.
- English and Polish, switched without a restart; dark and light theme; keyboard shortcuts.
- Usable with the keyboard only; every control has a name for screen readers, and errors and finished tasks are announced to them.
- Paths longer than 259 characters on Windows without long paths turned on are refused before work starts, with the reason.
- Works offline: no network connections, no telemetry. Data in `%LOCALAPPDATA%\StitchCut\StitchCut`.
- Release package with license texts, third-party notices, the list of its files with SHA-256 checksums, and the source code of Qt and PySide6 as a separate release asset.

[StitchCut in detail](docs/DETAILS.md#known-limitations) lists the known limitations.
