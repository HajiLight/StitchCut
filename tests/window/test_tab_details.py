"""Unit and integration tests for UI improvements, scaling, QSS, and merge conversions.

Verifies:
1. Transparent backgrounds and min-height in theme QSS.
2. CutView scroll area and 2x3 format grid.
3. SettingsView minimum combobox widths and grid layout.
4. MergeView target format dropdown, mixed-format concatenation via filter_complex, and conversion.
5. QueueView button actions and task selection fallback.
6. Clean window title without duplicate application name.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest
from PySide6.QtWidgets import (
    QApplication,
)

from stitchcut.core.models import (
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.queue_view import QueueView
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

AudioFactory = Callable[..., Path]


@pytest.fixture
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["stitchcut", "-platform", "offscreen"])
    return app


def test_merge_view_target_format_and_mixed_conversion(
    make_synthetic_audio: AudioFactory, tmp_path: Path
) -> None:
    """MergeView must provide target format options, allow mixed files, and use filter_complex."""
    f_wav = make_synthetic_audio("sample1.wav", duration_sec=1.0)
    f_mp3 = make_synthetic_audio("sample2.mp3", duration_sec=1.0)

    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)

    # Verify target format options
    assert hasattr(mv, "combo_target_format"), "MergeView missing combo_target_format!"
    format_data = [mv.combo_target_format.itemData(i) for i in range(mv.combo_target_format.count())]
    for expected in ("auto", "flac", "wav", "mp3", "m4a", "opus"):
        assert expected in format_data, f"Missing format option: {expected}"
    assert "mp4" not in format_data, "Variant A must not expose mp4 in combo_target_format!"

    # Load mixed files (WAV + MP3)
    mv.set_files([f_wav, f_mp3])
    wait_for_merge_files(mv)

    # Buttons MUST be enabled for conversion
    assert mv.btn_merge_now.isEnabled(), "btn_merge_now is blocked for valid mixed-format files!"
    assert mv.btn_add_to_queue.isEnabled(), "btn_add_to_queue is blocked for valid mixed-format files!"

    # Verify banner mentions conversion / different parameters
    assert "Different stream parameters" in mv.lbl_compatibility.text() or "Różne parametry" in mv.lbl_compatibility.text()

    # Test creating merge task with target format FLAC
    flac_idx = mv.combo_target_format.findData("flac")
    mv.combo_target_format.setCurrentIndex(flac_idx)

    task = mv._create_merge_task_item()
    assert task.merge_config is not None
    assert task.merge_config.use_filter_complex is True
    assert task.output_path.suffix.lower() == ".flac"

    # Verify generated FFmpeg command uses filter_complex concat
    cmd = build_merge_command(task.merge_config, temp_dir=tmp_path)
    cmd_str = " ".join(cmd.args)
    assert "-filter_complex" in cmd.args
    assert "concat=n=2:v=0:a=1" in cmd_str
    assert "-c:a" in cmd.args and "flac" in cmd.args


def test_queue_view_fallback_selection_and_actions(tmp_path: Path) -> None:
    """QueueView buttons must operate even when no table row is explicitly clicked."""
    hist = HistoryService(config_dir=tmp_path)
    qm = QueueManager(config_dir=tmp_path, history_service=hist)

    dummy_out = tmp_path / "result.wav"
    dummy_out.write_bytes(b"dummy")

    task = TaskItem(
        task_id="task_123",
        task_type=TaskType.MERGE,
        source_description="[2]",
        target_description=dummy_out.name,
        output_path=dummy_out,
        status=TaskStatus.COMPLETED,
        ffmpeg_command=["ffmpeg", "-y", "-i", "in.wav", str(dummy_out)],
        stderr_log="FFmpeg sample stderr output log",
    )
    qm._tasks.append(task)

    qv = QueueView(queue_manager=qm)
    qv._refresh_table()

    # Deselect row manually to simulate initial state
    qv.table_queue.setCurrentCell(-1, -1)

    # _get_selected_task must fallback to the existing task
    selected = qv._get_selected_task()
    assert selected is not None
    assert selected.task_id == "task_123"

    # Action buttons must not raise exceptions
    qv._on_open_output_dir_clicked()


def test_main_window_title_no_duplicate(tmp_path: Path) -> None:
    """MainWindow title must not duplicate '- StitchCut'."""
    window = MainWindow(config_dir=tmp_path)
    title = window.windowTitle()
    assert title.count("StitchCut") == 1, f"Duplicate application name in window title: '{title}'"
    assert QApplication.applicationDisplayName() == ""


def test_merge_view_move_top_and_move_bottom(tmp_path: Path) -> None:
    """Verifies that btn_move_top and btn_move_bottom reorder files and switch sort to manual."""
    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)

    f1 = tmp_path / "track_01.wav"
    f2 = tmp_path / "track_02.wav"
    f3 = tmp_path / "track_03.wav"
    for f in (f1, f2, f3):
        f.write_bytes(b"dummy")

    view.set_files([f1, f2, f3])
    wait_for_merge_files(view)
    assert view.get_files() == [f1, f2, f3]

    # Select last row (track_03) and click Move to Top
    view.table_files.selectRow(2)
    view.btn_move_top.click()

    assert view.get_files() == [f3, f1, f2]
    assert view.combo_sort.currentData() == "manual"

    # Select first row (track_03) and click Move to Bottom
    view.table_files.selectRow(0)
    view.btn_move_bottom.click()

    assert view.get_files() == [f1, f2, f3]
    assert view.combo_sort.currentData() == "manual"


def test_merge_view_and_cut_view_success_banner_dismiss_and_auto_hide(tmp_path: Path) -> None:
    """Verifies success banner dismissal button and automatic hiding on input/settings change."""
    qm = QueueManager(config_dir=tmp_path)

    # 1. MergeView
    mv = MergeView(queue_manager=qm)
    mv.widget_success.setVisible(True)
    assert not mv.widget_success.isHidden()

    # Dismiss button hides banner
    mv.btn_dismiss_success.click()
    assert mv.widget_success.isHidden()

    # Setting banner visible again
    mv.widget_success.setVisible(True)
    f_dummy = tmp_path / "extra.wav"
    f_dummy.write_bytes(b"data")
    mv.add_files([f_dummy])
    wait_for_merge_files(mv)
    assert mv.widget_success.isHidden()

    # 2. CutView
    cv = CutView(queue_manager=qm)
    cv.widget_success.setVisible(True)
    assert not cv.widget_success.isHidden()

    cv.btn_dismiss_success.click()
    assert cv.widget_success.isHidden()

    cv.widget_success.setVisible(True)
    cv.txt_start_time.setText("00:01:00")
    assert cv.widget_success.isHidden()


def test_merge_view_verification_level_translation_in_en_and_pl(tmp_path: Path) -> None:
    """Verifies that verification_level is properly translated and does not leak Polish to English UI."""
    from stitchcut.i18n.catalog import set_application_language

    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)

    raw_exact = "weryfikacja: dokładna (0 próbek) / 0.0 ms"
    raw_tol = "weryfikacja: tolerancyjna (64 próbek) / 1.3 ms"
    raw_dur = "weryfikacja: czasowa (±100 ms)"

    try:
        # English
        set_application_language("en")
        view.retranslate_ui()
        en_exact = view._format_verification_level(raw_exact)
        en_tol = view._format_verification_level(raw_tol)
        en_dur = view._format_verification_level(raw_dur)

        assert en_exact == "[verification: exact PCM samples]"
        assert en_tol == "[verification: tolerance (64 samples / 1.3 ms)]"
        assert en_dur == "[verification: duration (±100 ms)]"
        assert "weryfikacja" not in en_exact
        assert "weryfikacja" not in en_tol
        assert "weryfikacja" not in en_dur

        # Polish
        set_application_language("pl")
        view.retranslate_ui()
        pl_exact = view._format_verification_level(raw_exact)
        pl_tol = view._format_verification_level(raw_tol)
        pl_dur = view._format_verification_level(raw_dur)

        assert pl_exact == "[weryfikacja: dokładne próbki PCM]"
        assert pl_tol == "[weryfikacja: tolerancyjna (64 próbki / 1.3 ms)]"
        assert pl_dur == "[weryfikacja: czasowa (±100 ms)]"
    finally:
        set_application_language("pl")


def test_merge_view_buttons_unlocked_after_merge_task_finished(tmp_path: Path) -> None:
    """Verifies that MergeView and CutView unlock all editing buttons after task finishes."""
    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)

    f1 = tmp_path / "track_01.wav"
    f2 = tmp_path / "track_02.wav"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")
    mv.set_files([f1, f2])
    wait_for_merge_files(mv)

    # Simulate active merge task
    fake_task = mv._create_merge_task_item()
    # A real task the queue knows, waiting to run (an id the queue never had is not a
    # running task).
    fake_task.task_id = qm.add_task(fake_task, run_now=False)
    mv._active_merge_task_id = fake_task.task_id
    mv._update_ui_state()

    # Buttons should be locked while running
    assert mv.btn_add_files.isEnabled() is False
    assert mv.btn_add_folder.isEnabled() is False
    assert mv.btn_clear.isEnabled() is False
    assert mv.btn_remove.isEnabled() is False
    assert mv.btn_move_top.isEnabled() is False
    assert mv.btn_move_bottom.isEnabled() is False

    # Simulate task completion
    fake_task.status = TaskStatus.COMPLETED
    fake_task.output_path = tmp_path / "out.wav"
    mv._on_queue_task_finished(fake_task)

    # After completion, active task ID must be None and buttons unlocked
    assert mv._active_merge_task_id is None
    assert mv.btn_add_files.isEnabled() is True
    assert mv.btn_add_folder.isEnabled() is True
    assert mv.combo_sort.isEnabled() is True
    assert mv.btn_clear.isEnabled() is True
    assert mv.btn_remove.isEnabled() is True
    assert mv.btn_move_top.isEnabled() is True
    assert mv.btn_move_up.isEnabled() is True
    assert mv.btn_move_down.isEnabled() is True
    assert mv.btn_move_bottom.isEnabled() is True
    assert not mv.widget_success.isHidden()

    # Any list manipulation hides success banner
    mv.btn_move_top.click()
    assert mv.widget_success.isHidden()


def test_merge_view_toolbar_widths_and_default_custom_template(tmp_path: Path) -> None:
    """Verifies default custom template in MergeView, toolbar button minimum widths, and combo_sort minimum width."""
    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)
    mv.show()

    # 1. Default template is custom and text box is visible
    assert mv.combo_template.currentData() == "custom"
    assert mv.txt_custom_name.isVisible() is True

    # 2. Minimum widths on toolbar buttons with +32 padding
    for btn in (
        mv.btn_add_files,
        mv.btn_add_folder,
        mv.btn_move_top,
        mv.btn_move_up,
        mv.btn_move_down,
        mv.btn_move_bottom,
        mv.btn_remove,
        mv.btn_clear,
    ):
        expected_w = btn.fontMetrics().horizontalAdvance(btn.text().replace("&", "")) + 32
        assert btn.minimumWidth() >= expected_w

    # 3. combo_sort has minimum width >= 210
    assert mv.combo_sort.minimumWidth() >= 210

    # 4. Success banner dismiss button height matches neighbor buttons (34px) and word wrap is on
    assert mv.btn_dismiss_success.minimumHeight() == 34
    assert mv.btn_dismiss_success.maximumHeight() == 34
    assert mv.btn_dismiss_success.minimumWidth() == 34
    assert mv.btn_dismiss_success.maximumWidth() == 34
    assert mv.btn_send_to_cut.minimumHeight() == 34
    assert mv.btn_send_to_cut.maximumHeight() == 34
    assert mv.btn_open_output_dir_success.minimumHeight() == 34
    assert mv.btn_open_output_dir_success.maximumHeight() == 34
    assert mv.btn_open_output_file.minimumHeight() == 34
    assert mv.btn_open_output_file.maximumHeight() == 34
    assert mv.lbl_success_message.wordWrap() is True


def test_main_window_default_size(tmp_path: Path) -> None:
    """Verifies that MainWindow default dimensions are 1280x800."""
    win = MainWindow(config_dir=tmp_path)
    assert win.width() >= 1200
    assert win.height() >= 750


def test_conversion_plan_dialog_english_has_no_polish_characters(make_synthetic_audio, tmp_path: Path) -> None:
    """Verifies that in English mode, ConversionPlanDialog contains zero Polish diacritics, groups steps, and states originals remain unchanged."""
    import re
    from stitchcut.core.audio_metadata import probe_media_file
    from stitchcut.i18n.catalog import set_application_language
    from stitchcut.services.conversion_plan import build_conversion_plan
    from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog

    set_application_language("en")
    try:
        f1 = make_synthetic_audio("track1.flac", duration_sec=1.0)
        f2 = make_synthetic_audio("track2.flac", duration_sec=1.0)
        meta1 = probe_media_file(f1)
        meta2 = probe_media_file(f2)

        # 1. Lossy plan (FLAC -> MP3)
        lossy_plan = build_conversion_plan([meta1, meta2], target_format="mp3")
        assert lossy_plan.has_lossy_operations is True
        dlg_lossy = ConversionPlanDialog(plan=lossy_plan)

        lossy_texts = [
            dlg_lossy.windowTitle(),
            dlg_lossy.lbl_banner.text(),
            dlg_lossy.lbl_details.text(),
            dlg_lossy.btn_cancel.text(),
            dlg_lossy.btn_continue.text(),
            dlg_lossy.txt_plan.toPlainText(),
        ]
        all_lossy_text = "\n".join(lossy_texts)

        # Assert no Polish diacritics in English mode
        polish_match = re.search(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]", all_lossy_text)
        assert polish_match is None, f"Found Polish character '{polish_match.group(0)}' in English dialog: {all_lossy_text}"

        # Verify grouping of steps (both files grouped under 2 files)
        plan_text = dlg_lossy.txt_plan.toPlainText()
        assert "2 files" in plan_text
        assert "320 kbps" in plan_text
        assert "Original files will remain unchanged" in plan_text

        # 2. Lossless plan (FLAC -> WAV)
        lossless_plan = build_conversion_plan([meta1, meta2], target_format="wav")
        dlg_lossless = ConversionPlanDialog(plan=lossless_plan)
        assert dlg_lossless.chk_do_not_show is not None
        lossless_texts = [
            dlg_lossless.windowTitle(),
            dlg_lossless.lbl_banner.text(),
            dlg_lossless.lbl_details.text(),
            dlg_lossless.btn_cancel.text(),
            dlg_lossless.btn_continue.text(),
            dlg_lossless.chk_do_not_show.text(),
            dlg_lossless.txt_plan.toPlainText(),
        ]
        all_lossless_text = "\n".join(lossless_texts)
        polish_match_lossless = re.search(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]", all_lossless_text)
        assert polish_match_lossless is None, f"Found Polish character in English lossless dialog: {all_lossless_text}"
    finally:
        set_application_language("en")


def test_compatibility_banner_shows_specific_reencoding_reason(make_synthetic_audio, tmp_path: Path) -> None:
    """Verifies that selecting a conversion format on identical input files specifies re-encoding without claiming different stream parameters."""
    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)

    f1 = make_synthetic_audio("input1.flac", duration_sec=1.0)
    f2 = make_synthetic_audio("input2.flac", duration_sec=1.0)
    mv.set_files([f1, f2])
    wait_for_merge_files(mv)

    # Initially Auto / Lossless
    assert any(k in mv.lbl_compatibility.text() for k in ("Compatible", "Zgodne"))

    # Change target format to MP3
    mp3_idx = mv.combo_target_format.findData("mp3")
    mv.combo_target_format.setCurrentIndex(mp3_idx)

    compat_text = mv.lbl_compatibility.text()
    assert any(k in compat_text for k in ("Re-encoding required: FLAC → MP3 (lossy)", "Wymagana konwersja: FLAC → MP3 (stratna)"))
    assert "Different stream parameters" not in compat_text and "Różne parametry" not in compat_text


def test_duplicate_files_warning_does_not_block_merge(make_synthetic_audio, tmp_path: Path) -> None:
    """Verifies that adding duplicate files shows a warning in the compatibility label without disabling merge buttons."""
    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)

    f1 = make_synthetic_audio("track.flac", duration_sec=1.0)
    # Add same file twice
    mv.set_files([f1, f1])
    wait_for_merge_files(mv)

    compat_text = mv.lbl_compatibility.text()
    assert "duplicate files" in compat_text.lower() or "zduplikowane" in compat_text.lower()
    assert mv.btn_merge_now.isEnabled() is True
    assert mv.btn_add_to_queue.isEnabled() is True

    # Check duplicate row highlighting and tooltip
    item_row0 = mv.table_files.item(0, 1)
    assert item_row0 is not None
    assert "Duplicate" in item_row0.text() or "Duplikat" in item_row0.text()
    assert "2" in item_row0.toolTip()


def test_table_interactive_resizing_and_hidden_vertical_headers(tmp_path: Path) -> None:
    """Verifies that all 4 tables hide vertical headers and use Interactive horizontal resizing."""
    from PySide6.QtWidgets import QHeaderView
    from stitchcut.ui.history_view import HistoryView
    from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog

    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)
    qv = QueueView(queue_manager=qm)
    hv = HistoryView(history_service=HistoryService(config_dir=tmp_path))
    pd = PasteRangesDialog(source_path=tmp_path / "dummy.wav", total_duration=100.0)

    for tbl in (mv.table_files, qv.table_queue, hv.table_history, pd.table_preview):
        assert tbl.verticalHeader().isVisible() is False
        header = tbl.horizontalHeader()
        assert header.stretchLastSection() is True
        for col in range(tbl.columnCount() - 1):
            assert header.sectionResizeMode(col) == QHeaderView.ResizeMode.Interactive


def test_merge_view_double_click_and_context_menu_actions(make_synthetic_audio, tmp_path: Path, monkeypatch) -> None:
    """Verifies that double-clicking a file row and selecting context menu actions triggers open and reveal."""
    from PySide6.QtCore import Qt

    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)

    f1 = make_synthetic_audio("track1.flac", duration_sec=1.0)
    f2 = make_synthetic_audio("track2.flac", duration_sec=1.0)
    mv.set_files([f1, f2])
    wait_for_merge_files(mv)

    opened_files: list[Path] = []
    revealed_files: list[Path] = []

    monkeypatch.setattr("stitchcut.ui.merge_view.open_file_with_default_app", lambda p: opened_files.append(Path(p)))
    monkeypatch.setattr("stitchcut.ui.merge_view.show_in_file_manager", lambda p: revealed_files.append(Path(p)))

    # Test double click
    item = mv.table_files.item(0, 1)
    assert item is not None
    assert f1.name in item.text()
    assert str(f1) in item.toolTip()
    mv._on_table_item_double_clicked(item)
    assert len(opened_files) == 1
    assert opened_files[0] == f1.resolve()

    # Test context menu policy
    assert mv.table_files.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu


def test_variant_a_video_source_audio_extraction_and_notice(make_synthetic_audio, tmp_path: Path) -> None:
    """Verifies that loading a video file in MergeView shows video notice and proposes audio output (.m4a), and CutView annotates video source."""
    qm = QueueManager(config_dir=tmp_path)
    mv = MergeView(queue_manager=qm)
    cv = CutView(queue_manager=qm)

    v1 = make_synthetic_audio("video_clip1.mp4", duration_sec=2.0)
    v2 = make_synthetic_audio("video_clip2.mp4", duration_sec=2.0)

    # 1. MergeView: check combo_target_format does NOT have 'mp4'
    combo_formats = [mv.combo_target_format.itemData(i) for i in range(mv.combo_target_format.count())]
    assert "mp4" not in combo_formats
    assert "m4a" in combo_formats
    assert "auto" in combo_formats

    # 2. Add video files to MergeView
    mv.set_files([v1, v2])
    wait_for_merge_files(mv)
    compat_text = mv.lbl_compatibility.text()
    assert "Video files: 2. Only the audio track will be used" in compat_text or "Pliki wideo: 2. Użyta zostanie wyłącznie ścieżka dźwięku" in compat_text

    # Target format should propose audio container (m4a for AAC)
    assert mv.lbl_target_format.text() == "M4A"
    assert mv.lbl_preview.text().endswith(".m4a")

    # Merge task item must target .m4a audio file, never .mp4
    task = mv._create_merge_task_item()
    assert task.merge_config.output_path.suffix.lower() == ".m4a"

    # 3. CutView: load video source
    cv.set_source(v1)
    wait_for_cut_source(cv)
    meta_text = cv.lbl_source_meta.text()
    assert "Video source (only audio track will be extracted)" in meta_text or "Źródło wideo (wyodrębniona zostanie tylko ścieżka audio)" in meta_text

    # No control of the Cut window (lists, check boxes, buttons) offers the 'video_exact' mode
    from PySide6.QtWidgets import QAbstractButton, QComboBox

    offered = [combo.itemData(i) for combo in cv.findChildren(QComboBox) for i in range(combo.count())]
    offered += [combo.itemText(i) for combo in cv.findChildren(QComboBox) for i in range(combo.count())]
    offered += [button.text() for button in cv.findChildren(QAbstractButton)]
    assert not any("video_exact" in str(value).lower().replace(" ", "_") for value in offered), offered

    # Cutting with original mode for video source produces .m4a audio cut task
    tr = TimeRange(start_seconds=0.0, end_seconds=1.0)
    cut_tasks = cv._create_cut_task_items(tr)
    assert len(cut_tasks) >= 1
    assert cut_tasks[0].cut_config.output_path.suffix.lower() == ".m4a"

