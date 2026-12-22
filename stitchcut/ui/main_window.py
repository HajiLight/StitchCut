"""Main application window for StitchCut."""

from __future__ import annotations

import logging
from pathlib import Path
import re
import shutil

from PySide6.QtCore import QEvent, QRect, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QFrame,
    QLineEdit,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from stitchcut.resources import ICON_FILE
from stitchcut.core.audio_metadata import ffprobe_is_available, set_configured_ffprobe_path
from stitchcut.core.models import CutMode
from stitchcut.core.paths import is_gone, quick_exists, quick_resolve
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import (
    AppSettings,
    CutViewState,
    MergeViewState,
    WorkspaceService,
    WorkspaceState,
)
from stitchcut.ui.about_dialog import AboutDialog
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.history_view import HistoryView
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.queue_view import QueueView
from stitchcut.ui.settings_view import SettingsView
from stitchcut.ui.theme import apply_theme
from stitchcut.ui.welcome_dialog import WelcomeDialog

logger = logging.getLogger(__name__)

STATUS_WARNING_MS = 15000
_STATE_FILE_RETRY_MS = 2000
# How often the session is compared with the saved one: a change is saved 1-2 checks later.
_SESSION_CHECK_MS = 1000
_DEFAULT_WINDOW_RECT = (100, 100, 1280, 800)
# More than any screen has; anything beyond this in a saved geometry is damage.
_MAX_WINDOW_COORDINATE = 100_000


def _saved_window_rect(geometry: object) -> tuple[int, int, int, int]:
    """x, y, width and height from the saved settings; the defaults when they make no sense.

    The file can be edited or damaged, and a value Qt cannot take must not stop the program.
    """
    if isinstance(geometry, dict):
        values = [geometry.get(key, default) for key, default in zip(("x", "y", "width", "height"), _DEFAULT_WINDOW_RECT)]
    elif isinstance(geometry, (list, tuple)) and len(geometry) >= 4:
        values = list(geometry[:4])
    else:
        return _DEFAULT_WINDOW_RECT
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) <= _MAX_WINDOW_COORDINATE for v in values):
        return _DEFAULT_WINDOW_RECT
    x, y, width, height = (int(v) for v in values)
    if width <= 0 or height <= 0:
        return _DEFAULT_WINDOW_RECT
    return x, y, width, height


