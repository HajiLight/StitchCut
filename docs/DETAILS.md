# StitchCut in detail

[Polska wersja](DETAILS.pl.md) · [README](../README.md) · [User guide](USER_GUIDE.md)

What exactly happens to the sound, what is checked, every known limitation and every file the program saves.

---

## What StitchCut does

### Merging

- Files with the same codec, sample rate, channels and bit depth are joined without re-encoding: WAV (PCM), MP3, Opus, AC-3, E-AC-3 and WMA. The audio packets of the sources reach the result unchanged; MP3 and Opus get a short silence at each joint (see Known limitations). M4A (AAC) from several files is encoded again (lossy, with the bitrate of the best file, at least 192 kb/s): a copy would leave a silence at each joint and a length in the header that does not match the sound. The sound of video files (MP4, MKV, MOV, WebM, AVI) is always decoded and encoded again, also with the same codec in every file: with Auto, AAC becomes M4A (AAC), Opus OPUS, Vorbis OGG, MP3 MP3, FLAC FLAC and PCM WAV; any other codec (for example AC-3 or E-AC-3) becomes OPUS from MKV and WebM and M4A (AAC) from MP4, MOV and AVI. The label and the plan say whether this is lossy.
- FLAC, ALAC and WavPack are encoded again without loss: the samples stay equal, but the files get a correct header. OGG Vorbis is always encoded again with loss, because every Vorbis file carries its own coding tables. ADPCM, GSM and G.723 in WAV become WAV PCM.
- Files with different parameters (for example 44.1 kHz with 48 kHz, mono with stereo, 16 bit with 24 bit) are each converted to a common format before they are joined. Before that you see a plan that says what will change: lossless, not bit-exact (for example resampling) or lossy. A plan for lossless conversions can be hidden with "Do not show this window for lossless conversions"; to see it again, tick "Show the conversion plan for lossless conversions too" in Settings.
- Target format: Auto (the format of the first file), FLAC, WAV, MP3, M4A (AAC) or OPUS. When MP3 or M4A is encoded again, the bitrate follows the best input and is at least 192 kb/s (MP3 below 32 kHz gets less, and the plan says how much); OGG gets the quality of the best input, at least q6.
- Order (**Sort By:**): "Manual / Drop Order" (the default) keeps the list as you build it: files added together (one drag, one choice in a dialog, a folder) go after the files already in the list, among themselves in name order as File Explorer shows it, numbers read as numbers (`track2` before `track10`); several dragged folders follow each other by their paths. The other modes put the whole list in order again after every addition: "Alphabetical" by name (the same rule), "Date in Filename (Chronological)" by the date in the file name (a file without a date in its name by its modification time), "File Modification Time (mtime)" by the modification time of the file.
- The result name comes from a template (date range, first file, folder name) or is typed by hand.

### Cutting

- Ranges are typed or pasted as a list: one range per line, times as `hh:mm:ss.ms` or `mm:ss.ms` (also over 100 hours), a dash (`-`, `–`, `—`) or a tab between them, and an optional label. Only times are read: words such as `from` and `to` are not, and a line with them is marked as wrong. `start` stands for the beginning of the recording and `end` for its end (`start - 04:53:25`, `01:05:35 - end`); Polish `początek` and `koniec` work too. The name of the file gets the real time of the end. The name of a cut is the name of the source, the start and the end, then the label (`recording_00h01m00s-00h02m30s_Intro.wav`); other patterns can be chosen. Bad lines and overlapping ranges are marked. Output names never collide.
- WAV, FLAC, WavPack and AIFF (also other uncompressed PCM) are cut exactly to the sample. Other formats with "Original (Direct Copy / Lossless)" are copied packet by packet, so a cut begins and ends on the frame borders of the codec (see Known limitations). A cut converted to WAV, FLAC, MP3, M4A, OPUS or OGG is decoded from the source.
- From a video file (MP4, MKV, MOV, WebM, AVI), "Original (Direct Copy / Lossless)" keeps the codec of the audio track in a file that fits it (AAC and ALAC to `.m4a`, AC3 to `.ac3`, E-AC3 to `.eac3`, FLAC to `.flac`, MP3 to `.mp3`, Opus to `.opus`, Vorbis to `.ogg`, PCM to `.wav`, other codecs, e.g. MP2, to `.mka`); PCM and FLAC tracks are stored exactly to the sample. A cut of a video file keeps the time of the video: where the video has no sound (the sound starts after the picture or ends before it), the cut has silence, up to the end of the video at most; "Original (Direct Copy / Lossless)" then encodes the sound of such a cut again (AAC, MP3, Opus, Vorbis, AC3 and E-AC3 with loss, ALAC without loss, the codecs that go to `.mka` as FLAC without loss), and the Cut tab and the task say so; a silence shorter than one frame of the codec is not added to such a copy, which is exact to one frame anyway.
- "Send to Cut View" passes a merged result straight to the Cut tab.

