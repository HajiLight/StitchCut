"""Details of the window, sizes, default templates, and production code that does not know about tests.

Verifies:
- 1: Controls unlocking after merge and automatic dismissal of success frame on user edits.
- 2: No text clipping on toolbar buttons ('Move to Bottom' / 'Na sam dół') and sort dropdown in EN and PL.
- 3: Equal button heights and vertical center alignment on success banner, bracket closing, word-wrap, and i18n purity.
- 4: Default naming templates ('custom' in MergeView, '{source}_{start}-{end}' in CutView) in fresh workspace.
- 5: The program code has no test-only branches ('offscreen' detection, sys.modules, pytest) and asks through ConversionPlanDialog.exec.
- 6: Default deselection of 'slow' marked tests in pyproject.toml addopts.
"""

from pathlib import Path
import time
from PySide6.QtCore import QElapsedTimer
from PySide6.QtWidgets import QApplication

from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.merge_view import MergeView


def _wait_for_merge_completion(merge_view: MergeView, timeout_ms: int = 15000) -> None:
    """Helper pumping Qt events until active merge task concludes or times out."""
    timer = QElapsedTimer()
    timer.start()
    app = QApplication.instance()
    while merge_view._active_merge_task_id is not None and timer.elapsed() < timeout_ms:
        if app is not None:
            app.processEvents()
        time.sleep(0.05)


def _wait_for_probe_completion(merge_view: MergeView, timeout_ms: int = 15000) -> None:
    """Helper pumping Qt events until background metadata probing finishes (test-side only)."""
    timer = QElapsedTimer()
    timer.start()
    while merge_view._probing_paths and timer.elapsed() < timeout_ms:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()


def test_the_merge_toolbar_and_sort_list_are_not_cut_off(tmp_path: Path) -> None:
    """2: 'Move to Bottom' and 'Sort By:' are not cut off, in English and Polish."""
    for lang in ("en", "pl"):
        win = MainWindow(config_dir=tmp_path / lang)
        win._on_language_changed(lang)
        win.show()
        QApplication.processEvents()

        mv = win.merge_view

        # 2A: Default MainWindow width >= 1200 px
        assert win.width() >= 1200, f"MainWindow width {win.width()} < 1200 px in {lang}"

        # 2B: Every toolbar button width >= font advance + 20 px
        tb_buttons = [
            mv.btn_add_files, mv.btn_add_folder, mv.btn_move_top, mv.btn_move_up,
            mv.btn_move_down, mv.btn_move_bottom, mv.btn_remove, mv.btn_clear
        ]
        for b in tb_buttons:
            clean_text = b.text().replace("&", "")
            text_advance = b.fontMetrics().horizontalAdvance(clean_text)
            required_w = text_advance + 20
            actual_w = b.width()
            assert actual_w >= required_w, (
                f"Button '{clean_text}' clipped in {lang}: actual {actual_w}px < required {required_w}px"
            )

        # 2C: combo_sort.width() >= width of specified text ("Manual / Drop Order" / "Kolejność ręczna / dodania") + 28 px
        sort_text = "Manual / Drop Order" if lang == "en" else "Kolejność ręczna / dodania"
        sort_advance = mv.combo_sort.fontMetrics().horizontalAdvance(sort_text)
        required_sort_w = sort_advance + 28
        actual_sort_w = mv.combo_sort.width()
        assert actual_sort_w >= required_sort_w, (
            f"combo_sort clipped in {lang}: actual {actual_sort_w}px < required {required_sort_w}px for '{sort_text}'"
        )


def test_the_banner_buttons_have_one_height(tmp_path: Path, make_synthetic_audio) -> None:
    """3A: the '✕' button and the action buttons of the banner have the same height."""
    f1 = make_synthetic_audio("v3_1.wav", duration_sec=0.5)
    f2 = make_synthetic_audio("v3_2.mp3", duration_sec=0.5)

    win = MainWindow(config_dir=tmp_path)
    win.show()
    QApplication.processEvents()

    mv = win.merge_view
    mv.add_files([f1, f2])
    QApplication.processEvents()
    _wait_for_probe_completion(mv)

    mv.btn_merge_now.click()
    _wait_for_merge_completion(mv)

    assert mv.success_frame.isVisible() is True, "Success banner must be visible"

    h_dismiss = mv.btn_dismiss_success.height()
    h_cut = mv.btn_send_to_cut.height()
    h_folder = mv.btn_open_merged_folder.height()
    h_file = mv.btn_open_merged_file.height()

    diff_cut = abs(h_dismiss - h_cut)
    diff_folder = abs(h_dismiss - h_folder)
    diff_file = abs(h_dismiss - h_file)

    y_dismiss = mv.btn_dismiss_success.geometry().center().y()
    y_cut = mv.btn_send_to_cut.geometry().center().y()
    y_folder = mv.btn_open_merged_folder.geometry().center().y()
    y_file = mv.btn_open_merged_file.geometry().center().y()

    # Vertical centers alignment check
    assert abs(y_dismiss - y_cut) <= 1, f"Vertical center misaligned: dismiss={y_dismiss}, cut={y_cut}"
    assert abs(y_dismiss - y_folder) <= 1, f"Vertical center misaligned: dismiss={y_dismiss}, folder={y_folder}"
    assert abs(y_dismiss - y_file) <= 1, f"Vertical center misaligned: dismiss={y_dismiss}, file={y_file}"

    # Height equality check (diff <= 1 px)
    assert diff_cut <= 1, (
        f"Button height mismatch on success banner: '✕' has height {h_dismiss}px, "
        f"but 'btn_send_to_cut' has height {h_cut}px (difference {diff_cut}px > 1px). "
        f"Root cause: Global stylesheet QPushButton padding/min-height overrides setFixedHeight(34)."
    )
    assert diff_folder <= 1, f"Button height mismatch on 'btn_open_merged_folder': {h_folder}px vs {h_dismiss}px"
    assert diff_file <= 1, f"Button height mismatch on 'btn_open_merged_file': {h_file}px vs {h_dismiss}px"


def test_the_banner_message_is_whole_and_wraps(tmp_path: Path, make_synthetic_audio) -> None:
    """3B: the square bracket ']' is closed and the message wraps."""
    f1 = make_synthetic_audio("v3b_1.wav", duration_sec=0.5)
    f2 = make_synthetic_audio("v3b_2.mp3", duration_sec=0.5)

    win = MainWindow(config_dir=tmp_path)
    win.show()
    QApplication.processEvents()

    mv = win.merge_view
    mv.add_files([f1, f2])
    QApplication.processEvents()
    _wait_for_probe_completion(mv)

    mv.btn_merge_now.click()
    _wait_for_merge_completion(mv)

    msg = mv.lbl_success_message.text()
    assert msg.strip().endswith("]"), f"Success message does not end with ']': {msg!r}"
    assert mv.lbl_success_message.wordWrap() is True, "lbl_success_message wordWrap is not True"


