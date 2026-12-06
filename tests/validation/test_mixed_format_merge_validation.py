"""Tests for mixed format merge validation, sample calculation, and conversion plan."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import subprocess

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.filename_utils import (
    format_recorder_date_range,
    parse_date_pattern_from_filename,
    render_merge_filename_template,
)
from stitchcut.core.models import (
    MergeTaskConfig,
    is_lossy_codec,
)
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if not app:
        app = QApplication([])
    return app


def _generate_sine_wav(path: Path, duration_sec: float, sample_rate: int = 44100, channels: int = 1) -> None:
    """Generates a clean synthetic PCM WAV file using ffmpeg."""
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", f"sine=frequency=440:sample_rate={sample_rate}:duration={duration_sec}",
        "-ac", str(channels),
        "-c:a", "pcm_s16le",
        str(path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _convert_to_format(src: Path, dst: Path, codec: str | None = None, sample_rate: int | None = None, channels: int | None = None) -> None:
    """Converts a source audio file to the target format with ffmpeg."""
    cmd = ["ffmpeg", "-y", "-i", str(src)]
    if codec:
        cmd.extend(["-c:a", codec])
    if sample_rate:
        cmd.extend(["-ar", str(sample_rate)])
    if channels:
        cmd.extend(["-ac", str(channels)])
    cmd.append(str(dst))
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_mixed_format_sample_calculation_and_validation(tmp_path: Path):
    """Verifies that MP3 duration_ts in 1/14112000 is correctly converted to audio samples,

    and synthetic FLAC + MP3 + WAV merge passes validation.
    """
    f_wav = tmp_path / "part1.wav"
    f_flac = tmp_path / "part2.flac"
    f_mp3 = tmp_path / "part3.mp3"

    _generate_sine_wav(f_wav, duration_sec=2.0, sample_rate=48000, channels=2)
    _convert_to_format(f_wav, f_flac, codec="flac", sample_rate=44100, channels=2)
    _convert_to_format(f_wav, f_mp3, codec="libmp3lame", sample_rate=44100, channels=1)

    meta_wav = probe_media_file(f_wav)
    meta_flac = probe_media_file(f_flac)
    meta_mp3 = probe_media_file(f_mp3)

    assert meta_wav.primary_audio is not None
    assert meta_flac.primary_audio is not None
    assert meta_mp3.primary_audio is not None

    # MP3 probe verification
    assert is_lossy_codec(meta_mp3.primary_audio.codec_name)
    assert meta_mp3.primary_audio.bit_depth is None
    # duration_ts should be large (e.g. clock frequency), but calculated samples must be ~88200
    calc_samples = meta_mp3.primary_audio.calculate_samples(target_sample_rate=44100)
    assert 87000 <= calc_samples <= 92000

    # Execute merge using build_merge_command
    merged_wav = tmp_path / "merged_out.wav"
    merge_cfg = MergeTaskConfig(
        input_paths=(f_wav, f_flac, f_mp3),
        output_path=merged_wav,
        use_filter_complex=True,
        target_format="wav",
    )
    cmd = build_merge_command(merge_cfg, temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    assert merged_wav.exists()

    # Validate output
    res = validate_merged_file(merged_wav, [f_wav, f_flac, f_mp3])
    assert res.is_valid is True, f"Validation failed: {res.error_message}"
    assert "tolerancyjna" in res.verification_level


def test_synthetic_mp3_flac_ogg_different_rates_and_channels(tmp_path: Path):
    """Regression test on synthetic MP3 + FLAC + OGG with different frequencies and channels.

    Verifies valid merge passes validation, and 1s discrepancy is strictly caught with neutral message."""
    f_wav_base1 = tmp_path / "base1.wav"
    f_wav_base2 = tmp_path / "base2.wav"
    f_wav_base3 = tmp_path / "base3.wav"

    f_mp3 = tmp_path / "in1.mp3"
    f_flac = tmp_path / "in2.flac"
    f_ogg = tmp_path / "in3.ogg"

    # Input 1: MP3, 44100 Hz, 1 channel (mono), 2.0s
    _generate_sine_wav(f_wav_base1, duration_sec=2.0, sample_rate=44100, channels=1)
    _convert_to_format(f_wav_base1, f_mp3, codec="libmp3lame", sample_rate=44100, channels=1)

    # Input 2: FLAC, 48000 Hz, 2 channels (stereo), 2.5s
    _generate_sine_wav(f_wav_base2, duration_sec=2.5, sample_rate=48000, channels=2)
    _convert_to_format(f_wav_base2, f_flac, codec="flac", sample_rate=48000, channels=2)

    # Input 3: OGG (Vorbis), 22050 Hz, 1 channel (mono), 1.5s
    _generate_sine_wav(f_wav_base3, duration_sec=1.5, sample_rate=22050, channels=1)
    _convert_to_format(f_wav_base3, f_ogg, codec="libvorbis", sample_rate=22050, channels=1)

    merged_wav = tmp_path / "merged_mixed.wav"
    merge_cfg = MergeTaskConfig(
        input_paths=(f_mp3, f_flac, f_ogg),
        output_path=merged_wav,
        use_filter_complex=True,
        target_format="wav",
    )
    cmd = build_merge_command(merge_cfg, temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    assert merged_wav.exists()

    # 1. Valid merge passes validation
    res = validate_merged_file(merged_wav, [f_mp3, f_flac, f_ogg])
    assert res.is_valid is True, f"Valid mixed merge failed validation: {res.error_message}"
    assert "tolerancyjna" in res.verification_level

    # 2. 1-second discrepancy is detected and rejected
    corrupted_wav = tmp_path / "corrupted_1s_shorter.wav"
    # Total duration is 2.0 + 2.5 + 1.5 = 6.0s; generate 5.0s corrupted output
    _generate_sine_wav(corrupted_wav, duration_sec=5.0, sample_rate=48000, channels=2)

    res_corrupted = validate_merged_file(corrupted_wav, [f_mp3, f_flac, f_ogg])
    assert res_corrupted.is_valid is False
    assert "nie przeszedł weryfikacji" in res_corrupted.user_message
    assert "niekompletny" not in res_corrupted.user_message



def test_validation_detects_one_second_discrepancy(tmp_path: Path):
    """Verifies that a 1-second discrepancy is strictly caught and rejected by validator."""
    f1 = tmp_path / "s1.wav"
    f2 = tmp_path / "s2.wav"
    _generate_sine_wav(f1, duration_sec=3.0, sample_rate=44100, channels=2)
    _generate_sine_wav(f2, duration_sec=3.0, sample_rate=44100, channels=2)

    # Output file is truncated to only 5.0s instead of 6.0s (1.0s missing)
    merged_truncated = tmp_path / "truncated.wav"
    _generate_sine_wav(merged_truncated, duration_sec=5.0, sample_rate=44100, channels=2)

    res = validate_merged_file(merged_truncated, [f1, f2])
    assert res.is_valid is False
    assert "nie odpowiada zawartości" in res.user_message or "różni się" in res.user_message


def test_mixed_frequency_validation_detects_50ms_shortage(tmp_path: Path):
    """Verifies that for mixed frequencies (resampling), a 50 ms shortage is detected and rejected.

    At 48 kHz, 50 ms = 2400 samples. The allowed resampler tolerance for 1 resampled stream is 64 samples.
    A 50 ms (2400 samples) truncation far exceeds 64 samples and must be caught.
    """
    f1 = tmp_path / "mixed_48k.wav"
    f2 = tmp_path / "mixed_44k.wav"
    _generate_sine_wav(f1, duration_sec=2.0, sample_rate=48000, channels=2)
    _generate_sine_wav(f2, duration_sec=2.0, sample_rate=44100, channels=2)

    # 1. Valid merge passes
    merged_valid = tmp_path / "merged_valid_48k.wav"
    merge_cfg = MergeTaskConfig(
        input_paths=(f1, f2),
        output_path=merged_valid,
        use_filter_complex=True,
        target_format="wav",
    )
    cmd = build_merge_command(merge_cfg, temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    res_valid = validate_merged_file(merged_valid, [f1, f2])
    assert res_valid.is_valid is True
    assert "64 próbek" in res_valid.verification_level

    # 2. Output shortened by exactly 50 ms (duration 3.950s instead of 4.0s = missing 2400 samples)
    shortened_wav = tmp_path / "shortened_50ms.wav"
    _generate_sine_wav(shortened_wav, duration_sec=3.950, sample_rate=48000, channels=2)

    res_short = validate_merged_file(shortened_wav, [f1, f2])
    assert res_short.is_valid is False
    assert "Sample count mismatch" in res_short.error_message
    assert "nie przeszedł weryfikacji" in res_short.user_message


def test_pure_wav_strict_zero_sample_tolerance(tmp_path: Path):
    """Verifies that merging identical sample-rate WAV files enforces exactly 0 sample tolerance."""
    f1 = tmp_path / "pcm1.wav"
    f2 = tmp_path / "pcm2.wav"
    _generate_sine_wav(f1, duration_sec=1.5, sample_rate=44100, channels=2)
    _generate_sine_wav(f2, duration_sec=2.5, sample_rate=44100, channels=2)

    merged_wav = tmp_path / "merged_pcm.wav"
    merge_cfg = MergeTaskConfig(
        input_paths=(f1, f2),
        output_path=merged_wav,
        use_filter_complex=False,
        target_format="wav",
    )
    cmd = build_merge_command(merge_cfg, temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    res = validate_merged_file(merged_wav, [f1, f2])
    assert res.is_valid is True
    assert "dokładna (0 próbek)" in res.verification_level


def test_conversion_plan_matches_ffmpeg_command(tmp_path: Path):
    """Verifies that ConversionPlan filter matches FFmpeg command arguments."""
    f_wav = tmp_path / "c1.wav"
    f_wav_tmp = tmp_path / "c2_tmp.wav"
    f_mp3 = tmp_path / "c2.mp3"
    _generate_sine_wav(f_wav, duration_sec=1.0, sample_rate=48000, channels=2)
    _generate_sine_wav(f_wav_tmp, duration_sec=1.0, sample_rate=44100, channels=1)
    _convert_to_format(f_wav_tmp, f_mp3, codec="libmp3lame")

    meta1 = probe_media_file(f_wav)
    meta2 = probe_media_file(f_mp3)

    out_file = tmp_path / "converted.wav"
    plan = build_conversion_plan([meta1, meta2], target_format="wav", output_path=out_file)

    assert not plan.is_stream_copy
    filter_str = plan.get_input_conversion_filter()
    assert "aresample=48000" in filter_str
    assert "aformat=" in filter_str

    desc = plan.get_detailed_description(language="pl")
    assert "Format docelowy: WAV" in desc
    assert "48000 Hz" in desc

    merge_cfg = MergeTaskConfig(
        input_paths=(f_wav, f_mp3),
        output_path=out_file,
        use_filter_complex=True,
        target_format="wav",
    )
    cmd = build_merge_command(merge_cfg, temp_dir=tmp_path)
    cmd_str = " ".join(cmd.args)
    assert "aresample=48000" in cmd_str
    assert "aformat=" in cmd_str


def test_recorder_dates_formatting_and_no_mtime_fallback(tmp_path: Path):
    """Verifies 14-digit YYYYMMDDHHMMSS recorder dates format as DD.MM.YYYY-DD.MM.YYYY,

    and files without recognized dates do NOT fall back to mtime.
    """
    f1 = Path("20261028104500.wav")
    f2 = Path("20261029113000.wav")

    d1 = parse_date_pattern_from_filename(f1)
    d2 = parse_date_pattern_from_filename(f2)
    assert d1 == datetime(2026, 10, 28, 10, 45, 0)
    assert d2 == datetime(2026, 10, 29, 11, 30, 0)

    # Date range formatting
    range_str = format_recorder_date_range(f1, f2, "wav")
    assert range_str == "28.10.2026-29.10.2026.wav"

    # Template rendering with {first_date_dmy}-{last_date_dmy}
    rendered = render_merge_filename_template(
        "{first_date_dmy}-{last_date_dmy}", [f1, f2], "wav"
    )
    assert rendered == "28.10.2026-29.10.2026.wav"

    # Files without recognized dates must NOT use mtime
    no_date1 = tmp_path / "voice_memo_01.wav"
    no_date2 = tmp_path / "voice_memo_02.wav"
    no_date1.touch()
    no_date2.touch()
    # Explicitly set mtime to a known date
    fake_time = datetime(2022, 1, 1, 12, 0, 0).timestamp()
    os.utime(no_date1, (fake_time, fake_time))
    os.utime(no_date2, (fake_time, fake_time))

    assert format_recorder_date_range(no_date1, no_date2) is None

    rendered_fallback = render_merge_filename_template(
        "{first_date_dmy}-{last_date_dmy}", [no_date1, no_date2], "wav"
    )
    # Must fallback to stem, NOT 01.01.2022-01.01.2022.wav
    assert "2022" not in rendered_fallback
    assert rendered_fallback == "voice_memo_01_merged.wav"


def test_merge_view_table_bit_depth_and_compatibility(qapp, tmp_path: Path):
    """Verifies that MergeView displays '—' for lossy files and rich compatibility info."""
    f_wav = tmp_path / "test_pcm.wav"
    f_mp3 = tmp_path / "test_lossy.mp3"
    _generate_sine_wav(f_wav, duration_sec=1.0, sample_rate=44100, channels=2)
    _convert_to_format(f_wav, f_mp3, codec="libmp3lame")

    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)
    mv.set_files([f_wav, f_mp3])
    wait_for_merge_files(mv)

    # Table bit depth check
    # Row 0 is WAV (16-bit)
    item_wav_bd = mv.table_files.item(0, 6)
    assert item_wav_bd is not None
    assert "16-bit" in item_wav_bd.text()

    # Row 1 is MP3 (lossy -> must be em-dash '—')
    item_mp3_bd = mv.table_files.item(1, 6)
    assert item_mp3_bd is not None
    assert item_mp3_bd.text() == "—"

    # Compatibility check
    compat_text = mv.lbl_compatibility.text()
    assert "⚠️" in compat_text
    assert any(k in compat_text for k in ("codec:", "kodek:", "Different stream parameters", "Różne parametry strumieni"))


def test_conversion_plan_dialog_and_queue_history(qapp, tmp_path: Path):
    """Verifies ConversionPlanDialog suppression rules and queue/history persistence."""
    f_wav = tmp_path / "d1.wav"
    f_mp3 = tmp_path / "d2.mp3"
    _generate_sine_wav(f_wav, duration_sec=1.0, sample_rate=48000, channels=2)
    _convert_to_format(f_wav, f_mp3, codec="libmp3lame")

    meta_wav = probe_media_file(f_wav)
    meta_mp3 = probe_media_file(f_mp3)

    # 1. Lossy plan (target MP3)
    lossy_plan = build_conversion_plan([meta_wav, meta_mp3], target_format="mp3")
    assert lossy_plan.has_lossy_operations is True
    dlg_lossy = ConversionPlanDialog(plan=lossy_plan)
    assert dlg_lossy.chk_do_not_show is None
    assert any(k in dlg_lossy.txt_plan.toPlainText() for k in ("WARNING", "UWAGA"))

    # 2. Lossless plan (target WAV)
    lossless_plan = build_conversion_plan([meta_wav], target_format="wav")
    assert lossless_plan.has_lossy_operations is False
    dlg_lossless = ConversionPlanDialog(plan=lossless_plan)
    assert dlg_lossless.chk_do_not_show is not None
    assert dlg_lossless.is_do_not_show_checked() is False
    dlg_lossless.chk_do_not_show.setChecked(True)
    assert dlg_lossless.is_do_not_show_checked() is True

    # Check lossy dialog is_do_not_show_checked returns False
    assert dlg_lossy.is_do_not_show_checked() is False

    # Check fallback when plan is None
    dlg_none = ConversionPlanDialog(plan=None)
    assert dlg_none.txt_plan.toPlainText() == ""
    assert dlg_none.chk_do_not_show is not None

    # Check language change retranslation
    from stitchcut.i18n.catalog import set_application_language, get_application_language
    orig_lang = get_application_language()
    set_application_language("pl")
    try:
        dlg_lossless.changeEvent(QEvent(QEvent.Type.LanguageChange))
        assert dlg_lossless.btn_cancel.text() == "Anuluj"
        assert dlg_lossless.btn_continue.text() == "Kontynuuj"
        assert dlg_lossless.chk_do_not_show.text() == "Nie pokazuj tego okna dla konwersji bezstratnych"
    finally:
        set_application_language(orig_lang)

    # Check button interactions
    dlg_lossless.btn_cancel.click()
    assert dlg_lossless.result() == 0  # Rejected
    dlg_lossy.btn_continue.click()
    assert dlg_lossy.result() == 1  # Accepted

    # 3. Queue & History persistence
    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)
    mv.set_files([f_wav, f_mp3])
    wait_for_merge_files(mv)

    task = mv._create_merge_task_item()
    assert task.conversion_plan_text is not None
    assert any(k in task.conversion_plan_text for k in ("Format docelowy:", "Target format:"))

    # Add to queue
    task_id = qm.add_task(task, run_now=False)
    queued_task = qm.get_task(task_id)
    assert queued_task is not None
    assert queued_task.conversion_plan_text is not None


def test_merge_view_production_path_calls_conversion_plan_dialog_exec(qapp, tmp_path: Path, monkeypatch):
    """The merge asks through the real ConversionPlanDialog: Continue goes on, Cancel stops."""
    from PySide6.QtWidgets import QDialog
    f_wav = tmp_path / "p1.wav"
    f_mp3 = tmp_path / "p2.mp3"
    _generate_sine_wav(f_wav, duration_sec=1.0, sample_rate=48000, channels=2)
    _convert_to_format(f_wav, f_mp3, codec="libmp3lame")

    meta_wav = probe_media_file(f_wav)
    meta_mp3 = probe_media_file(f_mp3)
    lossy_plan = build_conversion_plan([meta_wav, meta_mp3], target_format="mp3")

    qm = QueueManager(config_dir=tmp_path)

    # 1. The window is shown (its exec() runs) and Continue goes on
    mv_prod = MergeView(queue_manager=qm)
    exec_called = False

    def mock_exec(self):
        nonlocal exec_called
        exec_called = True
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ConversionPlanDialog, "exec", mock_exec)

    confirmed = mv_prod._confirm_conversion_plan(lossy_plan)
    assert confirmed is True
    assert exec_called is True, "In production path, ConversionPlanDialog.exec MUST be called!"

    # 2. Cancel in the window stops the merge
    monkeypatch.setattr(ConversionPlanDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    assert mv_prod._confirm_conversion_plan(lossy_plan) is False