### Checking the result

Every result is checked before it gets its final name.

- WAV (PCM): the number of samples, and every input compared with its place in the result.
- FLAC, ALAC and WavPack from lossless sources, and cuts of them: the decoded samples are compared with the sources.
- Results joined or cut without re-encoding (MP3, Opus, WMA, AC-3, ...; M4A only when cut): the audio packets are compared byte by byte with the sources, and a copied cut must begin in the packet where its range begins.
- A conversion with loss (for example WAV to MP3, every OGG merge): only the length is checked.
- A result that fails the check is kept as `VALIDATION_FAILED_*` (`BLAD_WALIDACJI_*` when the program is in Polish), never deleted and never given the final name.

### Queue, history and messages

- Tasks run one after another in the background, with progress read from FFmpeg. The queue can be started, paused, reordered, retried and cancelled.
- History is saved to disk (`history.json`, up to 1000 tasks), with every attempt of a retried task. **Load into Cut** puts the recording, range and label of an earlier cut back into the Cut tab.
- Free disk space is checked before a task starts.
- After an error you get one sentence in the language of the program, with the full FFmpeg log behind a button. Unexpected errors are saved to `crash.log`.
- Polish and English, switched without a restart. Some technical texts, among them FFmpeg's own log, stay in English.
- Dark and light theme. Keyboard: Tab and Shift+Tab go through every control and out of the lists (arrows move inside a list), Ctrl+Tab switches the tabs, Ctrl+O adds files (Merge) or chooses the source (Cut), Ctrl+Enter starts the task of the tab, Ctrl+Q closes the program, F1 opens About, Esc closes a dialog.
- Screen readers: every control and dialog field has a name, and an error or a finished task is announced as soon as it appears (checked through Windows UI Automation and with Narrator).

---

## Known limitations

