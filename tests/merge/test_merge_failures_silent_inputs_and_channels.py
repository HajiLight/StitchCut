"""Merge Now that fails at once, an input without sound, 24 bit and surround sound in a merge."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

import stitchcut.services.queue_manager as queue_manager_module
from stitchcut.core.models import (
    MergeTaskConfig,
    TaskStatus,
)
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_command_built, wait_for_merge_files
from tests.queue.test_paused_queue_and_ffmpeg_end_off_the_window_thread import (
    write_pcm_wav,
)

FFMPEG = shutil.which("ffmpeg")


requires_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")


def run_ffmpeg(args: list[str]) -> None:
    res = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"Fixture generation failed: {res.stderr[-800:]}")


def ffprobe_sample_fmt(path: Path) -> str:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=sample_fmt,bits_per_raw_sample,codec_name",
         "-of", "default=nw=1", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return res.stdout


def test_merge_now_that_fails_at_once_says_so_and_unlocks_the_tab(tmp_path, monkeypatch):
    """Merge Now must surface a start failure and re-enable the controls.

    queue_manager._process_next_task() reports a start-up failure *synchronously*,
    inside add_task() and run_tasks_now(), i.e. before merge_view._on_merge_now_clicked() has
    stored the returned task id in self._active_merge_task_id. The error handler
    therefore compares against None, drops the message, and the trailing
    _update_ui_state() disables every control because the stored id belongs to a task
    that has already failed.
    """
    a = write_pcm_wav(tmp_path / "a.wav")
    b = write_pcm_wav(tmp_path / "b.wav", seconds=0.30)

    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)
    view.txt_output_dir.setText(str(tmp_path))
    view.set_files([a, b])
    wait_for_merge_files(view)

    def boom(*args, **kwargs):
        raise RuntimeError("simulated ffmpeg start-up failure")

    monkeypatch.setattr(queue_manager_module, "build_merge_command", boom)

    assert view.btn_merge_now.isEnabled(), "precondition: Merge Now must start enabled"
    view._on_merge_now_clicked()
    wait_for_command_built(qm)  # the command is built off the GUI thread

    task = qm.get_task(view._active_merge_task_id) if view._active_merge_task_id else None

    # The batch already finished (and failed) by the time the id is stored.
    assert task is not None, "view did not record any task id"
    assert task.status is TaskStatus.FAILED, f"expected FAILED, got {task.status}"

    breaches: list[str] = []
    if "simulated" not in view.lbl_status.text():
        breaches.append("the start-up error was swallowed (never shown to the user)")
    if view.lbl_status.text().strip() == "Merging in progress...":
        breaches.append("status label still claims 'Merging in progress...' for a finished batch")
    if not view.btn_merge_now.isEnabled():
        breaches.append("Merge Now stayed disabled forever although nothing is running")
    assert not breaches, "GUI state machine breached after an immediate failure: " + "; ".join(breaches)


@requires_ffmpeg
def test_an_input_without_sound_does_not_shift_the_other_inputs(tmp_path):
    """An input without audio must not shift the filtergraph onto the wrong input.

    If metadata were indexed by list position ('probed_metadatas[i]') instead of by
    path, the *next* file's audio stream would be attributed to the current input: the
    graph would reference [0:a] for a file that has no audio, and replace a real 2 s
    track with digital silence.  The graph must be keyed by path, and an input that was
    read and really has no audio stream must get anullsrc.

    (Originally this simulated a failed probe.  Since then an input ffprobe cannot read
    stops the merge with an error instead of becoming silence, see
    tests/input_files/test_merge_unreadable_input.py; here the probe is real and input #0
    genuinely has no audio.)
    """
    import stitchcut.services.ffmpeg_builder as fb

    video_only = tmp_path / "noaudio.mp4"
    run_ffmpeg([
        FFMPEG, "-y", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=0.10",
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video_only),
    ])
    with_audio = tmp_path / "tone.mp4"
    run_ffmpeg([
        FFMPEG, "-y", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=2.0",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(with_audio),
    ])

    out = tmp_path / "merged.mp4"
    cmd = fb.build_merge_command(MergeTaskConfig(
        input_paths=(video_only, with_audio), output_path=out,
        target_format="mp4", use_filter_complex=True))

    filter_arg = cmd.args[cmd.args.index("-filter_complex") + 1]
    # Input #0 has no audio stream, so no [0:a] link may exist for it.
    assert "[0:a]" not in filter_arg, (
        "the filtergraph consumed an audio stream from input #0 (which has none) "
        f"because metadata indices shifted: {filter_arg}"
    )
    assert "anullsrc" in filter_arg, (
        f"no silence source for the audio-less input: {filter_arg}"
    )

    proc = subprocess.run(cmd.args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace", timeout=180)
    assert proc.returncode == 0, proc.stderr[-800:]


@requires_ffmpeg
def test_flac_24_bit_merged_to_wav_stays_24_bit(tmp_path):
    """A lossless merge of 24-bit sources into WAV must stay 24-bit.

    conversion_plan derives target_codec = pcm_s24le and reports no bit-depth
    reduction, but the concat-demuxer conversion branch of build_merge_command
    hard-codes '-c:a pcm_s16le'. The plan shown to the user and the executed command
    disagree, and 8 bits per sample are discarded without warning.
    """
    from stitchcut.core.audio_metadata import probe_media_file
    from stitchcut.services.conversion_plan import build_conversion_plan

    flacs = []
    for name in ("r1.flac", "r2.flac"):
        p = tmp_path / name
        run_ffmpeg([
            FFMPEG, "-y", "-f", "lavfi",
            "-i", "sine=frequency=440:sample_rate=48000:duration=0.25",
            "-af", "aformat=sample_fmts=s32", "-c:a", "flac",
            "-bits_per_raw_sample", "24", str(p),
        ])
        flacs.append(p)

    metas = [probe_media_file(p) for p in flacs]
    assert all(m.primary_audio.bit_depth == 24 for m in metas), (
        "fixture is not 24-bit: " + str([m.primary_audio.bit_depth for m in metas])
    )

    out = tmp_path / "merged.wav"
    plan = build_conversion_plan(metas, target_format="auto",
                                custom_target_path=out)
    cfg = MergeTaskConfig(input_paths=tuple(flacs), output_path=out, target_format="wav")
    cmd = build_merge_command(cfg)

    # What the user was promised vs. what will actually be executed:
    assert plan.target_codec == "pcm_s24le"
    assert "-c:a" in cmd.args
    executed_codec = cmd.args[cmd.args.index("-c:a") + 1]

    proc = subprocess.run(cmd.args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace", timeout=120)
    assert proc.returncode == 0, proc.stderr[-800:]

    produced = probe_media_file(out)
    assert produced.primary_audio.bit_depth == 24, (
        f"merge executed '{executed_codec}' while the plan promised "
        f"{plan.target_codec}; output bit depth is "
        f"{produced.primary_audio.bit_depth}: {ffprobe_sample_fmt(out)}"
    )


@requires_ffmpeg
def test_a_surround_merge_keeps_six_channels(tmp_path):
    """A 6-channel merge must stay 6-channel unless the user asked otherwise.

    The video branch of build_merge_command hard-codes
    'aformat=sample_rates=48000:channel_layouts=stereo' and '-c:a aac -b:a 192k',
    so a 5.1 project is folded to stereo without any warning, while
    build_conversion_plan (the dialog the user confirms) reports 6 target channels.
    """
    from stitchcut.core.audio_metadata import probe_media_file
    from stitchcut.services.conversion_plan import build_conversion_plan

    sources = []
    for name, sr in (("s1.mp4", 48000), ("s2.mp4", 44100)):
        p = tmp_path / name
        run_ffmpeg([
            FFMPEG, "-y", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=0.4",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={sr}:duration=0.4",
            "-af", "aformat=channel_layouts=5.1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(p),
        ])
        sources.append(p)

    metas = [probe_media_file(p) for p in sources]
    assert all(m.primary_audio.channels == 6 for m in metas), "fixture is not 5.1"

    out = tmp_path / "merged.mp4"
    plan = build_conversion_plan(metas, target_format="mp4", custom_target_path=out)
    assert plan.target_channels == 6, "plan must target the source layout"

    cfg = MergeTaskConfig(input_paths=tuple(sources), output_path=out,
                          target_format="mp4", use_filter_complex=True)
    cmd = build_merge_command(cfg)
    filter_arg = cmd.args[cmd.args.index("-filter_complex") + 1]

    proc = subprocess.run(cmd.args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace", timeout=180)
    assert proc.returncode == 0, proc.stderr[-800:]

    produced = probe_media_file(out).primary_audio
    assert produced.channels == 6, (
        f"5.1 project was downmixed to {produced.channels} channels "
        f"(plan promised {plan.target_channels}); filter: {filter_arg}"
    )
