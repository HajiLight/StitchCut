"""Merge and Cut at the smallest allowed window: nothing overlaps and the table stays usable.

Most checks run with the fonts of the offscreen platform.  Those are about twice as wide as the
real ones, so whether a sideways scrollbar is needed is measured with real Windows fonts, by
windows_font_layout_check.py in a process of its own.  The window really has no FFmpeg in the
variants with the warning bar.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect
from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit, QWidget

from stitchcut.core.audio_metadata import clear_probe_cache, set_configured_ffprobe_path
from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files


@pytest.fixture(params=[False, True], ids=["with_ffmpeg", "no_ffmpeg"])
def no_ffmpeg(request, tmp_path, monkeypatch):
    if request.param:
        empty = tmp_path / "empty_path"
        empty.mkdir()
        monkeypatch.setenv("PATH", str(empty))
        set_configured_ffprobe_path(None)
        clear_probe_cache()
    yield request.param
    if request.param:
        clear_probe_cache()


def _window(tmp_path: Path, language: str, size: str) -> MainWindow:
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    window.show()
    window.resize(window.minimumSize() if size == "minimum" else window.size())
    return window


def _settle(window: MainWindow) -> None:
    for _ in range(4):
        QCoreApplication.processEvents()


def _controls(view: QWidget) -> list[QWidget]:
    found = view.findChildren(QAbstractButton) + view.findChildren(QComboBox) + view.findChildren(QLineEdit)
    # A combo box or a table has inner widgets of its own; only the visible controls of the view count.
    return [
        w for w in found
        if w.isVisibleTo(view) and w.objectName() != "qt_scrollarea_viewport"
        and not isinstance(w.parent(), QComboBox)
        and not type(w.parent()).__name__.startswith("QHeaderView")
        and "QTableCorner" not in type(w).__name__
        and type(w).__name__ != "QAbstractButton"
    ]


def _check_layout(view: QWidget, content: QWidget) -> None:
    """Every control whole, inside its area, and on no other control of that area.

    The controls of the bar under the scrolled area (Cut) are measured in that bar.
    """
    bar = getattr(view, "bottom_bar", None)
    rects: dict[str, tuple[QRect, QWidget]] = {}
    for control in _controls(view):
        area = bar if bar is not None and bar.isAncestorOf(control) else content
        rect = QRect(control.mapTo(area, QPoint(0, 0)), control.size())
        name = f"{type(control).__name__} '{control.text() if hasattr(control, 'text') else control.objectName()}'"
        if isinstance(control, QAbstractButton):
            assert control.width() >= control.sizeHint().width(), f"{name} is cut: {control.width()} < {control.sizeHint().width()}"
        assert area.rect().contains(rect), f"{name} sticks out: {rect} in {area.rect()}"
        rects[f"{name}#{len(rects)}"] = (rect, area)
    names = list(rects)
    for i, first in enumerate(names):
        for second in names[i + 1:]:
            (first_rect, first_area), (second_rect, second_area) = rects[first], rects[second]
            assert first_area is not second_area or not first_rect.intersects(second_rect), f"{first} on {second}"


def _check_bar_beside_scrolled_area(view: QWidget) -> None:
    """The bar under the scrolled area and the visible part of that area do not overlap."""
    viewport = view.scroll_area.viewport()
    seen = QRect(viewport.mapTo(view, QPoint(0, 0)), viewport.size())
    bar = QRect(view.bottom_bar.mapTo(view, QPoint(0, 0)), view.bottom_bar.size())
    assert view.bottom_bar.isVisibleTo(view) and not bar.isEmpty()
    assert not seen.intersects(bar), f"the bar {bar} lies on the scrolled area {seen}"


@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize("size", ["minimum", "default"])
def test_merge_view_fits(tmp_path, no_ffmpeg, language, size):
    window = _window(tmp_path, language, size)
    view = window.merge_view
    window.tabs.setCurrentWidget(view)
    view.add_files([write_wav(tmp_path / "a.wav"), write_wav(tmp_path / "b.wav")])
    wait_for_merge_files(view)
    view._show_merge_error("Jedno zdanie o bledzie.\nszczegoly", "log")
    _settle(window)

    assert window.banner_tools_missing.isVisible() is no_ffmpeg
    _check_layout(view, view.scroll_content)
    assert view.table_files.height() >= 120, "the table collapsed"
    assert view.lbl_compatibility.width() >= 200


@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize("size", ["minimum", "default"])
def test_cut_view_fits(tmp_path, no_ffmpeg, language, size):
    window = _window(tmp_path, language, size)
    view = window.cut_view
    window.tabs.setCurrentWidget(view)
    view.set_source(write_wav(tmp_path / "a_rather_long_name_of_a_source_file_with_many_words_in_it.wav", seconds=2.0))
    wait_for_cut_source(view)
    view.chk_fmt_mp3.setChecked(True)
    view.chk_fmt_m4a.setChecked(True)
    view.chk_fmt_opus.setChecked(True)
    _settle(window)

    _check_layout(view, view.scroll_content)
    _check_bar_beside_scrolled_area(view)


@pytest.mark.skipif(sys.platform != "win32", reason="measures Windows fonts")
def test_real_windows_fonts_fit_without_a_sideways_scrollbar():
    res = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("windows_font_layout_check.py"))],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
    )
    line = next((l for l in res.stdout.splitlines() if l.startswith("REPORT")), None)
    assert line, res.stdout[-1000:] + res.stderr[-1000:]
    report = json.loads(line[len("REPORT"):])
    assert len(report) == 8
    for name, measured in report.items():
        assert measured["problems"] == [], name
        assert measured["sideways"] == 0, name
        assert measured["table"] >= 120, name
        assert measured["banner"] is ("no tools" in name), name


def test_default_window_does_not_scroll_merge_with_an_error_shown(tmp_path):
    window = _window(tmp_path, "pl", "default")
    view = window.merge_view
    window.tabs.setCurrentWidget(view)
    view._show_merge_error("Jedno zdanie o bledzie.\nszczegoly", "log")
    _settle(window)
    assert view.table_files.height() >= 120


def test_big_table_grows_with_the_window(tmp_path):
    window = _window(tmp_path, "pl", "minimum")
    window.tabs.setCurrentWidget(window.merge_view)
    _settle(window)
    small = window.merge_view.table_files.height()
    window.resize(1400, 1000)
    _settle(window)
    assert window.merge_view.table_files.height() > small + 200


def test_settings_fit_with_the_warning_bar_that_leads_to_them(tmp_path, monkeypatch):
    empty = tmp_path / "empty_path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    window = _window(tmp_path, "pl", "minimum")
    window.btn_open_settings.click()
    _settle(window)
    _check_layout(window.settings_view, window.settings_view.scroll_content)


def test_queue_table_stays_usable_with_the_warning_bar(tmp_path, monkeypatch):
    empty = tmp_path / "empty_path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    window = _window(tmp_path, "pl", "minimum")
    window.tabs.setCurrentWidget(window.queue_view)
    _settle(window)
    assert window.banner_tools_missing.isVisible()
    assert window.queue_view.table_queue.height() >= 120