- **What the check cannot see.** After a conversion with loss only the length of the result is checked. A wrong order of files or other content of the same length would not be noticed there.
- **Cover art** is not carried over to a merged file. A cut keeps the cover in FLAC, MP3, M4A, AIFF (in an ID3 tag), OGG and OPUS results; OGG and OPUS hold it as a METADATA_BLOCK_PICTURE comment, up to 16 MiB (a larger cover is left out, the cut is made without it and the program log, `stitchcut.log`, says so). A WAV result has none: WAV has no standard place for a cover, which is a property of the format, not an error of the program. A WavPack result has none either: FFmpeg cannot write a cover to WavPack.
- **Mono in a stereo result is 3 dB quieter** than in the source. This is the FFmpeg standard for mixing one channel into two, and it is kept on purpose; the conversion plan says so before merging.
- **Cutting lossy formats with "Original (Direct Copy / Lossless)"** (a copy of the packets) is exact only to a frame of the codec. The length of a frame at 44.1 kHz: MP3 26 ms, AAC 23 ms, ALAC 93 ms, WMA 46 ms; Opus 20 ms; AC-3 32 ms at 48 kHz. Measured with FFmpeg 9.0.2: a copied cut of MP3 starts within 13 ms of the range, AC-3 within one frame (up to 34 ms at 44.1 kHz, also minutes into a raw .ac3 file), and an ALAC cut ends up to one frame after the range. Copied cuts of OGG (Vorbis) and Opus begin up to one packet after the start of the range (20 to 35 ms), never before it. A copied cut of a WMA made by FFmpeg (also a WMA result of StitchCut) begins within one frame of the range: up to 47 ms late in players based on FFmpeg, up to 37 ms early in Windows. A WMA whose metadata names neither FFmpeg nor Microsoft begins up to 72 ms late (Windows: up to 29 ms). FFmpeg reads a WMA made by Windows Media Foundation in packets of about 0.37 s, so its copied cut begins up to 0.39 s late. For a cut exact to the sample choose WAV or FLAC as the output format: a cut of a lossy source converted to another format holds, from its first sample to its last, the samples that decoding the whole source gives for the range.
- **WMA.** A WMA file whose metadata names neither FFmpeg nor Microsoft may lose its first frame (about 46 ms); the plan says so. A copied WMA cut begins on a packet. A WMA merge by copy has the padding of the last frame of each file at the joint (about 43 ms), part of the file itself. WMA files made by FFmpeg, also the WMA results of StitchCut, lose their first frame when another FFmpeg-based program reads them; Windows plays them whole. From a video file, "Original (Direct Copy / Lossless)" stores a WMA made by FFmpeg as FLAC in `.mka`, without loss: a copy of its packets began about two frames early (86 ms at 44.1 kHz). WMA below 8000 Hz is refused with a suggestion to use WAV.
- **MP3 and Opus merged by copy.** Each file begins with the delay of its encoder and ends with the padding of its last frame; a copy hides them only at the start and the end of the result, so each joint gets a short silence. Measured with FFmpeg 9.0.2 (files made by LAME and libopus): MP3 at 44.1 and 48 kHz up to 50 ms, at 32 kHz up to 67 ms, at 22.05 kHz up to 76 ms, at 8 kHz up to 210 ms; Opus up to 20 ms. The label and the plan give the upper limit for the files in the list. For joints without a gap choose FLAC or WAV as the target format: each file is then decoded on its own.
- **OGG and the LFE channel.** OGG stores the LFE channel of 5.1 sound up to about 2.5 dB louder, the more the higher the bass (a property of the libvorbis encoder); the plan says so. To keep LFE unchanged, choose FLAC or OPUS.
- **Very long merges.** When one merge has so many files that the Windows command line is too short (hundreds of files), FFmpeg reads them through a filter script. If such a list contains WMA files made by FFmpeg or WAV files with an unusual header, the program asks you to merge in smaller groups.
- **Channels.** FLAC, M4A, OPUS, MKA, MP3, WMA and AC-3 results with more than 8 channels are refused with a suggestion to use WAV; a conversion handles up to 36 channels. OPUS and OGG may store some layouts with more channels (for example 2.1 as 5.1); the extra channels are silent and the plan says so.
- **Sample rates** that an encoder cannot store (for example OGG above 200 kHz) are refused with a suggestion to use WAV.
- **Damaged samples.** Floating-point files with NaN, infinite values or values over 1000 times full scale are refused: the result would have clicks or loud noise.
- **Paths longer than 259 characters** work only when long paths are turned on in Windows (`LongPathsEnabled`, off by default). Without them the program says so before a task starts: for a file in the list, for the source of a cut, and for the result together with its working copies.
- **Cuts far into a very long file that is not WAV** (FLAC, WavPack, AIFF, the sound of a film) take longer to check when the result is lossless: the check decodes the source from its beginning. In a WAV file it goes straight to the cut.
- **Checked beyond the automated tests:** WAV merges of 20, 100 and 200 GB, compared with their sources sample by sample; Windows 11 without Python and without the Visual C++ runtime, with the ZIP marked as downloaded from the internet (Windows Sandbox); version 0.1.1 on clean Windows 11 26H2 and Windows Server 2019 (build 17763, the same as Windows 10 version 1809): start past the SmartScreen warning, merging, cutting from a pasted list, a 3.9 GB result, and FFmpeg ending together with the program; display scaling 150 % and 200 % on real monitors, 100 % to 250 % through Qt's scale factor; a hard disk, a NAS over the network (its address and a mapped letter, also with the server busy), a mapped drive whose server is gone, and a really full disk (before a task, while FFmpeg writes, and with the data folder on it); three hours of work in one window (memory, handles and threads stay level); the program used with the keyboard only, with Narrator, and with files dragged from File Explorer; merged and cut results listened to in VLC.
- **Linux and macOS** are not supported: there FFmpeg would not end together with the program (that uses a Windows job object), and the program was never run on them.
- **Untested:** Windows 10 itself (only Windows Server 2019 with the same build as version 1809); Windows 11 before 25H2; screen readers other than Narrator (NVDA, JAWS); listening in players other than VLC (the decoders of Windows itself were checked only by measurement).

