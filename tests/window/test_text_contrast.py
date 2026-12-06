"""Coloured texts meet WCAG AA (4.5:1) in the dark and the light theme, measured on painted pixels.

Before, in the light theme "Completed" was lime on white (1.37:1) and "Interrupted" yellow (1.07:1),
and the messages of the tabs kept the colours made for the dark theme.  Each case paints the
real widget and compares its text colour with the background right behind it.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from stitchcut.core.models import CutTaskConfig, TaskItem, TaskStatus, TaskType, TimeRange
from stitchcut.services.history_service import HistoryEntry
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")

AA_TEXT = 4.5


def _luminance(rgb: tuple[int, int, int]) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def painted_contrast(image: QImage, rect: QRect | None = None) -> float:
    """Background: the most common colour; text: the pixel that differs from it most."""
    rect = rect or image.rect()
    counts: dict[tuple[int, int, int], int] = {}
    for y in range(rect.top(), rect.bottom() + 1):
        for x in range(rect.left(), rect.right() + 1):
            c = image.pixelColor(x, y)
            key = (c.red(), c.green(), c.blue())
            counts[key] = counts.get(key, 0) + 1
    background = max(counts, key=counts.get)
    return max(contrast(background, colour) for colour in counts)


def widget_contrast(widget: QWidget) -> float:
    """Measured on the whole window, so the background behind the widget is the real one."""
    QCoreApplication.processEvents()
    top = widget.window()
    image = top.grab().toImage()
    ratio = image.devicePixelRatio()
    origin = widget.mapTo(top, QPoint(0, 0))
    rect = QRect(round(origin.x() * ratio), round(origin.y() * ratio), round(widget.width() * ratio), round(widget.height() * ratio))
    return painted_contrast(image, rect.intersected(image.rect()))


@pytest.fixture(params=["dark", "light"])
def window(request, tmp_path):
    win = MainWindow(config_dir=tmp_path / "cfg")
    win._on_theme_changed(request.param)
    win.resize(1280, 800)
    win.show()
    QCoreApplication.processEvents()
    yield win
    win.close()


def _two_files(tmp_path: Path, same: bool) -> list[Path]:
    return [
        write_wav(tmp_path / "a.wav", seconds=0.5, rate=8000, channels=1),
        write_wav(tmp_path / "b.wav", seconds=0.5, rate=8000 if same else 16000, channels=1),
    ]


@pytest.mark.parametrize("case", ["compatible", "different", "unreadable"])
def test_the_merge_message_is_readable(window, tmp_path, case):
    view = window.merge_view
    files = _two_files(tmp_path, same=case == "compatible")
    if case == "unreadable":
        bad = tmp_path / "bad.wav"
        bad.write_bytes(b"RIFF....WAVEjunk")
        files = [files[0], bad]
    view.set_files(files)
    wait_for_merge_files(view)
    window.tabs.setCurrentWidget(view)
    assert widget_contrast(view.lbl_compatibility) >= AA_TEXT, view.lbl_compatibility.text()


@pytest.mark.parametrize("valid", [True, False])
def test_the_cut_range_message_and_the_file_details_are_readable(window, tmp_path, valid):
    view = window.cut_view
    view.set_source(write_wav(tmp_path / "a.wav", seconds=2.0, rate=8000))
    wait_for_cut_source(view)
    window.tabs.setCurrentWidget(view)
    view.txt_start_time.setText("00:00:00" if valid else "00:00:05")
    view.txt_end_time.setText("00:00:01" if valid else "00:00:06")
    QCoreApplication.processEvents()
    assert widget_contrast(view.lbl_range_validation) >= AA_TEXT, view.lbl_range_validation.text()
    assert widget_contrast(view.lbl_source_meta) >= AA_TEXT
    assert widget_contrast(view.lbl_source_name) >= AA_TEXT


@pytest.mark.parametrize(
    "status", [TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.INTERRUPTED, TaskStatus.RUNNING],
)
def test_the_queue_status_is_readable(window, tmp_path, status):
    source = write_wav(tmp_path / "a.wav", seconds=0.5)
    task_id = window.queue_manager.add_task(TaskItem(
        task_id="", task_type=TaskType.CUT, source_description="a.wav", target_description="a_cut.wav",
        output_path=tmp_path / "a_cut.wav",
        cut_config=CutTaskConfig(source_path=source, time_range=TimeRange(0.0, 0.2), output_path=tmp_path / "a_cut.wav"),
    ))
    window.queue_manager.get_task(task_id).status = status
    view = window.queue_view
    view._refresh_table()
    view.table_queue.clearSelection()
    view.table_queue.setCurrentCell(-1, -1)
    window.tabs.setCurrentWidget(view)
    QCoreApplication.processEvents()
    table = view.table_queue
    rect = table.visualItemRect(table.item(0, 5))
    image = table.viewport().grab().toImage()
    assert painted_contrast(image, rect.adjusted(2, 2, -2, -2)) >= AA_TEXT, table.item(0, 5).text()


@pytest.mark.parametrize("status", [TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.INTERRUPTED])
def test_the_history_status_is_readable(window, tmp_path, status):
    window.history_service.add_entry(HistoryEntry(
        id="h1", timestamp="2026-11-07T12:00:00", task_type=TaskType.CUT, input_paths=[tmp_path / "a.wav"],
        output_path=tmp_path / "w.wav", output_format="wav", status=status, execution_time_sec=1.0, command=["ffmpeg"],
        time_range=TimeRange(0.0, 1.0),
    ))
    view = window.history_view
    view.refresh_history()
    view.table_history.clearSelection()
    view.table_history.setCurrentCell(-1, -1)
    window.tabs.setCurrentWidget(view)
    QCoreApplication.processEvents()
    table = view.table_history
    rect = table.visualItemRect(table.item(0, 6))
    image = table.viewport().grab().toImage()
    assert painted_contrast(image, rect.adjusted(2, 2, -2, -2)) >= AA_TEXT, table.item(0, 6).text()


def test_switching_the_theme_recolours_what_is_already_shown(tmp_path):
    win = MainWindow(config_dir=tmp_path / "cfg")
    win._on_theme_changed("dark")
    win.resize(1280, 800)
    win.show()
    view = win.merge_view
    view.set_files(_two_files(tmp_path, same=False))
    wait_for_merge_files(view)
    win._on_theme_changed("light")
    QCoreApplication.processEvents()
    assert widget_contrast(view.lbl_compatibility) >= AA_TEXT
    win.close()


def test_the_main_buttons_are_readable(window, tmp_path):
    view = window.merge_view
    view.set_files(_two_files(tmp_path, same=True))
    wait_for_merge_files(view)
    window.tabs.setCurrentWidget(view)
    assert view.btn_merge_now.isEnabled()
    assert widget_contrast(view.btn_merge_now) >= AA_TEXT
    assert widget_contrast(view.btn_add_to_queue) >= AA_TEXT


def test_a_selected_row_is_readable(window, tmp_path):
    view = window.merge_view
    view.set_files(_two_files(tmp_path, same=True))
    wait_for_merge_files(view)
    window.tabs.setCurrentWidget(view)
    table = view.table_files
    table.selectRow(0)
    QCoreApplication.processEvents()
    rect = table.visualItemRect(table.item(0, 1))
    image = table.viewport().grab().toImage()
    ratio = image.devicePixelRatio()
    scaled = QRect(round(rect.x() * ratio), round(rect.y() * ratio), round(rect.width() * ratio), round(rect.height() * ratio))
    assert painted_contrast(image, scaled.adjusted(2, 2, -2, -2)) >= AA_TEXT
