# StitchCut user guide

[Polska wersja](USER_GUIDE.pl.md) · [README](../README.md)

This guide covers installing FFmpeg on Windows, the first start of StitchCut and the common errors. The messages are quoted as the program shows them in English; with the program in Polish, see the Polish version of this guide.

---

## 1. Getting StitchCut

Download `StitchCut-<version>-windows-x64.zip` from the Assets of a release on [GitHub Releases](https://github.com/HajiLight/StitchCut/releases), unpack it to any folder and run `StitchCut.exe`. Nothing is installed, and the program folder is not changed while the program runs. Windows SmartScreen may warn on the first run because the file has no digital signature; the [README](../README.md#download) explains the warning and how to check the file against `SHA256SUMS.txt`.

---

## 2. Installing FFmpeg

StitchCut does all audio work with FFmpeg and reads files with ffprobe, which comes with FFmpeg. FFmpeg is not included in StitchCut, so you install it once yourself. StitchCut needs FFmpeg 7.0 or newer.

### Way A: winget (recommended)

Open PowerShell and run:

```powershell
winget install Gyan.FFmpeg --source winget
```

This installs the "full" release build of gyan.dev and puts `ffmpeg` and `ffprobe` on the system `PATH`. Start StitchCut again afterwards: a program that is already open does not see the new `PATH`.

Keep `--source winget`: without it, the older winget of a freshly installed Windows 11 can stop with a certificate error of the Microsoft Store source. If Windows does not know the command `winget`, use way B.

### Way B: download a build

1. Open [ffmpeg.org/download.html](https://ffmpeg.org/download.html). In the Windows part it links to two builds: [Windows builds from gyan.dev](https://www.gyan.dev/ffmpeg/builds/) and [Windows builds by BtbN](https://github.com/BtbN/FFmpeg-Builds/releases).
2. Take a release build, not a build of the development tree. At gyan.dev that is "release essentials" or "release full"; both contain the encoders StitchCut needs. At BtbN take a "gpl" build of release branch 7.0 or newer; the "lgpl" builds leave out some libraries.
3. Unpack the archive to a folder that stays, for example `C:\Tools\ffmpeg`. The `bin` folder inside holds `ffmpeg.exe` and `ffprobe.exe`.
4. Set both files in StitchCut, as described in the next part. Instead, you can add the `bin` folder to the `PATH` of Windows and start StitchCut again.

---

## 3. Setting FFmpeg in StitchCut

Open the **Settings** tab, group **FFmpeg & External Tools**:

- **FFmpeg Executable Path:** and **FFprobe Executable Path:** an empty field means the copy on the system `PATH` ("Default system PATH (ffmpeg)"). **Browse...** chooses a file. A path typed here is used as it is: if it is wrong, StitchCut does not fall back to another copy.
- **Test & Verify Version** starts both programs and shows the result under the button. A change of the paths applies at once, without saving or restarting.

What the test can show:

| Message | Meaning |
|---|---|
| "FFmpeg and FFprobe are properly installed and functional." followed by the first line of `ffmpeg -version` | Everything is in order. |
| "Test failed: this FFmpeg is version 6.1.1, and StitchCut needs FFmpeg 7.0 or newer. Install a newer FFmpeg as described below or set the path to a newer copy above." (with the version that was found) | The FFmpeg is too old. Install a newer one (part 2) or set the path to a newer copy. |
| "The FFmpeg version could not be read. StitchCut needs FFmpeg 7.0 or newer; with an older one some tasks will fail." after the success message | The version line has no release number, for example a build of the development tree ("ffmpeg version N-..."). StitchCut lets it work; if tasks fail, use a release build. |
| "Test failed: FFmpeg or FFprobe could not be started. Check the paths above or install FFmpeg as described below." | A path is wrong, or FFmpeg is not installed. |
| "Test failed: FFmpeg or FFprobe does not work correctly (exit codes: ffmpeg {0}, ffprobe {1})." | A program was started but ended with an error: the file is probably not FFmpeg, or the build is damaged. |

Every task also reads the FFmpeg version before it starts. With a version below 7.0 the task stops before FFmpeg gets it, with the message "This FFmpeg is version 6.1.1, and StitchCut needs FFmpeg 7.0 or newer, so nothing was started. Install a newer FFmpeg ('winget install Gyan.FFmpeg --source winget') or set its path in Settings." (with the version that was found).

---

## 4. First start

- The program starts in English with the dark theme. **Settings → Language:** switches to Polski at once; **Theme:** switches to Light.
- **Startup Behavior:** decides what the next start shows: "Restore last session" (the default), "Show welcome start dialog" or "Clean start (empty workspace)".
- When FFmpeg cannot be found, a bar at the top of the window says "FFmpeg was not found, so merging and cutting will not work. Install it by running 'winget install Gyan.FFmpeg --source winget' in PowerShell and restart StitchCut, or set the paths to its files in Settings.", with the button **Open Settings**. The status bar says "Warning: FFmpeg is missing from PATH or settings".
- Only one copy of StitchCut runs at a time. Starting it again brings the open window forward.
- Settings, the session, the queue, the history and the logs are kept in `%LOCALAPPDATA%\StitchCut\StitchCut`; the [details](DETAILS.md#privacy) list every file.

A first task: in **Merge**, add two or more files with **Add Files...** (Ctrl+O) or by dragging them into the list (with "Manual / Drop Order", the default of **Sort By:**, files added together go after those already there, in name order; the other modes sort the whole list again: by name, by the date in the file name, or by modification time), choose the output folder and click **Merge Now** (Ctrl+Enter). In **Cut**, choose a source file, type a start and an end or paste a list of ranges with **Paste Range List...**, choose the formats and click **Cut Now**. Tasks run in the **Queue** tab; finished ones are in **History**.

---

## 5. Common errors

The program shows one sentence; **Show Details** opens the technical text and the FFmpeg log. The messages below are quoted as the program shows them; `{0}` stands for a name, a folder or a number.

### FFmpeg or ffprobe is missing

- "FFmpeg was not found, so these files cannot be analysed. See the Settings tab." (Merge) or "FFmpeg was not found, so this file cannot be analysed. See the Settings tab." (Cut)
- "FFmpeg and ffprobe were not found. Install FFmpeg or set their paths in the Settings tab."
- "FFmpeg could not be started. Install it or set its path in the Settings tab."

What to do: install FFmpeg (part 2), or set both paths in Settings and click **Test & Verify Version** (part 3). After installing with winget, start StitchCut again.

- "The FFmpeg file set in Settings does not exist: {0}. Correct the path or clear the field to use FFmpeg from the system."

What to do: correct the path, or clear the field so that StitchCut uses FFmpeg from the system `PATH`.

### FFmpeg has no encoder for the format

- "This FFmpeg has no {0} encoder, so nothing was saved. Install the full FFmpeg ('winget install Gyan.FFmpeg --source winget') or set its path in Settings."

What to do: some FFmpeg builds leave out `libmp3lame` (MP3), `libopus` (OPUS) or `libvorbis` (OGG). Install a build that has them (part 2), or choose another format. `ffmpeg -encoders` lists the encoders of your FFmpeg.

### FFmpeg is too old

- "This FFmpeg is version {0}, and StitchCut needs FFmpeg 7.0 or newer, so nothing was started. Install a newer FFmpeg ('winget install Gyan.FFmpeg --source winget') or set its path in Settings."

What to do: install FFmpeg 7.0 or newer. If several copies are installed, set the path to the newer one in Settings: an older copy may come first on the `PATH`.

### Not enough disk space

- Before a task: "Not enough disk space: about {0} MB needed, {1} MB free ({2}). Free some space or choose another output folder."
- While writing: "Not enough disk space in the folder {0}. Free some space or choose another folder."

What to do: free space on that drive, or choose an output folder on another drive. The estimate includes a safety margin.

### A file cannot be read

- "Warning: cannot read the file {0}: {1}." or, for several files, "Warning: files that cannot be read ({0}): {1}.", where the reason is one of: "does not exist", "empty file", "locked by another program, or no permission", "damaged, or not an audio or video file".
- "Warning: damaged samples (NaN, infinity or over 1000 times full scale) in {0}. The result would have clicks or loud noise: repair the file in an audio editor, or remove it from the list."

What to do: check that the file exists and plays in another program. A file locked by another program is read again when you come back to the StitchCut window after closing that program. A file with damaged samples has to be repaired in an audio editor or removed from the list.

### Network drive or folder not available

- "The folder {0} is not available: it does not exist, or the drive or network share does not respond. Choose another folder."
- "No permission to write in the folder {0}. Choose another folder or check its permissions."

What to do: check that the network drive is connected and the server answers, or choose a local folder. A server that does not answer does not freeze the window, but the task waits for the system's answer (about 20 seconds) before this message.

### The result fails the check

- A message that begins with "Validation error:" and names the kept file, whose name begins with `VALIDATION_FAILED_`.

What to do: the file is kept for you and never gets the final name. Look at the details; the cause is usually in the source files (a damaged file, a file that ends early). The kept file can be deleted when it is not needed.

### StitchCut is already running

- "StitchCut is already running but does not respond. Close it in Task Manager, or wait and try again."

What to do: the other copy holds the data folder. Wait a moment, or end it in Task Manager.

### Other errors

- "FFmpeg could not process the files and nothing was saved. The cause is in the details."

What to do: when FFmpeg names the cause, its line follows the sentence, for example "FFmpeg: [wavpack] invalid block size: 4". Open **Show Details**; FFmpeg's own lines are at the end. If the program itself fails, it saves `crash.log` in the data folder.