class MainWindow(QMainWindow):
    """Main desktop interface window orchestrating all StitchCut tabs and persistence."""

    def __init__(
        self,
        config_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        QApplication.setApplicationDisplayName("")
        self.setWindowTitle("StitchCut - Audio Stitching & Batch Slicing")
        self.setWindowIcon(QIcon(str(ICON_FILE)))
        self.resize(1280, 800)
        self.setMinimumSize(850, 580)

        # 1. Initialize core services
        self.workspace_service = WorkspaceService(config_dir=config_dir)
        self.history_service = HistoryService(config_dir=config_dir)

        # 2. Load workspace state
        self.workspace_state = self.workspace_service.load()
        # Every probe (views, command builder, validator) uses the ffprobe from Settings.
        set_configured_ffprobe_path(self.workspace_state.settings.custom_ffprobe_path)

        # The queue shares the live settings object edited by the Settings tab.
        self.queue_manager = QueueManager(
            config_dir=config_dir,
            history_service=self.history_service,
            parent=self,
            settings=self.workspace_state.settings,
        )

        # 3. Apply settings: Language and Theme
        set_application_language(self.workspace_state.settings.language)
        apply_theme(self, self.workspace_state.settings.theme)

        # 4. Construct UI tabs
        self._init_ui()
        self._restore_window_geometry()
        self._connect_signals()
        self.retranslate_ui()

        # 5. Handle startup welcome dialog if configured
        if self.workspace_state.settings.startup_mode == "ask_welcome":
            self._handle_welcome_dialog()
        elif self.workspace_state.settings.startup_mode != "clean_start":
            self._restore_session_state()

        # 6. The session is saved soon after it changes, not only at closing: after a crash, a
        # kill or a power cut the Merge list and the Cut fields would be gone.  What is on screen
        # now is what the file holds (or the defaults), so only a later change is saved.
        self._saved_session_look = self._session_look()
        self._last_session_look = self._saved_session_look
        self._session_autosave = QTimer(self)
        self._session_autosave.setInterval(_SESSION_CHECK_MS)
        self._session_autosave.timeout.connect(self._save_session_if_changed)
        self._session_autosave.start()

    def _init_ui(self) -> None:
        self.central_widget = QWidget(self)
        self.setCentralWidget(self.central_widget)
        self.layout_root = QVBoxLayout(self.central_widget)
        self.layout_root.setContentsMargins(8, 8, 8, 8)

        # Shown on every tab while FFmpeg is missing: nothing works without it.
        self.banner_tools_missing = QFrame(self.central_widget)
        self.banner_tools_missing.setObjectName("banner_tools_missing")
        self.banner_tools_missing.setStyleSheet(
            "#banner_tools_missing { background-color: #78350f; border: 1px solid #d97706; border-radius: 8px; }"
        )
        layout_banner = QHBoxLayout(self.banner_tools_missing)
        layout_banner.setContentsMargins(12, 8, 12, 8)
        self.lbl_tools_missing = QLabel()
        self.lbl_tools_missing.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_tools_missing.setWordWrap(True)
        self.lbl_tools_missing.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_tools_missing.setStyleSheet("color: #fef3c7; font-weight: bold;")
        self.lbl_tools_missing.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.btn_open_settings = QPushButton()
        self.btn_open_settings.clicked.connect(self._on_open_settings_clicked)
        layout_banner.addWidget(self.lbl_tools_missing, stretch=1)
        layout_banner.addWidget(self.btn_open_settings)
        self.layout_root.addWidget(self.banner_tools_missing)

        # Shown when a file of the data folder could not be read at start (another program held it)
        # or was damaged: the user must know why the queue, history or settings look empty.
        self.banner_state_files = QFrame(self.central_widget)
        self.banner_state_files.setObjectName("banner_state_files")
        self.banner_state_files.setStyleSheet(
            "#banner_state_files { background-color: #78350f; border: 1px solid #d97706; border-radius: 8px; }"
        )
        layout_state = QHBoxLayout(self.banner_state_files)
        layout_state.setContentsMargins(12, 8, 12, 8)
        self.lbl_state_files = QLabel()
        self.lbl_state_files.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_state_files.setWordWrap(True)
        self.lbl_state_files.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_state_files.setStyleSheet("color: #fef3c7; font-weight: bold;")
        self.lbl_state_files.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.btn_hide_state_files = QPushButton()
        self.btn_hide_state_files.clicked.connect(self._on_hide_state_files_clicked)
        layout_state.addWidget(self.lbl_state_files, stretch=1)
        layout_state.addWidget(self.btn_hide_state_files)
        self.layout_root.addWidget(self.banner_state_files)
        self.banner_state_files.setVisible(False)
        self._state_files_banner_hidden_by_user = False

        # Tabs
        self.tabs = QTabWidget(self.central_widget)
        self.tabs.setDocumentMode(True)

        self.merge_view = MergeView(queue_manager=self.queue_manager, parent=self, settings=self.workspace_state.settings)
        self.cut_view = CutView(queue_manager=self.queue_manager, parent=self)
        self.queue_view = QueueView(queue_manager=self.queue_manager, parent=self)
        self.history_view = HistoryView(history_service=self.history_service, parent=self)
        self.settings_view = SettingsView(settings=self.workspace_state.settings, parent=self)

        self.tabs.addTab(self.merge_view, "Merge")
        self.tabs.addTab(self.cut_view, "Cut")
        self.tabs.addTab(self.queue_view, "Queue")
        self.tabs.addTab(self.history_view, "History")
        self.tabs.addTab(self.settings_view, "Settings")

        self.layout_root.addWidget(self.tabs)

        # Status Bar
        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self._tools_available = self._find_tools()
        self._show_tools_status()

        # Menu bar
        self._create_menus()

    def _find_tools(self) -> bool:
        """True when both FFmpeg and ffprobe can be found (Settings first, then PATH)."""
        ffmpeg_custom = self.workspace_state.settings.custom_ffmpeg_path
        # A path chosen in Settings counts on its own: no fallback to another copy on PATH.
        has_ffmpeg = bool(ffmpeg_custom.is_file() or shutil.which(str(ffmpeg_custom))) if ffmpeg_custom else bool(shutil.which("ffmpeg"))
        return has_ffmpeg and ffprobe_is_available()

    def _show_tools_status(self) -> None:
        self.banner_tools_missing.setVisible(not self._tools_available)
        self.status_bar.showMessage(
            self.tr("Ready") if self._tools_available else self.tr("Warning: FFmpeg is missing from PATH or settings")
        )

    def _on_tool_settings_updated(self) -> None:
        """The paths in Settings changed: files that needed FFmpeg can be read now."""
        was_available = self._tools_available
        self._tools_available = self._find_tools()
        if self._tools_available != was_available:
            self._show_tools_status()
        if self._tools_available and not was_available:
            self.merge_view.recheck_unreadable_files()
            self.cut_view.recheck_unreadable_source()

    def _on_open_settings_clicked(self) -> None:
        self.tabs.setCurrentWidget(self.settings_view)

    def _state_file_notices(self) -> list[str]:
        """What the user must know about the files of the data folder, one sentence each."""
        notices: list[str] = []
        if self.workspace_service.file_unread:
            notices.append(self.tr(
                "The settings and the last session could not be read because their file is in use by another program, "
                "for example an antivirus or OneDrive. The default settings are used now. The saved ones are kept, "
                "so what you change now will not be saved. Restart StitchCut once the file is free."
            ))
        if self.queue_manager.queue_file_unread:
            notices.append(self.tr(
                "The saved queue could not be read because its file is in use by another program. "
                "It is kept, and its tasks will appear here once the file is free."
            ))
        if self.history_service.file_unread:
            notices.append(self.tr(
                "The history could not be read because its file is in use by another program. "
                "It is kept, and it will appear here once the file is free."
            ))
        # Found damaged at start: started again from nothing, with a copy of the old file kept.
        if self.workspace_service.damaged_copy is not None:
            notices.append(self.tr("The settings file was damaged, so the default settings are used. The old file is kept as {0}").format(
                self.workspace_service.damaged_copy))
        if self.queue_manager.damaged_copy is not None:
            notices.append(self.tr("The queue file was damaged, so the queue starts empty. The old file is kept as {0}").format(
                self.queue_manager.damaged_copy))
        if self.history_service.damaged_copy is not None:
            notices.append(self.tr("The history file was damaged, so the history starts empty. The old file is kept as {0}").format(
                self.history_service.damaged_copy))
        return notices

    def _update_state_files_banner(self) -> None:
        notices = self._state_file_notices()
        self.lbl_state_files.setText("\n".join(notices))
        self.banner_state_files.setVisible(bool(notices) and not self._state_files_banner_hidden_by_user)

    def _on_hide_state_files_clicked(self) -> None:
        self._state_files_banner_hidden_by_user = True
        self.banner_state_files.hide()

    def _read_unread_history_again(self) -> None:
        """The history file was held at start: read again until it is free, then show it."""
        if self.history_service.read_again():
            self._history_retry.stop()
            self.history_view.refresh_history()
            self._update_state_files_banner()

    def _create_menus(self) -> None:
        self.menu_bar = self.menuBar()

        # File menu
        self.menu_file = self.menu_bar.addMenu(self.tr("File"))
        self.action_exit = QAction(self.tr("Exit"), self)
        self.action_exit.setObjectName("action_exit")
        # The standard "Quit" key is empty on Windows.
        self.action_exit.setShortcut(QKeySequence("Ctrl+Q"))
        self.action_exit.triggered.connect(self.close)
        self.menu_file.addAction(self.action_exit)

        # Help menu
        self.menu_help = self.menu_bar.addMenu(self.tr("Help"))
        self.action_about = QAction(self.tr("About StitchCut"), self)
        self.action_about.setObjectName("action_about")
        self.action_about.setShortcut(QKeySequence("F1"))
        self.action_about.triggered.connect(self._show_about_dialog)
        self.menu_help.addAction(self.action_about)

    def _connect_signals(self) -> None:
        # Cross-view workflow: MergeView -> CutView
        self.merge_view.send_to_cut_requested.connect(self._on_merge_send_to_cut)
        self.merge_view.lossless_plan_hidden.connect(self.settings_view.show_lossless_plan_choice)

        self.history_view.load_into_cut_requested.connect(self._on_history_load_into_cut)

        # Settings dynamic reactions
        self.settings_view.language_changed.connect(self._on_language_changed)
        self.settings_view.theme_changed.connect(self._on_theme_changed)
        self.settings_view.settings_updated.connect(self._on_tool_settings_updated)

        # Queue updates history view
        self.queue_manager.task_finished.connect(lambda _: self.history_view.refresh_history())
        self.queue_manager.state_save_failed.connect(self._on_queue_save_failed)
        self.queue_manager.history_save_failed.connect(lambda text: self.status_bar.showMessage(text, STATUS_WARNING_MS))
        # The queue file held at start is read once it is free: the banner then says less.
        self.queue_manager.queue_state_changed.connect(self._update_state_files_banner)
        self._history_retry = QTimer(self)
        self._history_retry.setInterval(_STATE_FILE_RETRY_MS)
        self._history_retry.timeout.connect(self._read_unread_history_again)
        if self.history_service.file_unread:
            self._history_retry.start()

    def _on_queue_save_failed(self, _reason: str) -> None:
        if self.queue_manager.save_problem_is_a_full_disk:
            text = self.tr("The queue could not be saved because the disk of the data folder is full. It will be saved once there is room.")
        else:
            text = self.tr("The queue could not be saved because its file is in use. It will be saved once the file is free.")
        self.status_bar.showMessage(text, STATUS_WARNING_MS)

    def _on_merge_send_to_cut(self, file_path: Path) -> None:
        """Loads merged output file into CutView and switches active tab."""
        self.cut_view.set_source(file_path)
        self.tabs.setCurrentIndex(1)  # Tab 1 is Cut View
        self.status_bar.showMessage(self.tr("Loaded '{0}' into Cut View").format(file_path.name), 3000)

    def _on_history_load_into_cut(self, entry: HistoryEntry) -> None:
        """Puts a cut of the history back into the Cut tab, to correct it and cut again."""
        source = entry.input_paths[0]
        if not self.cut_view.load_cut(source, entry.time_range):
            QMessageBox.information(
                self,
                self.tr("Information"),
                self.tr("A cut is still running. Load this one when it has finished."),
            )
            return
        self.tabs.setCurrentWidget(self.cut_view)
        self.status_bar.showMessage(self.tr("Loaded '{0}' into Cut View").format(source.name), 3000)

    def _on_language_changed(self, language: str) -> None:
        """Switches runtime language immediately across all open components."""
        set_application_language(language)
        self.workspace_state.settings.language = language
        self.retranslate_ui()

    def _on_theme_changed(self, theme: str) -> None:
        """Applies theme stylesheet immediately across the application."""
        self.workspace_state.settings.theme = theme
        apply_theme(self, theme)
        # Table cells are painted with the colours of the theme they were filled in.
        self.merge_view._refresh_table()
        self.queue_view._refresh_table()
        self.history_view.refresh_history()
        # A theme may draw headers with another font: the columns are measured again.
        self.merge_view.retranslate_ui()
        self.queue_view.retranslate_ui()
        self.history_view.retranslate_ui()

    def _show_about_dialog(self) -> None:
        dlg = AboutDialog(parent=self)
        dlg.exec()
        dlg.deleteLater()  # this window would keep every opened copy until the program ends

    def _handle_welcome_dialog(self) -> None:
        dlg = WelcomeDialog(parent=self)
        if dlg.exec() == WelcomeDialog.DialogCode.Accepted:
            if dlg.remember_choice:
                if dlg.selected_action == "continue":
                    self.workspace_state.settings.startup_mode = "restore_session"
                else:
                    self.workspace_state.settings.startup_mode = "clean_start"
                self._save_session_state()

            if dlg.selected_action == "continue":
                self._restore_session_state()
            elif dlg.selected_action == "merge":
                self.tabs.setCurrentIndex(0)
            elif dlg.selected_action == "cut":
                self.tabs.setCurrentIndex(1)
        dlg.deleteLater()

    def _restore_window_geometry(self) -> None:
        state = self.workspace_state
        if state.settings.window_geometry:
            geom = state.settings.window_geometry
            x, y, w, h = _saved_window_rect(geom)
            is_max = isinstance(geom, dict) and bool(geom.get("is_maximized", False))

            candidate_rect = QRect(x, y, w, h)
            is_visible = False
            for screen in QApplication.screens():
                avail = screen.availableGeometry()
                intersection = avail.intersected(candidate_rect)
                if intersection.width() >= w * 0.5 and intersection.height() >= min(100, h * 0.5):
                    clamped_x = max(avail.left(), min(x, avail.right() - w))
                    clamped_y = max(avail.top(), min(y, avail.bottom() - h))
                    candidate_rect = QRect(clamped_x, clamped_y, w, h)
                    is_visible = True
                    break

            if is_visible:
                self.setGeometry(candidate_rect)
            else:
                primary = QApplication.primaryScreen()
                if primary:
                    avail = primary.availableGeometry()
                    center_x = avail.x() + max(0, (avail.width() - w) // 2)
                    center_y = avail.y() + max(0, (avail.height() - h) // 2)
                    self.setGeometry(center_x, center_y, w, h)
                else:
                    self.setGeometry(100, 100, w, h)

            if is_max:
                self.showMaximized()

    def _restore_session_state(self) -> None:
        """Restores persisted workspace state onto UI views."""
        state = self.workspace_state
        mode = state.settings.startup_mode

        if mode == "clean_start":
            logger.info("Clean start configured, skipping state restoration")
            return

        # Restore Merge view
        if state.merge_view.file_paths:
            if not all(is_gone(p) for p in state.merge_view.file_paths):
                self.merge_view.set_files(state.merge_view.file_paths)
            else:
                self.merge_view.set_files([])

        # Restore Merge template first
        if state.merge_view.selected_template:
            tmpl_idx = self.merge_view.combo_template.findData(state.merge_view.selected_template)
            if tmpl_idx >= 0:
                self.merge_view.combo_template.setCurrentIndex(tmpl_idx)

        # Then restore custom_name so template change doesn't overwrite it
        if state.merge_view.custom_name:
            self.merge_view.txt_custom_name.setText(state.merge_view.custom_name)
            self.merge_view._update_preview()

        if state.merge_view.output_dir and not is_gone(state.merge_view.output_dir):
            self.merge_view.txt_output_dir.setText(str(state.merge_view.output_dir))

        if state.merge_view.target_format and hasattr(self.merge_view, "combo_target_format"):
            fmt_idx = self.merge_view.combo_target_format.findData(state.merge_view.target_format)
            if fmt_idx >= 0:
                self.merge_view.combo_target_format.setCurrentIndex(fmt_idx)

        # Restore Cut view
        if state.cut_view.source_path and quick_exists(state.cut_view.source_path, if_unknown=True):
            self.cut_view.set_source(state.cut_view.source_path)

        # The range and the label belong to that recording: without it they would pass to the next one.
        recording_is_missing = state.cut_view.source_path is not None and self.cut_view.get_source() is None
        recording_is_gone = recording_is_missing and is_gone(state.cut_view.source_path)
        saved_to_end = state.cut_view.to_end and not recording_is_gone
        if recording_is_gone:
            logger.info("The recording of the last session is gone, its range is not restored")
        elif state.cut_view.range_fields is not None:
            self.cut_view.restore_range(*state.cut_view.range_fields)
        elif state.cut_view.ranges_text:
            line = state.cut_view.ranges_text.strip()
            if line:
                from stitchcut.core.time_utils import format_seconds_to_time, parse_range_list

                def field_text(seconds: float) -> str:
                    return format_seconds_to_time(seconds, include_ms=abs(seconds - round(seconds)) >= 0.0005)

                # StitchCut 0.1.2 wrote "start - end label": split at those places, so
                # that the words and times of a label are never read as a part of the range.
                saved = re.fullmatch(r"(\S+ - \S+)(?: (.*))?", line)
                times, label = (saved.group(1), saved.group(2)) if saved else (line, None)
                # parse_range_list never raises for text: problems come back as warnings.
                ranges, warnings = parse_range_list(times)
                for w in warnings:
                    logger.warning("Saved cut range could not be fully restored: %s", w)
                if ranges:
                    r = ranges[0]
                    end_text = field_text(r.end_seconds) if r.end_seconds is not None else ""
                    self.cut_view.restore_range(field_text(r.start_seconds), end_text, label or r.label or "")
                    saved_to_end = saved_to_end or r.is_to_end
                elif label:
                    self.cut_view.txt_label.setText(label)
        self.cut_view.chk_to_end.setChecked(saved_to_end)
        if recording_is_missing and not recording_is_gone:
            self.cut_view.wait_for_recording(state.cut_view.source_path)

        if state.cut_view.selected_formats:
            self.cut_view._restore_selected_formats(state.cut_view.selected_formats)

        if hasattr(state.cut_view, "mp3_config") and state.cut_view.mp3_config:
            idx = self.cut_view.combo_mp3_bitrate.findData(state.cut_view.mp3_config.bitrate_kbps)
            if idx >= 0:
                self.cut_view.combo_mp3_bitrate.setCurrentIndex(idx)
            self.cut_view.chk_mp3_vbr.setChecked(state.cut_view.mp3_config.vbr)
            idx = self.cut_view.combo_mp3_channels.findData(state.cut_view.mp3_config.channels)
            if idx >= 0:
                self.cut_view.combo_mp3_channels.setCurrentIndex(idx)

        if hasattr(state.cut_view, "aac_config") and state.cut_view.aac_config:
            idx = self.cut_view.combo_aac_bitrate.findData(state.cut_view.aac_config.bitrate_kbps)
            if idx >= 0:
                self.cut_view.combo_aac_bitrate.setCurrentIndex(idx)

        # Restore Cut template
        if state.cut_view.selected_template:
            cut_tmpl_idx = self.cut_view.combo_cut_template.findData(state.cut_view.selected_template)
            if cut_tmpl_idx >= 0:
                self.cut_view.combo_cut_template.setCurrentIndex(cut_tmpl_idx)

        # A cut mode saved by an earlier version is read and left alone: there is one mode now.

        folder_of_gone_recording = recording_is_gone and state.cut_view.output_dir == state.cut_view.source_path.parent
        if (
            state.cut_view.output_dir
            and not folder_of_gone_recording
            and not is_gone(state.cut_view.output_dir)
        ):
            self.cut_view.txt_output_dir.setText(str(state.cut_view.output_dir))

        # Restore active tab
        if 0 <= state.settings.active_tab_index < self.tabs.count():
            self.tabs.setCurrentIndex(state.settings.active_tab_index)

    def _collect_current_state(self) -> WorkspaceState:
        """Captures complete runtime state for persistence."""
        geom = self.geometry()
        window_geometry = {
            "x": geom.x(),
            "y": geom.y(),
            "width": geom.width(),
            "height": geom.height(),
            "is_maximized": self.isMaximized(),
        }

        merge_out = quick_resolve(self.merge_view.txt_output_dir.text().strip()) if self.merge_view.txt_output_dir.text().strip() else None
        cut_out = quick_resolve(self.cut_view.txt_output_dir.text().strip()) if self.cut_view.txt_output_dir.text().strip() else None

        target_fmt = (
            self.merge_view.combo_target_format.currentData()
            if hasattr(self.merge_view, "combo_target_format")
            else "auto"
        )
        merge_state = MergeViewState(
            file_paths=self.merge_view.get_files(),
            selected_template=self.merge_view.combo_template.currentData() or "custom",
            custom_name=self.merge_view.txt_custom_name.text().strip(),
            output_dir=merge_out,
            target_format=target_fmt or "auto",
        )

        cut_mode = CutMode.ORIGINAL  # the only mode; the formats of the Cut tab do the rest

        # Always what the fields hold now: a range restored at start-up may have been changed since.
        from stitchcut.core.time_utils import format_seconds_to_time, parse_time_to_seconds

        def canonical(text: str) -> str:
            """A typed time as HH:MM:SS(.mmm), so the saved range reads back the same ("1" is one second)."""
            try:
                seconds = parse_time_to_seconds(text)
            except ValueError:
                return text
            return format_seconds_to_time(seconds, include_ms=abs(seconds - round(seconds)) >= 0.0005)

        ranges_txt = ""
        s = canonical(self.cut_view.txt_start_time.text().strip())
        # With "To end of file" the end field does not count (it may even be before the start).
        e = "end" if self.cut_view.chk_to_end.isChecked() else canonical(self.cut_view.txt_end_time.text().strip())
        lbl = self.cut_view.txt_label.text().strip()
        if s or e or lbl:
            ranges_txt = f"{s} - {e} {lbl}".strip()

        from stitchcut.core.models import MP3Config, AACConfig
        mp3_cfg = MP3Config(
            bitrate_kbps=int(self.cut_view.combo_mp3_bitrate.currentData() or 192),
            vbr=self.cut_view.chk_mp3_vbr.isChecked(),
            channels=self.cut_view.combo_mp3_channels.currentData() or "original",
        )
        aac_cfg = AACConfig(
            bitrate_kbps=int(self.cut_view.combo_aac_bitrate.currentData() or 192),
        )

        cut_state = CutViewState(
            source_path=self.cut_view.get_source() or self.cut_view.waiting_recording(),
            ranges_text=ranges_txt,
            selected_template=self.cut_view.combo_cut_template.currentData() or "{source}_{start}-{end}",
            cut_mode=cut_mode,
            selected_formats=self.cut_view._get_selected_formats(),
            mp3_config=mp3_cfg,
            aac_config=aac_cfg,
            to_end=self.cut_view.chk_to_end.isChecked(),
            range_fields=(s, canonical(self.cut_view.txt_end_time.text().strip()), lbl),
            output_dir=cut_out,
        )

        settings = AppSettings(
            language=self.settings_view.combo_language.currentData() or self.workspace_state.settings.language,
            theme=self.settings_view.combo_theme.currentData() or self.workspace_state.settings.theme,
            startup_mode=self.settings_view.combo_startup.currentData() or self.workspace_state.settings.startup_mode,
            # quick_resolve: saved also while working, so a path on a silent server must not hold the window.
            custom_ffmpeg_path=quick_resolve(self.settings_view.txt_ffmpeg_path.text()) if self.settings_view.txt_ffmpeg_path.text().strip() else None,
            custom_ffprobe_path=quick_resolve(self.settings_view.txt_ffprobe_path.text()) if self.settings_view.txt_ffprobe_path.text().strip() else None,
            active_tab_index=self.tabs.currentIndex(),
            window_geometry=window_geometry,
            suppress_lossless_plan_dialog=self.workspace_state.settings.suppress_lossless_plan_dialog,
        )

        recent = self.workspace_state.recent
        if self.cut_view.get_source():
            recent.add_recent_source(self.cut_view.get_source())
        if merge_out:
            recent.last_merge_output_dir = merge_out
        if cut_out:
            recent.last_cut_output_dir = cut_out

        return WorkspaceState(
            merge_view=merge_state,
            cut_view=cut_state,
            settings=settings,
            recent=recent,
        )

    def _save_session_state(self) -> None:
        """Persists workspace session state safely."""
        try:
            look = self._session_look()
            current_state = self._collect_current_state()
            self.workspace_service.save(current_state)
            self._saved_session_look = look
            logger.info("Successfully persisted session state")
        except Exception as e:
            logger.error("Failed to persist session state: %s", e)

    def _session_look(self) -> tuple:
        """What the session file would hold, read cheaply from the widgets (no path is resolved).

        The window's place is left out: moving it is saved with the next change or at closing.
        """
        values: list[object] = [tuple(self.merge_view.get_files()), self.cut_view.get_source(), self.tabs.currentIndex()]
        for view in (self.merge_view, self.cut_view, self.settings_view):
            values.extend(w.text() for w in view.findChildren(QLineEdit))
            values.extend(w.currentIndex() for w in view.findChildren(QComboBox))
            values.extend(w.isChecked() for w in view.findChildren(QAbstractButton) if w.isCheckable())
        return tuple(values)

    def _save_session_if_changed(self) -> None:
        """Saves the session once a change has stayed the same for one check (not while typing)."""
        if self.workspace_service.file_unread:
            return  # the saved settings could not be read: they are never replaced (C-01)
        look = self._session_look()
        settled = look == self._last_session_look
        self._last_session_look = look
        if settled and look != self._saved_session_look:
            self._save_session_state()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Persists workspace session state safely before closing."""
        # The guard must reflect the *process* reality, not the queue state machine:
        # a paused queue still owns a live ffmpeg child that has to be terminated.
        if self.queue_manager.has_live_process or self.queue_manager.is_running:
            res = QMessageBox.question(
                self,
                self.tr("Tasks Running"),
                self.tr("Tasks are currently running. Are you sure you want to exit and cancel them?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if res != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.queue_manager.pause_queue()
            self.queue_manager.shutdown()

        if not self.queue_manager.save_everything_now():
            # Stage 9: on a full disk the reason given was "its file is in use".
            if self.queue_manager.save_problem_is_a_full_disk:
                question = self.tr("The queue or the history could not be saved because the disk of the data folder is full. Changes since the last save will be lost if you close now. Close anyway?")
            else:
                question = self.tr("The queue or the history could not be saved because its file is in use, for example by an antivirus or OneDrive. Changes since the last save will be lost if you close now. Close anyway?")
            res = QMessageBox.question(
                self,
                self.tr("Warning"),
                question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if res != QMessageBox.StandardButton.Yes:
                event.ignore()
                return

        self._session_autosave.stop()
        self._save_session_state()
        super().closeEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        """Handles live language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            # The user may have just closed the program that held a file locked.
            self.merge_view.recheck_unreadable_files()
            self.cut_view.recheck_unreadable_source()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Refreshes all texts dynamically."""
        self.setWindowTitle(self.tr("StitchCut - Audio Stitching & Batch Slicing"))
        if hasattr(self, "status_bar"):
            self._tools_available = self._find_tools()
            self._show_tools_status()
            self.lbl_tools_missing.setText(
                self.tr(
                    "FFmpeg was not found, so merging and cutting will not work. "
                    "Install it by running 'winget install Gyan.FFmpeg --source winget' in PowerShell and restart StitchCut, "
                    "or set the paths to its files in Settings."
                )
            )
            self.btn_open_settings.setText(self.tr("Open Settings"))
            self.btn_hide_state_files.setText(self.tr("Hide"))
            self._update_state_files_banner()
        self.tabs.setTabText(0, self.tr("Merge"))
        self.tabs.setTabText(1, self.tr("Cut"))
        self.tabs.setTabText(2, self.tr("Queue"))
        self.tabs.setTabText(3, self.tr("History"))
        self.tabs.setTabText(4, self.tr("Settings"))
        # Two Tab stops that a screen reader read without a name: the tabs themselves and the
        # scrolled page of a tab (it takes focus so that the page can be scrolled with the keys).
        self.tabs.setAccessibleName(self.tr("Tabs of the program"))
        for view in (getattr(self, name, None) for name in ("merge_view", "cut_view", "settings_view")):
            area = getattr(view, "scroll_area", None)
            if area is not None:
                area.setAccessibleName(self.tabs.tabText(self.tabs.indexOf(view)).replace("&", ""))

        if hasattr(self, "menu_file"):
            self.menu_file.setTitle(self.tr("File"))
            self.action_exit.setText(self.tr("Exit"))
            self.menu_help.setTitle(self.tr("Help"))
            self.action_about.setText(self.tr("About StitchCut"))

        if hasattr(self, "merge_view"):
            self.merge_view.retranslate_ui()
        if hasattr(self, "cut_view"):
            self.cut_view.retranslate_ui()
        if hasattr(self, "queue_view"):
            self.queue_view.retranslate_ui()
        if hasattr(self, "history_view"):
            self.history_view.retranslate_ui()
        if hasattr(self, "settings_view"):
            self.settings_view.retranslate_ui()