---

## FFmpeg

StitchCut needs FFmpeg 7.0 or newer: a merge of very many files gives FFmpeg its filter graph in a file (`-/filter_complex`), an option form that FFmpeg 7.0 introduced. With an older FFmpeg a task stops before it starts and says which version was found. When the version cannot be read (for example a build from the FFmpeg development tree), the task runs and the Settings tab shows a warning.

FFmpeg encoders the formats need:

| Format | FFmpeg encoder |
|---|---|
| MP3 | `libmp3lame` |
| M4A (AAC) | `aac` |
| M4A (ALAC) | `alac` |
| OPUS | `libopus` |
| OGG (Vorbis) | `libvorbis` |
| FLAC | `flac` |
| WMA | `wmav2` |
| AC3 / E-AC3 | `ac3` / `eac3` |
| WavPack (WV) | `wavpack` |
| WAV, AIFF | `pcm_*` (in every FFmpeg build) |

`libmp3lame`, `libopus` and `libvorbis` are external libraries that some FFmpeg builds leave out. The builds of gyan.dev linked from [ffmpeg.org/download.html](https://ffmpeg.org/download.html) include them, also the "essentials" build. When an encoder is missing, the task ends with "This FFmpeg has no MP3 encoder, so nothing was saved." and nothing is written. The command `ffmpeg -encoders` lists the encoders of your FFmpeg.

---

## Privacy

StitchCut works only on this computer. It sends nothing over the network: no telemetry, no update checks, no accounts. This was checked in the code and on the running program (`tests/program/test_privacy.py`; the release program for 20 s with no network connection of its process). It starts no other program than FFmpeg and ffprobe, and File Explorer or the default program of a file when you ask it to show or open one.

What it saves, in the data folder `%LOCALAPPDATA%\StitchCut\StitchCut` (for example `C:\Users\<name>\AppData\Local\StitchCut\StitchCut`):

| File | What is in it |
|---|---|
| `workspace.json` | the last session: the files of Merge and Cut, the output folders, the cut ranges and labels, recently used files, settings (language, theme, start screen, FFmpeg and ffprobe paths, window size, whether the conversion plan is shown for lossless conversions) |
| `queue_state.json` | the queue: each task with the full paths of its files |
| `history.json` | up to 1000 finished tasks: full paths, the FFmpeg command and its log |
| `logs\stitchcut.log` (and `.1` to `.3`) | the program log, at most 4 files of 2 MB: full paths of files and folders, FFmpeg commands, errors |
| `crash.log` | only after an unexpected error: the technical report of the error, with paths |
| `stitchcut.lock` | while the program runs: makes sure only one copy uses this folder; holds the process number, the program name and the computer name; removed when the program closes, left after a crash until the next start |
| `*.corrupted` | only when a file above was damaged: the damaged copy, kept for you |

While a task runs, the folder also holds short-lived helper files (`concat_*.txt`, `filter_*.txt`, `.tmp_*`), and the output folder holds the result under a `.tmp_` name until it is checked. They are removed when the task ends, or at the next start after a crash.

StitchCut itself writes nothing to the Windows registry. The window for choosing files and folders does, as in every program: Qt, the library of the program's windows, remembers the last folder and the folders visited in it in the key `HKCU\Software\QtProject\OrganizationDefaults\FileDialog`, which all programs built with Qt share; the Windows window itself remembers the last folder under the name `StitchCut.exe` and the last files by type in `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\ComDlg32` (`LastVisitedPidlMRU`, `OpenSavePidlMRU`), as for every program.

To remove everything StitchCut saved: delete the data folder. The program folder itself is not changed while it runs. To clear the folders of the file window, delete the key `HKCU\Software\QtProject\OrganizationDefaults\FileDialog`; this affects every program built with Qt, which then opens its file window in its default folder. Windows keeps the lists of its window itself, for every program; StitchCut does not clear them.
