"""Merge (stitching) view tab."""

from __future__ import annotations

import logging
from functools import partial
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from stitchcut.core.audio_metadata import (
    compare_merge_compatibility,
    ffprobe_is_available,
    file_stamp,
    probe_media_files_batch_worker,
    count_damaged_samples,
    unreadable_reason,
)
from stitchcut.i18n.catalog import format_verification_badge, get_application_language
from stitchcut.core.filename_utils import (
    KNOWN_MEDIA_EXTENSIONS,
    ensure_media_extension,
    extract_datetime_from_filename,
    in_name_order,
    media_file_dialog_filter,
    natural_key,
    propose_merged_filename,
    resolve_collision_path,
)
from stitchcut.core.models import (
    MediaMetadata,
    MergeTaskConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    can_join_by_copy,
    extension_fits_content,
    format_user_friendly_codec,
    is_lossy_codec,
)
from stitchcut.core.time_utils import format_seconds_to_time
from stitchcut.services.conversion_plan import (
    ConversionPlan,
    build_conversion_plan,
    ogg_lfe_is_louder,
    ogg_lfe_sentence,
    unknown_wma_note,
)
from stitchcut.core.paths import MAX_PATH_WITHOUT_LONG_PATHS, quick_exists, quick_resolve
from stitchcut.core.process_utils import AsyncJob
from stitchcut.services.os_utils import open_file_with_default_app, show_in_file_manager
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import AppSettings
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from stitchcut.ui.drop_down import DropDownList
from stitchcut.ui.error_display import (
    OPEN_ERRORS,
    announce,
    error_details,
    error_summary,
    output_folder_problem,
    output_name_problem,
    path_length_problem,
    show_error_details,
    warn_could_not_open,
)
from stitchcut.ui.layouts.flow_layout import FlowLayout, labeled_field
from stitchcut.ui.layouts.wrapping_label import MiddleElidedLabel, WrapAnywhereLabel
from stitchcut.ui.table_columns import fit_columns
from stitchcut.ui.theme import set_tone, tone_color

logger = logging.getLogger(__name__)

# Reason of a file that was read but holds NaN or infinite samples, followed by their number.
_DAMAGED_SAMPLES_REASON = "damaged_samples:"

_TABLE_MINIMUM_HEIGHT = 150


class MergeTableWidget(QTableWidget):
    """The list of files to merge."""

    def sizeHint(self) -> QSize:
        # Asks for less than Qt's default, so a window of normal height needs no scrollbar;
        # any free space still goes to the table.
        return QSize(super().sizeHint().width(), _TABLE_MINIMUM_HEIGHT)


def _short_list(names: list[str], shown: int = 5) -> str:
    """ "a.txt, b.doc +3": a few names, then how many more."""
    text = ", ".join(names[:shown])
    return f"{text} +{len(names) - shown}" if len(names) > shown else text


class MergeView(QWidget):
    """Interactive view for sorting, stream compatibility checking, and merging media files."""

    send_to_cut_requested = Signal(Path)
    probe_finished = Signal()  # all files of the list analysed (metadata cache updated)
    lossless_plan_hidden = Signal()  # "do not show" ticked in the window of the conversion plan

    def __init__(
        self,
        queue_manager: QueueManager,
        parent: QWidget | None = None,
        settings: AppSettings | None = None,
    ) -> None:
        super().__init__(parent)
        self.queue_manager = queue_manager
        # The settings saved in workspace.json; the main window passes its own.
        self._settings = settings if settings is not None else AppSettings()
        self.setAcceptDrops(True)

        self._files: list[Path] = []
        # Only files that were read.  A failed read is not remembered: the reason (a locked
        # file, a missing FFmpeg) can pass at any moment, and then the file must simply work.
        self._metadata_cache: dict[Path, MediaMetadata] = {}
        self._probe_jobs: list[AsyncJob] = []
        self._probing_paths: set[Path] = set()
        self._unreadable_reasons: dict[Path, str] = {}
        # (size, mtime) of each file when it was read: a replaced file is read again.
        self._metadata_stamps: dict[Path, tuple[int, int] | None] = {}
        self._active_merge_task_id: str | None = None
        self._last_output_path: Path | None = None
        self._last_completed_task: TaskItem | None = None
        self._error_details = ""
        self._announced_status = ""  # the error already told to a screen reader in this attempt

        self._init_ui()
        self._connect_signals()
        self.retranslate_ui()
        self._update_ui_state()

    def _init_ui(self) -> None:
        # In a low window the view scrolls instead of squeezing the table and the buttons.
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_content = QWidget()
        self.layout_main = QVBoxLayout(self.scroll_content)
        self.layout_main.setContentsMargins(16, 16, 16, 16)
        self.layout_main.setSpacing(14)
        self.scroll_area.setWidget(self.scroll_content)
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.addWidget(self.scroll_area)

        # 1. File table & controls group
        self.group_files = QGroupBox("Files to Merge")
        self.layout_files = QVBoxLayout(self.group_files)
        self.layout_files.setSpacing(10)

        # Toolbar above table
        self.layout_table_tools = FlowLayout(spacing=6)
        self.btn_add_files = QPushButton("Add Files...")
        self.btn_add_folder = QPushButton("Add Folder...")
        self.btn_move_top = QPushButton("Move to Top")
        self.btn_move_up = QPushButton("Move Up")
        self.btn_move_down = QPushButton("Move Down")
        self.btn_move_bottom = QPushButton("Move to Bottom")
        self.btn_remove = QPushButton("Remove")
        self.btn_clear = QPushButton(self.tr("&Clear All"))

        for btn in (
            self.btn_add_files,
            self.btn_add_folder,
            self.btn_move_top,
            self.btn_move_up,
            self.btn_move_down,
            self.btn_move_bottom,
            self.btn_remove,
            self.btn_clear,
        ):
            btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)

        self.layout_table_tools.addWidget(self.btn_add_files)
        self.layout_table_tools.addWidget(self.btn_add_folder)
        self.layout_table_tools.addWidget(self.btn_move_top)
        self.layout_table_tools.addWidget(self.btn_move_up)
        self.layout_table_tools.addWidget(self.btn_move_down)
        self.layout_table_tools.addWidget(self.btn_move_bottom)
        self.layout_table_tools.addWidget(self.btn_remove)
        self.layout_table_tools.addWidget(self.btn_clear)

        self.lbl_sort_by = QLabel("Sort By:")
        self.combo_sort = DropDownList()
        self.combo_sort.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_sort.setMinimumWidth(210)
        self.combo_sort.addItem("Manual / Drop Order", "manual")
        self.combo_sort.addItem("Date in Filename (Chronological)", "date")
        self.combo_sort.addItem("File Modification Time (mtime)", "mtime")
        self.combo_sort.addItem("Alphabetical", "alpha")
        self.layout_table_tools.addWidget(labeled_field(self.lbl_sort_by, self.combo_sort))

        self.layout_files.addLayout(self.layout_table_tools)

        # Table
        self.table_files = MergeTableWidget(0, 8)
        # Tab leaves the table (arrows move inside it); by default Tab went round its cells for good.
        self.table_files.setTabKeyNavigation(False)
        self.table_files.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table_files.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table_files.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table_files.verticalHeader().setVisible(False)
        header = self.table_files.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table_files.setColumnWidth(0, 55)   # #
        self.table_files.setColumnWidth(1, 380)  # File Name
        self.table_files.setColumnWidth(2, 85)   # Duration
        self.table_files.setColumnWidth(3, 85)   # Codec
        self.table_files.setColumnWidth(4, 95)   # Sample Rate
        self.table_files.setColumnWidth(5, 75)   # Channels
        self.table_files.setColumnWidth(6, 85)   # Bit Depth
        self.table_files.setColumnWidth(7, 85)   # Size
        self.table_files.setMinimumHeight(_TABLE_MINIMUM_HEIGHT)
        self.table_files.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.layout_files.addWidget(self.table_files)

        # Compatibility indicator
        self.layout_compatibility = QHBoxLayout()
        self.lbl_compat_title = QLabel("Stream Compatibility:")
        self.lbl_compat_title.setStyleSheet("font-weight: 600;")
        self.lbl_compatibility = QLabel("No files selected")
        self.lbl_compatibility.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_compatibility.setStyleSheet("font-weight: 500;")
        self.lbl_compatibility.setWordWrap(True)
        self.layout_compatibility.addWidget(self.lbl_compat_title)
        self.layout_compatibility.addWidget(self.lbl_compatibility, stretch=1)
        self.layout_files.addLayout(self.layout_compatibility)

        self.layout_main.addWidget(self.group_files)

        # 2. Output Settings Group
        self.group_output = QGroupBox("Output Settings")
        self.layout_output = QVBoxLayout(self.group_output)
        self.layout_output.setSpacing(10)

        # Template row
        self.layout_template = FlowLayout(spacing=6)
        self.lbl_template = QLabel("Output Naming Template:")
        self.combo_template = DropDownList()
        self.combo_template.addItem("Date Range ({first_date_dmy}-{last_date_dmy})", "{first_date_dmy}-{last_date_dmy}")
        self.combo_template.addItem("First File ({first_stem}_merged)", "{first_stem}_merged")
        self.combo_template.addItem("Folder Name ({folder_name}_{today})", "{folder_name}_{today}")
        self.combo_template.addItem("Custom Name", "custom")
        custom_idx = self.combo_template.findData("custom")
        if custom_idx >= 0:
            self.combo_template.setCurrentIndex(custom_idx)

        self.txt_custom_name = QLineEdit()
        self.txt_custom_name.setAccessibleName(self.tr("Custom Merged Filename"))
        self.txt_custom_name.setPlaceholderText(self.tr("Enter custom name without extension"))
        self.txt_custom_name.setVisible(True)

        self.layout_template.addWidget(labeled_field(self.lbl_template, self.combo_template))
        self.layout_template.addWidget(self.txt_custom_name)
        self.layout_output.addLayout(self.layout_template)

        # Live Preview & Target format row
        self.layout_preview = FlowLayout(spacing=6)
        self.lbl_preview_title = QLabel("Live Preview:")
        self.lbl_preview_title.setStyleSheet("font-weight: 600;")
        # One line: a long name is shortened in the middle, the whole path is in the tooltip.
        self.lbl_preview = MiddleElidedLabel("merged_output.wav")
        set_tone(self.lbl_preview, "accent", "font-weight: bold;")

        self.lbl_target_format_title = QLabel("Target Format:")
        self.combo_target_format = DropDownList()
        self.combo_target_format.addItem("Auto / Original format", "auto")
        self.combo_target_format.addItem("FLAC (Lossless)", "flac")
        self.combo_target_format.addItem("WAV (PCM)", "wav")
        self.combo_target_format.addItem("MP3 (192–320 kbps)", "mp3")
        self.combo_target_format.addItem("M4A (AAC, 192 kbps or more)", "m4a")
        self.combo_target_format.addItem("OPUS (128 kbps)", "opus")

        self.lbl_target_format = QLabel("WAV")
        set_tone(self.lbl_target_format, "success", "font-weight: bold;")

        self.layout_preview.addWidget(self.lbl_preview_title)
        self.layout_preview.addWidget(self.lbl_preview)
        self.layout_preview.addWidget(labeled_field(self.lbl_target_format_title, self.combo_target_format))
        self.layout_preview.addWidget(self.lbl_target_format)
        self.layout_output.addLayout(self.layout_preview)

        # Output folder row
        self.layout_dest = QHBoxLayout()
        self.lbl_output_dir = QLabel("Output Folder:")
        self.txt_output_dir = QLineEdit()
        self.txt_output_dir.setAccessibleName(self.tr("Output Folder"))
        self.btn_browse_output_dir = QPushButton("Browse...")
        self.btn_open_output_dir = QPushButton("Open Folder")

        self.layout_dest.addWidget(self.lbl_output_dir)
        self.layout_dest.addWidget(self.txt_output_dir)
        self.layout_dest.addWidget(self.btn_browse_output_dir)
        self.layout_dest.addWidget(self.btn_open_output_dir)
        self.layout_output.addLayout(self.layout_dest)

        self.layout_main.addWidget(self.group_output)

        # 3. Actions & In-view Progress / Success Banner
        self.layout_actions = QHBoxLayout()
        self.layout_actions.addStretch()
        self.btn_add_to_queue = QPushButton(self.tr("Add to Queue"))
        self.btn_add_to_queue.setProperty("secondary", True)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setVisible(False)

        self.btn_merge_now = QPushButton("Merge Now")
        self.btn_merge_now.setProperty("primary", True)

        self.layout_actions.addWidget(self.btn_add_to_queue)
        self.layout_actions.addWidget(self.btn_cancel)
        self.layout_actions.addWidget(self.btn_merge_now)
        self.layout_main.addLayout(self.layout_actions)


        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.layout_main.addWidget(self.progress_bar)

        # One sentence, wrapped: a failure must never push the rest of the view away.
        self.layout_status = QHBoxLayout()
        self.lbl_status = WrapAnywhereLabel()
        self.lbl_status.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setVisible(False)
        self.layout_status.addWidget(self.lbl_status, stretch=1)
        self.btn_error_details = QPushButton("Show Details")
        self.btn_error_details.setVisible(False)
        self.btn_error_details.clicked.connect(self._on_error_details_clicked)
        self.layout_status.addWidget(self.btn_error_details)
        self.layout_main.addLayout(self.layout_status)

        # Success banner card
        self.widget_success = QFrame()
        self.success_frame = self.widget_success
        self.widget_success.setFrameShape(QFrame.Shape.StyledPanel)
        self.widget_success.setStyleSheet("background-color: #064e3b; border: 1px solid #059669; border-radius: 8px; padding: 8px 10px;")
        self.widget_success.setVisible(False)

        self.layout_success = QHBoxLayout(self.widget_success)
        self.layout_success.setContentsMargins(10, 4, 10, 4)
        self.layout_success.setSpacing(8)
        self.layout_success.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.lbl_success_message = QLabel("Merge completed successfully!")
        self.lbl_success_message.setStyleSheet("color: #a7f3d0; font-weight: bold; font-size: 10pt;")
        self.lbl_success_message.setWordWrap(True)
        self.lbl_success_message.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.layout_success.addWidget(self.lbl_success_message, stretch=1)

        self.btn_send_to_cut = QPushButton("Send to Cut View")
        self.btn_open_output_dir_success = QPushButton("Open Output Folder")
        self.btn_open_output_file = QPushButton("Open Output File")
        self.btn_open_merged_folder = self.btn_open_output_dir_success
        self.btn_open_merged_file = self.btn_open_output_file
        banner_btn_style = (
            "QPushButton { min-height: 32px; max-height: 32px; height: 32px; padding: 0px 12px; margin: 0px; border: 1px solid #059669; font-size: 13px; }"
        )
        for b in (self.btn_send_to_cut, self.btn_open_output_dir_success, self.btn_open_output_file):
            b.setFixedHeight(34)
            b.setStyleSheet(banner_btn_style)

        self.btn_dismiss_success = QPushButton("✕")
        self.btn_dismiss_success.setToolTip(self.tr("Dismiss notification"))
        self.btn_dismiss_success.setFixedSize(34, 34)
        self.btn_dismiss_success.setStyleSheet(
            "QPushButton { background-color: #047857; border: 1px solid #059669; border-radius: 5px; color: #a7f3d0; font-weight: bold; font-size: 14px; min-height: 32px; max-height: 32px; height: 32px; min-width: 32px; max-width: 32px; width: 32px; padding: 0px; margin: 0px; } "
            "QPushButton:hover { background-color: #059669; color: #ffffff; }"
        )

        self.layout_success.addWidget(self.lbl_success_message, stretch=1, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.layout_success.addWidget(self.btn_send_to_cut, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.layout_success.addWidget(self.btn_open_output_dir_success, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.layout_success.addWidget(self.btn_open_output_file, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.layout_success.addWidget(self.btn_dismiss_success, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.layout_main.addWidget(self.widget_success)

        self._adjust_toolbar_widths()

    def _connect_signals(self) -> None:
        self.btn_add_files.clicked.connect(self._on_add_files_clicked)
        self.btn_add_folder.clicked.connect(self._on_add_folder_clicked)
        self.btn_move_top.clicked.connect(self._on_move_top_clicked)
        self.btn_move_up.clicked.connect(self._on_move_up_clicked)
        self.btn_move_down.clicked.connect(self._on_move_down_clicked)
        self.btn_move_bottom.clicked.connect(self._on_move_bottom_clicked)
        self.btn_remove.clicked.connect(self._on_remove_clicked)
        self.btn_clear.clicked.connect(self._on_clear_clicked)
        self.btn_dismiss_success.clicked.connect(self._reset_completed_state)
        self.combo_sort.currentIndexChanged.connect(self._on_sort_changed)

        self.combo_template.currentIndexChanged.connect(self._on_template_changed)
        self.combo_target_format.currentIndexChanged.connect(self._on_target_format_changed)
        self.txt_custom_name.textChanged.connect(self._reset_completed_state)
        self.txt_custom_name.textChanged.connect(self._update_preview)
        self.txt_output_dir.textChanged.connect(self._reset_completed_state)
        self.txt_output_dir.textChanged.connect(self._update_preview)

        self.btn_browse_output_dir.clicked.connect(self._on_browse_output_dir_clicked)
        self.btn_open_output_dir.clicked.connect(self._on_open_output_dir_clicked)
        self.btn_open_output_dir_success.clicked.connect(self._on_show_result_clicked)
        self.btn_open_output_file.clicked.connect(self._on_open_output_file_clicked)
        self.btn_send_to_cut.clicked.connect(self._on_send_to_cut_clicked)

        self.btn_add_to_queue.clicked.connect(self._on_add_to_queue_clicked)
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        self.btn_merge_now.clicked.connect(self._on_merge_now_clicked)

        # Table interactions (double-click and context menu)
        self.table_files.itemDoubleClicked.connect(self._on_table_item_double_clicked)
        self.table_files.customContextMenuRequested.connect(self._show_table_context_menu)

        self._set_up_keyboard()

        # Queue manager signals
        self.queue_manager.task_progress.connect(self._on_queue_progress)
        self.queue_manager.task_finished.connect(self._on_queue_task_finished)
        self.queue_manager.task_error.connect(self._on_queue_task_error)

    def _set_up_keyboard(self) -> None:
        """Tab goes from top to bottom; labels name their fields for screen readers (and Alt keys)."""
        order = [
            self.btn_add_files, self.btn_add_folder, self.btn_move_top, self.btn_move_up, self.btn_move_down,
            self.btn_move_bottom, self.btn_remove, self.btn_clear, self.combo_sort, self.table_files,
            self.combo_template, self.txt_custom_name, self.combo_target_format, self.txt_output_dir,
            self.btn_browse_output_dir, self.btn_open_output_dir, self.btn_add_to_queue, self.btn_cancel,
            self.btn_merge_now, self.btn_error_details, self.btn_send_to_cut, self.btn_open_output_dir_success,
            self.btn_open_output_file, self.btn_dismiss_success,
        ]
        for first, second in zip(order, order[1:]):
            self.setTabOrder(first, second)
        self.lbl_sort_by.setBuddy(self.combo_sort)
        self.lbl_template.setBuddy(self.combo_template)
        self.lbl_target_format_title.setBuddy(self.combo_target_format)
        QShortcut(QKeySequence("Ctrl+O"), self, self._on_add_files_clicked, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence("Ctrl+Return"), self, self.btn_merge_now.click, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence("Ctrl+Enter"), self, self.btn_merge_now.click, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

    # Drag and Drop
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        urls = event.mimeData().urls()
        paths: list[Path] = []
        skipped: list[str] = []
        subfolders: list[str] = []
        for url in urls:
            local_path = Path(url.toLocalFile())
            if local_path.is_dir():
                paths.extend(self._scan_folder_for_media(local_path, skipped, subfolders))
            elif local_path.is_file() and local_path.suffix.lower() in KNOWN_MEDIA_EXTENSIONS:
                paths.append(local_path)
            else:
                skipped.append(local_path.name)
        if paths:
            self.add_files(in_name_order(paths))
            event.acceptProposedAction()
        self._tell_what_was_left_out(skipped, subfolders)

    def _scan_folder_for_media(
        self, folder: Path, skipped: list[str] | None = None, subfolders: list[str] | None = None,
    ) -> list[Path]:
        """The media files of one folder, without its subfolders; what was left out goes to the lists."""
        found: list[Path] = []
        try:
            for item in in_name_order(folder.iterdir()):
                if item.is_dir():
                    if subfolders is not None:
                        subfolders.append(item.name)
                elif item.suffix.lower() in KNOWN_MEDIA_EXTENSIONS:
                    found.append(item)
                elif skipped is not None:
                    skipped.append(item.name)
        except OSError as e:
            logger.warning("Could not read folder %s: %s", folder, e)
        return found

    def _tell_what_was_left_out(self, skipped: list[str], subfolders: list[str]) -> None:
        """Nothing is left out silently: the user sees which files and folders were not added."""
        parts = []
        if skipped:
            parts.append(self.tr("Skipped files the program does not handle: {0}").format(_short_list(skipped)))
        if subfolders:
            parts.append(self.tr("Subfolders are not added: {0}").format(_short_list(subfolders)))
        if parts:
            self.lbl_status.setText(". ".join(parts))
            set_tone(self.lbl_status, "warning")
            self.lbl_status.setVisible(True)

    def get_files(self) -> list[Path]:
        return list(self._files)

    def _dismiss_success_banner(self) -> None:
        """Dismisses the green success notification banner and clears last completed task reference."""
        if hasattr(self, "widget_success"):
            self.widget_success.setVisible(False)
        if hasattr(self, "success_frame"):
            self.success_frame.setVisible(False)
        self._last_completed_task = None

    def _reset_completed_state(self) -> None:
        """Hides success banner and resets state for a new merge project."""
        self._dismiss_success_banner()
        self._active_merge_task_id = None

    def _adjust_toolbar_widths(self) -> None:
        """Dynamically calculates and sets safe minimum widths based on font metrics to prevent label clipping."""
        toolbar_buttons = (
            self.btn_add_files,
            self.btn_add_folder,
            self.btn_move_top,
            self.btn_move_up,
            self.btn_move_down,
            self.btn_move_bottom,
            self.btn_remove,
            self.btn_clear,
        )
        for btn in toolbar_buttons:
            fm = btn.fontMetrics()
            btn.setMinimumWidth(fm.horizontalAdvance(btn.text().replace("&", "")) + 32)
        if hasattr(self, "combo_sort"):
            self.combo_sort.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            fm = self.combo_sort.fontMetrics()
            max_item_w = 0
            for idx in range(self.combo_sort.count()):
                max_item_w = max(max_item_w, fm.horizontalAdvance(self.combo_sort.itemText(idx)))
            self.combo_sort.setMinimumWidth(max(210, max_item_w + 32))

    def set_files(self, file_paths: list[Path]) -> None:
        self._reset_completed_state()
        self._files = [Path(p) for p in file_paths]
        # Probing runs on a worker thread; the table, compatibility check and buttons are
        # refreshed again from _on_async_probe_finished (probe_finished is emitted then).
        uncached = [p for p in self._files if p not in self._metadata_cache]
        if uncached:
            self._start_async_probe(uncached)
        self._refresh_table_ui()
        self._check_compatibility()
        self._update_preview()
        self._update_ui_state()

    def add_files(self, file_paths: list[Path]) -> None:
        self._reset_completed_state()
        new_paths = [Path(p) for p in file_paths]
        self._files.extend(new_paths)
        uncached = [p for p in new_paths if p not in self._metadata_cache and p not in self._probing_paths]
        if uncached:
            self._start_async_probe(uncached)
        sort_mode = self.combo_sort.currentData() if hasattr(self, "combo_sort") else "manual"
        if sort_mode != "manual":
            self._on_sort_changed()
        else:
            self._refresh_table_ui()
            self._check_compatibility()
            self._update_preview()
            self._update_ui_state()

    def _media_file_filter(self) -> str:
        return media_file_dialog_filter(self.tr("Audio and Video Files"), self.tr("All Files"))

    def _on_add_files_clicked(self) -> None:
        self._reset_completed_state()
        filter_str = self._media_file_filter()
        selected, _ = QFileDialog.getOpenFileNames(self, self.tr("Add Files..."), "", filter_str)
        self._add_chosen_files(selected)

    def _add_chosen_files(self, selected: list[str]) -> None:
        """Files chosen in the dialog: in name order, as a dialog gives its selection in its own order."""
        if selected:
            self.add_files(in_name_order(selected))

    def _on_add_folder_clicked(self) -> None:
        self._reset_completed_state()
        folder = QFileDialog.getExistingDirectory(self, self.tr("Add Folder..."))
        if folder:
            skipped: list[str] = []
            subfolders: list[str] = []
            media_files = self._scan_folder_for_media(Path(folder), skipped, subfolders)
            if media_files:
                self.add_files(media_files)
                self._tell_what_was_left_out(skipped, subfolders)
            else:
                QMessageBox.information(
                    self, self.tr("Information"), self.tr("No supported media files found in selected folder.")
                )

    def _on_move_top_clicked(self) -> None:
        self._reset_completed_state()
        selected_rows = sorted({idx.row() for idx in self.table_files.selectedIndexes()})
        if not selected_rows:
            row = self.table_files.currentRow()
            if row >= 0:
                selected_rows = [row]
        if selected_rows and len(self._files) > 1:
            selected_items = [self._files[r] for r in selected_rows if 0 <= r < len(self._files)]
            unselected_items = [self._files[r] for r in range(len(self._files)) if r not in selected_rows]
            self._files = selected_items + unselected_items
            manual_idx = self.combo_sort.findData("manual")
            if manual_idx >= 0:
                self.combo_sort.blockSignals(True)
                self.combo_sort.setCurrentIndex(manual_idx)
                self.combo_sort.blockSignals(False)
            self._refresh_table()
            self.table_files.clearSelection()
            for r in range(len(selected_items)):
                self.table_files.selectRow(r)
            self._update_preview()
            self._update_ui_state()

    def _on_move_up_clicked(self) -> None:
        self._reset_completed_state()
        row = self.table_files.currentRow()
        if row < 0:
            sel = [idx.row() for idx in self.table_files.selectedIndexes()]
            if sel:
                row = sel[0]
        if row > 0 and row < len(self._files):
            self._files[row - 1], self._files[row] = self._files[row], self._files[row - 1]
            manual_idx = self.combo_sort.findData("manual")
            if manual_idx >= 0:
                self.combo_sort.blockSignals(True)
                self.combo_sort.setCurrentIndex(manual_idx)
                self.combo_sort.blockSignals(False)
            self._refresh_table()
            self.table_files.selectRow(row - 1)
            self._update_preview()

    def _on_move_down_clicked(self) -> None:
        self._reset_completed_state()
        row = self.table_files.currentRow()
        if row < 0:
            sel = [idx.row() for idx in self.table_files.selectedIndexes()]
            if sel:
                row = sel[0]
        if row >= 0 and row < len(self._files) - 1:
            self._files[row], self._files[row + 1] = self._files[row + 1], self._files[row]
            manual_idx = self.combo_sort.findData("manual")
            if manual_idx >= 0:
                self.combo_sort.blockSignals(True)
                self.combo_sort.setCurrentIndex(manual_idx)
                self.combo_sort.blockSignals(False)
            self._refresh_table()
            self.table_files.selectRow(row + 1)
            self._update_preview()

    def _on_move_bottom_clicked(self) -> None:
        self._reset_completed_state()
        selected_rows = sorted({idx.row() for idx in self.table_files.selectedIndexes()})
        if not selected_rows:
            row = self.table_files.currentRow()
            if row >= 0:
                selected_rows = [row]
        if selected_rows and len(self._files) > 1:
            selected_items = [self._files[r] for r in selected_rows if 0 <= r < len(self._files)]
            unselected_items = [self._files[r] for r in range(len(self._files)) if r not in selected_rows]
            self._files = unselected_items + selected_items
            manual_idx = self.combo_sort.findData("manual")
            if manual_idx >= 0:
                self.combo_sort.blockSignals(True)
                self.combo_sort.setCurrentIndex(manual_idx)
                self.combo_sort.blockSignals(False)
            self._refresh_table()
            self.table_files.clearSelection()
            start_r = len(unselected_items)
            for r in range(start_r, len(self._files)):
                self.table_files.selectRow(r)
            self._update_preview()
            self._update_ui_state()

    def _on_remove_clicked(self) -> None:
        self._reset_completed_state()
        selected_rows = sorted(
            {idx.row() for idx in self.table_files.selectedIndexes()},
            reverse=True,
        )
        if selected_rows:
            for row in selected_rows:
                if 0 <= row < len(self._files):
                    del self._files[row]
        else:
            row = self.table_files.currentRow()
            if 0 <= row < len(self._files):
                del self._files[row]
        self._refresh_table()
        self._check_compatibility()
        self._update_preview()
        self._update_ui_state()

    def _on_clear_clicked(self) -> None:
        if not self._files:
            return
        res = QMessageBox.question(
            self,
            self.tr("Warning"),
            self.tr("Are you sure you want to clear the file list?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if res == QMessageBox.StandardButton.Yes:
            self._reset_completed_state()
            self._files.clear()
            self._refresh_table()
            self._check_compatibility()
            self._update_preview()
            self._update_ui_state()

    def _on_table_item_double_clicked(self, item: QTableWidgetItem) -> None:
        row = item.row()
        if 0 <= row < len(self._files):
            path = self._files[row]
            logger.info("[MergeView] Table item double-clicked: %s", path)
            try:
                open_file_with_default_app(path)
            except Exception as e:
                logger.error("[MergeView] Failed opening file on double-click %s: %s", path, e)
                QMessageBox.warning(self, self.tr("Warning"), f"{self.tr('Could not open file:')}\n{path}")

    def _show_table_context_menu(self, pos: QPoint) -> None:
        row = self.table_files.rowAt(pos.y())
        if row < 0 or row >= len(self._files):
            return
        self.table_files.selectRow(row)
        file_path = self._files[row]
        menu = QMenu(self)

        act_open = menu.addAction(self.tr("Open / Play File"))
        act_reveal = menu.addAction(self.tr("Open File Location"))
        act_add_more = menu.addAction(self.tr("Add More Files from This Folder..."))
        act_copy_path = menu.addAction(self.tr("Copy File Path"))
        menu.addSeparator()
        act_remove = menu.addAction(self.tr("Remove Selected"))

        chosen = menu.exec(self.table_files.viewport().mapToGlobal(pos))
        if not chosen:
            return

        if chosen == act_open:
            try:
                open_file_with_default_app(file_path)
            except Exception as e:
                logger.error("[MergeView] Failed opening file %s: %s", file_path, e)
                QMessageBox.warning(self, self.tr("Warning"), f"{self.tr('Could not open file:')}\n{file_path}")
        elif chosen == act_reveal:
            try:
                show_in_file_manager(file_path)
            except Exception as e:
                logger.error("[MergeView] Failed opening file manager for %s: %s", file_path, e)
                QMessageBox.warning(self, self.tr("Warning"), f"{self.tr('Could not open file manager:')}\n{file_path}")
        elif chosen == act_add_more:
            filter_str = self._media_file_filter()
            selected, _ = QFileDialog.getOpenFileNames(self, self.tr("Add Files..."), str(file_path.parent), filter_str)
            self._add_chosen_files(selected)
        elif chosen == act_copy_path:
            QApplication.clipboard().setText(str(file_path))
        elif chosen == act_remove:
            self._on_remove_clicked()

    def _on_sort_changed(self) -> None:
        self._reset_completed_state()
        mode = self.combo_sort.currentData()
        if mode == "date":
            self._files.sort(key=lambda p: extract_datetime_from_filename(p))
        elif mode == "mtime":
            def get_mtime(p: Path) -> float:
                try:
                    return p.stat().st_mtime
                except OSError:
                    return 0.0
            self._files.sort(key=get_mtime)
        elif mode == "alpha":
            self._files.sort(key=lambda p: natural_key(p.name))
        self._refresh_table()
        self._check_compatibility()
        self._update_preview()
        self._update_ui_state()

    def _on_template_changed(self) -> None:
        self._reset_completed_state()
        is_custom = self.combo_template.currentData() == "custom"
        self.txt_custom_name.setVisible(is_custom)
        self._update_preview()

    def _on_target_format_changed(self) -> None:
        self._reset_completed_state()
        self._check_compatibility()
        self._update_preview()
        self._update_ui_state()

    def _on_browse_output_dir_clicked(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, self.tr("Output Folder:"), self.txt_output_dir.text())
        if chosen:
            self.txt_output_dir.setText(chosen)

    def _on_open_output_dir_clicked(self) -> None:
        out_dir = Path(self.txt_output_dir.text()) if self.txt_output_dir.text() else (
            self._files[0].parent if self._files else Path.home()
        )
        logger.info("[MergeView] 'Open Output Folder' clicked. Target: %s", out_dir)
        if quick_exists(out_dir, if_unknown=False):
            try:
                show_in_file_manager(out_dir)
                logger.info("[MergeView] Successfully opened folder in file manager: %s", out_dir)
            except Exception as e:
                logger.error("[MergeView] Failed opening folder %s: %s", out_dir, e)
                warn_could_not_open(self, out_dir, e, is_folder=True)
        else:
            logger.warning("[MergeView] Target folder does not exist: %s", out_dir)
            QMessageBox.warning(self, self.tr("Warning"), f"{self.tr('Folder does not exist:')}\n{out_dir}")

    def _on_show_result_clicked(self) -> None:
        """Opens the folder of the result with the result selected; without it, the output folder."""
        result = self._last_output_path
        if result is None or not quick_exists(result, if_unknown=False):
            self._on_open_output_dir_clicked()
            return
        try:
            show_in_file_manager(result)
        except OPEN_ERRORS as e:
            logger.error("[MergeView] Failed opening folder of %s: %s", result, e)
            warn_could_not_open(self, result, e, is_folder=True)

    def _on_open_output_file_clicked(self) -> None:
        logger.info("[MergeView] 'Open Output File' clicked. Target: %s", self._last_output_path)
        if self._last_output_path and quick_exists(self._last_output_path, if_unknown=False):
            try:
                open_file_with_default_app(self._last_output_path)
                logger.info("[MergeView] Successfully opened file with default app: %s", self._last_output_path)
            except Exception as e:
                logger.error("[MergeView] Failed opening file %s: %s", self._last_output_path, e)
                warn_could_not_open(self, self._last_output_path, e)
        else:
            logger.warning("[MergeView] Target file does not exist: %s", self._last_output_path)
            p_str = str(self._last_output_path) if self._last_output_path else ""
            QMessageBox.warning(self, self.tr("Warning"), f"{self.tr('File does not exist:')}\n{p_str}")

    def _on_send_to_cut_clicked(self) -> None:
        if self._last_output_path and quick_exists(self._last_output_path, if_unknown=False):
            self.send_to_cut_requested.emit(self._last_output_path)

    def _start_async_probe(self, uncached: list[Path]) -> None:
        """Dispatches metadata probing to a worker thread and returns immediately."""
        to_probe = [p for p in uncached if p not in self._metadata_cache and p not in self._probing_paths]
        if not to_probe:
            return
        for p in to_probe:
            self._probing_paths.add(p)

        ffmpeg_bin = self.queue_manager.ffmpeg_executable() if self.queue_manager else "ffmpeg"

        def call() -> tuple[dict[Path, Any], dict[Path, str], dict[Path, Any]]:
            results = probe_media_files_batch_worker(to_probe)
            reasons = {p: unreadable_reason(p) for p in to_probe if results.get(p) is None}
            # A file with NaN or infinite samples is not taken: it would break the result.
            for p in to_probe:
                meta = results.get(p)
                damaged = count_damaged_samples(meta, ffmpeg_bin) if meta is not None else 0
                if damaged:
                    results[p] = None
                    reasons[p] = f"{_DAMAGED_SAMPLES_REASON}{damaged}"
            stamps = {p: file_stamp(p) for p in to_probe}
            return results, reasons, stamps

        job = AsyncJob(call, parent=self)
        job.finished.connect(partial(self._on_probe_job_finished, job))
        job.failed.connect(partial(self._on_probe_job_failed, job, tuple(to_probe)))
        self._probe_jobs.append(job)
        job.start()

    def _on_probe_job_finished(self, job: AsyncJob, probed: Any) -> None:
        self._forget_probe_job(job)
        results, reasons, stamps = probed
        for path in results:
            self._unreadable_reasons.pop(path, None)
        self._unreadable_reasons.update(reasons)
        self._metadata_stamps.update(stamps)
        self._on_async_probe_finished(results)

    def _on_probe_job_failed(self, job: AsyncJob, paths: tuple[Path, ...], error: object) -> None:
        self._forget_probe_job(job)
        self._on_async_probe_failed(paths, error)

    def _forget_probe_job(self, job: AsyncJob) -> None:
        if job in self._probe_jobs:
            self._probe_jobs.remove(job)

    def recheck_unreadable_files(self) -> None:
        """Analyses again the files that could not be read (e.g. once FFmpeg has been set up),
        and the files replaced by others under the same name since they were read."""
        if any(p not in self._metadata_cache and p not in self._probing_paths for p in self._files):
            self._refresh_table()
            self._update_ui_state()
        known = [p for p in dict.fromkeys(self._files) if p in self._metadata_cache and p in self._metadata_stamps]
        if not known:
            return
        # Looking at the files can hang on a network drive: never on the window's thread.
        job = AsyncJob(lambda: {p: file_stamp(p) for p in known}, parent=self)
        job.finished.connect(partial(self._on_stamps_checked, job))
        job.failed.connect(partial(self._on_stamp_check_failed, job))
        self._probe_jobs.append(job)
        job.start()

    def _on_stamp_check_failed(self, job: AsyncJob, error: object) -> None:
        self._forget_probe_job(job)
        logger.warning("Could not check whether the files changed: %s", error)

    def _on_stamps_checked(self, job: AsyncJob, stamps: Any) -> None:
        self._forget_probe_job(job)
        changed = [p for p, stamp in stamps.items() if self._metadata_stamps.get(p) != stamp and p in self._metadata_cache]
        if not changed:
            return
        for path in changed:
            self._metadata_cache.pop(path, None)
            self._metadata_stamps.pop(path, None)
        self._refresh_table()
        self._check_compatibility()
        self._update_ui_state()

    def _on_async_probe_failed(self, paths: tuple[Path, ...], error: object) -> None:
        """The batch probe itself crashed: mark its files as unreadable, never 'still probing'."""
        logger.error("Probing failed for %d files: %s", len(paths), error)
        self._unreadable_reasons.update({p: "damaged" for p in paths})
        self._on_async_probe_finished({p: None for p in paths})

    def _reason_text(self, path: Path) -> str:
        reason = self._unreadable_reasons.get(path, "damaged")
        if reason.startswith(_DAMAGED_SAMPLES_REASON):
            return self.tr("damaged samples (NaN, infinity or over 1000 times full scale): {0}").format(self._damaged_count(path))
        texts = {
            "missing": self.tr("does not exist"),
            "empty": self.tr("empty file"),
            "locked": self.tr("locked by another program, or no permission"),
            "damaged": self.tr("damaged, or not an audio or video file"),
            "too_long": self.tr("path longer than {0} characters, and long paths are off in Windows").format(MAX_PATH_WITHOUT_LONG_PATHS),
        }
        return texts.get(reason, texts["damaged"])

    def _damaged_count(self, path: Path) -> str:
        return self._unreadable_reasons.get(path, "").removeprefix(_DAMAGED_SAMPLES_REASON)

    def _unreadable_text(self, bad: list[Path]) -> str:
        """Which files cannot be read and why: the first three by name, then how many more.

        A file with damaged samples was read, but cannot be used: it gets its own sentence.
        """
        damaged = [p for p in bad if self._unreadable_reasons.get(p, "").startswith(_DAMAGED_SAMPLES_REASON)]
        if damaged:
            named = ", ".join(f"{p.name}: {self._damaged_count(p)}" for p in damaged[:3])
            if len(damaged) > 3:
                named += f" +{len(damaged) - 3}"
            text = self.tr(
                "Warning: damaged samples (NaN, infinity or over 1000 times full scale) in {0}. The result would have clicks or loud noise: "
                "repair the file in an audio editor, or remove it from the list."
            ).format(named)
            rest = [p for p in bad if p not in damaged]
            return f"{text} {self._unreadable_text(rest)}" if rest else text
        if len(bad) == 1:
            return self.tr("Warning: cannot read the file {0}: {1}.").format(bad[0].name, self._reason_text(bad[0]))
        named = ", ".join(f"{p.name} ({self._reason_text(p)})" for p in bad[:3])
        if len(bad) > 3:
            named += f" +{len(bad) - 3}"
        return self.tr("Warning: files that cannot be read ({0}): {1}.").format(len(bad), named)

    def _on_async_probe_finished(self, probed: Any) -> None:
        """Receives probe results from worker thread and refreshes view."""
        if isinstance(probed, dict):
            self._metadata_cache.update({p: meta for p, meta in probed.items() if meta is not None})
            for p in probed:
                self._probing_paths.discard(p)
        self._refresh_table_ui()
        self._check_compatibility()
        self._update_preview()
        self._update_ui_state()
        if not self._probing_paths:
            self.probe_finished.emit()

    @property
    def is_probing(self) -> bool:
        return bool(self._probing_paths)

    def _refresh_table(self) -> None:
        uncached = [p for p in self._files if p not in self._metadata_cache and p not in self._probing_paths]
        if uncached:
            self._start_async_probe(uncached)
        self._refresh_table_ui()

    def _refresh_table_ui(self) -> None:
        self.table_files.setUpdatesEnabled(False)
        selected_rows = {idx.row() for idx in self.table_files.selectedIndexes()}
        current_row = self.table_files.currentRow()
        try:
            if self.table_files.rowCount() != len(self._files):
                self.table_files.setRowCount(len(self._files))

            from collections import defaultdict
            path_rows: dict[Path, list[int]] = defaultdict(list)
            for row_idx, p in enumerate(self._files):
                path_rows[p].append(row_idx + 1)

            for row, path in enumerate(self._files):
                meta = self._metadata_cache.get(path)
                is_dup = len(path_rows[path]) > 1

                # 0: Index
                item_idx = QTableWidgetItem(f"{row + 1:02d}")
                item_idx.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table_files.setItem(row, 0, item_idx)

                # 1: File name
                full_path_str = f"{path.name}\n{path}"
                if meta is None and path not in self._probing_paths and path in self._unreadable_reasons:
                    full_path_str = f"{full_path_str}\n{self._reason_text(path)}"
                if is_dup:
                    other_rows = [str(r) for r in path_rows[path] if r != row + 1]
                    dup_text = (
                        self.tr("Duplicate of the file in row {0}") if len(other_rows) == 1
                        else self.tr("Duplicate of the file in rows {0}")
                    )
                    dup_tip = f"{full_path_str}\n" + dup_text.format(", ".join(other_rows))
                    name_item = QTableWidgetItem(f"⚠️ [{self.tr('Duplicate')}] {path.name}")
                    name_item.setToolTip(dup_tip)
                    name_item.setForeground(tone_color("warning"))
                else:
                    name_item = QTableWidgetItem(path.name)
                    name_item.setToolTip(full_path_str)
                self.table_files.setItem(row, 1, name_item)

                # 2: Duration
                dur_str = format_seconds_to_time(meta.duration) if meta else "-"
                self.table_files.setItem(row, 2, QTableWidgetItem(dur_str))

                # 3: Codec
                codec_str = meta.primary_audio.codec_name if (meta and meta.primary_audio) else "-"
                self.table_files.setItem(row, 3, QTableWidgetItem(codec_str))

                # 4: Sample rate
                rate_str = f"{meta.primary_audio.sample_rate} Hz" if (meta and meta.primary_audio) else "-"
                self.table_files.setItem(row, 4, QTableWidgetItem(rate_str))

                # 5: Channels
                chan_str = str(meta.primary_audio.channels) if (meta and meta.primary_audio) else "-"
                self.table_files.setItem(row, 5, QTableWidgetItem(chan_str))

                # 6: Bit Depth
                is_lossy = meta and meta.primary_audio and is_lossy_codec(meta.primary_audio.codec_name)
                if is_lossy or not (meta and meta.primary_audio and meta.primary_audio.bit_depth):
                    bd_str = "—"
                else:
                    bd_str = f"{meta.primary_audio.bit_depth}-bit"
                self.table_files.setItem(row, 6, QTableWidgetItem(bd_str))

                # 7: Size
                if meta:
                    size_mb = meta.size_bytes / (1024 * 1024)
                    size_str = f"{size_mb:.2f} MB"
                else:
                    size_str = "-"
                self.table_files.setItem(row, 7, QTableWidgetItem(size_str))

                if is_dup:
                    amber_bg = QColor(245, 158, 11, 35)
                    for col in range(8):
                        col_item = self.table_files.item(row, col)
                        if col_item:
                            col_item.setBackground(amber_bg)
                            if not col_item.toolTip():
                                col_item.setToolTip(dup_tip)
            if selected_rows:
                sel_model = self.table_files.selectionModel()
                if sel_model:
                    from PySide6.QtCore import QItemSelectionModel
                    for r in selected_rows:
                        if 0 <= r < len(self._files):
                            sel_model.select(
                                self.table_files.model().index(r, 0),
                                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                            )
                if 0 <= current_row < len(self._files):
                    self.table_files.setCurrentCell(current_row, 0)
        finally:
            self.table_files.setUpdatesEnabled(True)

    def _check_compatibility(self) -> bool:
        video_exts = {".mp4", ".mkv", ".mov", ".webm", ".avi"}
        video_files = [
            p for p in dict.fromkeys(self._files)
            if p.suffix.lower() in video_exts
            or getattr(self._metadata_cache.get(p), "video_streams", None)
        ]
        has_video = bool(video_files)

        video_prefix = ""
        if has_video:
            video_prefix = self.tr(
                "ℹ️ Video files: {0}. Only the audio track will be used (the picture is left out)."
            ).format(len(video_files)) + " "

        if len(self._files) < 2:
            # One file is nothing to merge: "Compatible" next to disabled buttons said otherwise.
            base_txt = (
                self.tr("Add at least one more file: merging needs two or more files.")
                if len(self._files) == 1
                else self.tr("No files selected")
            )
            self.lbl_compatibility.setText(f"{video_prefix}{base_txt}".strip())
            set_tone(self.lbl_compatibility, "muted")
            return False

        # Files still being read are not blamed: "incomplete" would only suggest waiting.
        if any(p in self._probing_paths for p in self._files):
            self.lbl_compatibility.setText(f"{video_prefix}{self.tr('Reading the files...')}".strip())
            set_tone(self.lbl_compatibility, "muted")
            return False
        # Each file that cannot be read is named, with the reason.
        bad = [
            p for p in dict.fromkeys(self._files)
            if (meta := self._metadata_cache.get(p)) is None or meta.size_bytes == 0 or meta.duration <= 0
        ]
        if bad:
            if any(p not in self._metadata_cache for p in bad) and not ffprobe_is_available():
                text = self.tr("FFmpeg was not found, so these files cannot be analysed. See the Settings tab.")
            else:
                text = self._unreadable_text(bad)
            self.lbl_compatibility.setText(f"{video_prefix}{text}".strip())
            set_tone(self.lbl_compatibility, "error")
            return False

        valid_metas = [self._metadata_cache[p] for p in self._files if self._metadata_cache.get(p) is not None]
        if len(valid_metas) == len(self._files):
            report = compare_merge_compatibility(valid_metas)
            target_fmt = self.combo_target_format.currentData() if hasattr(self, "combo_target_format") else "auto"
            target_ext = self._determine_target_ext()
            first_ext = self._files[0].suffix.lstrip(".").lower()
            native_audio_ext = target_ext if has_video else first_ext
            is_same_container = len({p.suffix.lower() for p in self._files}) == 1 and not has_video
            is_conversion = (target_fmt not in ("auto", None, "")) and (target_fmt.lower() != native_audio_ext)
            # The same plan decides what the merge really does (see _create_merge_task_item).
            plan = build_conversion_plan(valid_metas, target_fmt or "auto", Path(f"dummy.{target_ext}"))
            refusal = plan.too_many_channels_text(get_application_language()) or plan.unsupported_rate_text(get_application_language())
            if refusal:
                self.lbl_compatibility.setText(f"{video_prefix}{refusal}".strip())
                set_tone(self.lbl_compatibility, "error", "font-weight: bold;")
                return False
            quality_tag = self._plan_quality_tag(plan)
            joinable_by_copy = can_join_by_copy((m.primary_audio for m in valid_metas if m.primary_audio), target_ext)
            # Named by their content: an MP3 called .wav is not copied into a WAV, it is converted.
            mislabeled = [
                p.name for p, m in zip(self._files, valid_metas)
                if m.primary_audio and not extension_fits_content(p.suffix, m.primary_audio.codec_name)
            ]
            mono_note = (
                " " + self.tr("Mono in a stereo result is 3 dB quieter than in the source (FFmpeg standard).")
                if plan.has_mono_in_stereo
                else ""
            )
            if plan.silent_channel_steps:
                mono_note += " " + self.tr("The result has more channels than the source, the extra channels are silent.")
            if plan.target_codec == "libvorbis" and ogg_lfe_is_louder(plan.target_channel_layout, [m.primary_audio for m in valid_metas]):
                mono_note += " " + ogg_lfe_sentence(get_application_language())

            dup_suffix = ""
            if len(self._files) > len(set(self._files)):
                dup_suffix = f" [{self.tr('Note: list contains duplicate files')}]"
            if not all(m.audio_streams for m in valid_metas) and any(m.audio_streams for m in valid_metas):
                dup_suffix += f" [{self.tr('Files without audio are replaced by silence of their length')}]"
            if any(len(m.audio_streams) > 1 for m in valid_metas):
                dup_suffix += f" [{self.tr('Note: only the first audio track of each file is used')}]"
            wma_note = unknown_wma_note(valid_metas, get_application_language())
            if wma_note:
                dup_suffix += f" [{wma_note}]"

            if report.is_compatible and plan.is_stream_copy and is_same_container:
                if plan.reencodes_same_format:
                    compatible_text = self.tr("Compatible (FLAC is encoded again without loss, the sound stays the same)")
                elif plan.joint_silence_ms is not None:
                    # MP3 and Opus: the packets stay, but the joints are not seamless.
                    compatible_text = self.tr(
                        "Compatible (copied without re-encoding; each joint gets a short silence, up to about {0} ms)"
                    ).format(plan.joint_silence_ms)
                else:
                    compatible_text = self.tr("Compatible (Lossless concatenation supported)")
                self.lbl_compatibility.setText(f"{video_prefix}{compatible_text}{dup_suffix}".strip())
                set_tone(self.lbl_compatibility, "success", "font-weight: bold;")
                return True
            elif report.is_compatible and (is_conversion or not is_same_container or not joinable_by_copy or mislabeled):
                first_meta = valid_metas[0]
                src_codec = (
                    format_user_friendly_codec(first_meta.primary_audio.codec_name, getattr(first_meta.primary_audio, "bit_depth", None))
                    if first_meta.primary_audio else "AUDIO"
                )
                tgt_fmt_upper = format_user_friendly_codec(target_ext)
                re_encoding_label = self.tr("Re-encoding required:")
                reason = ""
                if plan.pcm_size_ratio:
                    reason = " " + self.tr("Saved as PCM WAV: no gaps at the joints, but about {0} times larger.").format(round(plan.pcm_size_ratio))
                elif plan.mp4_aac_encoded_again:
                    reason = " " + self.tr("AAC in M4A is encoded again: a copy would leave a short silence at each joint and a wrong length in the header.")
                elif mislabeled and not is_conversion:
                    names = ", ".join(mislabeled[:3]) + (", ..." if len(mislabeled) > 3 else "")
                    reason = " " + self.tr("The content of {0} is another format than the file extension says, so it is converted.").format(names)
                elif not is_conversion and is_same_container and not plan.changes_sample_values:
                    reason = " " + self.tr("These files have their own coding settings, so they are encoded again.")
                self.lbl_compatibility.setText(
                    f"{video_prefix}⚠️ {re_encoding_label} {src_codec} → {tgt_fmt_upper} ({quality_tag}){reason}{mono_note}{dup_suffix}".strip()
                )
                set_tone(self.lbl_compatibility, "warning", "font-weight: bold;")
                return True
            else:
                diff_parts: list[str] = []
                codecs = list(dict.fromkeys(m.primary_audio.codec_name for m in valid_metas if m.primary_audio and m.primary_audio.codec_name))
                if len(codecs) > 1:
                    diff_parts.append(f"{self.tr('codec')}: {', '.join(codecs)}")
                rates = list(dict.fromkeys(str(m.primary_audio.sample_rate) for m in valid_metas if m.primary_audio and m.primary_audio.sample_rate))
                if len(rates) > 1:
                    diff_parts.append(f"{self.tr('sample rate')}: {', '.join(rates)} Hz")
                channels = list(dict.fromkeys(str(m.primary_audio.channels) for m in valid_metas if m.primary_audio and m.primary_audio.channels))
                if len(channels) > 1:
                    diff_parts.append(f"{self.tr('channels')}: {', '.join(channels)}")
                layouts = list(dict.fromkeys(m.primary_audio.channel_layout for m in valid_metas if m.primary_audio and m.primary_audio.channel_layout))
                if len(channels) <= 1 and len(layouts) > 1:
                    diff_parts.append(f"{self.tr('channel layout')}: {', '.join(layouts)}")
                depths = list(dict.fromkeys(str(m.primary_audio.bit_depth) for m in valid_metas if m.primary_audio and m.primary_audio.bit_depth))
                if len(depths) > 1:
                    diff_parts.append(f"{self.tr('bit depth')}: {', '.join(depths)}")
                exts = list(dict.fromkeys(p.suffix.lstrip(".").lower() for p in self._files))
                if len(exts) > 1:
                    diff_parts.append(f"{self.tr('containers')}: {', '.join(exts)}")
                diff_parts.extend(self._differences_beyond_first_track(valid_metas, report))

                diff_msg = "; ".join(diff_parts) if diff_parts else self.tr("different stream parameters")
                self.lbl_compatibility.setText(
                    f"{video_prefix}⚠️ {self.tr('Different stream parameters')} ({diff_msg}) — {self.tr('merging requires conversion to selected target format')} ({quality_tag}).{mono_note}{dup_suffix}".strip()
                )
                set_tone(self.lbl_compatibility, "warning", "font-weight: bold;")
                return True
        else:
            self.lbl_compatibility.setText(f"{video_prefix}{self.tr('Warning: Metadata probing incomplete for one or more files')}".strip())
            set_tone(self.lbl_compatibility, "error")
            return False

    def _plan_quality_tag(self, plan: ConversionPlan) -> str:
        """One word about what a conversion does to the sound."""
        if plan.has_lossy_operations:
            return self.tr("lossy") if plan.vorbis_quality is None else f"{self.tr('lossy')}, q{plan.vorbis_quality}"
        if plan.changes_sample_values:
            return self.tr("not bit-exact")
        return self.tr("lossless")

    def _determine_target_ext(self) -> str:
        if hasattr(self, "combo_target_format"):
            fmt = self.combo_target_format.currentData()
            if fmt not in ("auto", None, ""):
                return str(fmt).lower()
        if not self._files:
            return "wav"

        video_exts = {".mp4", ".mkv", ".mov", ".webm", ".avi"}
        first_path = self._files[0]
        first_ext = first_path.suffix.lower()

        has_video_input = any(p.suffix.lower() in video_exts for p in self._files)
        if not has_video_input:
            for p in self._files:
                m = self._metadata_cache.get(p)
                if m and getattr(m, "video_streams", None):
                    has_video_input = True
                    break

        if has_video_input or first_ext in video_exts:
            # The result is always audio only, never a video container (.mp4, .mkv, .mov, ...):
            # the audio container follows the codec of the first file.
            first_meta = self._metadata_cache.get(first_path)
            codec = (
                first_meta.primary_audio.codec_name.lower()
                if first_meta and first_meta.primary_audio and first_meta.primary_audio.codec_name
                else ""
            )
            if codec == "aac":
                return "m4a"
            elif codec in ("opus",):
                return "opus"
            elif codec in ("vorbis",):
                return "ogg"
            elif codec in ("flac",):
                return "flac"
            elif "pcm" in codec:
                return "wav"
            elif codec in ("mp3",):
                return "mp3"
            elif first_ext in (".mp4", ".mov"):
                return "m4a"
            elif first_ext in (".mkv", ".webm"):
                return "opus"
            return "m4a"

        ext = first_path.suffix.lstrip(".").lower()
        return ext if ext else "wav"

    def _update_preview(self) -> None:
        target_ext = self._determine_target_ext()
        if hasattr(self, "lbl_target_format"):
            self.lbl_target_format.setText(target_ext.upper())

        template_key = self.combo_template.currentData()
        if template_key == "custom":
            custom_val = self.txt_custom_name.text().strip() or "fragment"
            filename = ensure_media_extension(custom_val, target_ext)
        else:
            filename = propose_merged_filename(template_key, self._files, target_ext)

        self.lbl_preview.setText(filename)
        folder = self.txt_output_dir.text().strip()
        self.lbl_preview.setToolTip(str(Path(folder) / filename) if folder else filename)

    def _is_merge_running(self) -> bool:
        """Returns True while the tracked merge task is genuinely queued or executing.

        The view no longer decides "busy" from the mere presence of a stored id: a task
        that already failed synchronously (e.g. ffmpeg missing, unreadable input) leaves
        its id behind for diagnostics while the queue is idle and the UI must unlock.
        An id the queue manager no longer knows (removed by "Clear finished" / "Clear
        all" in the Queue tab) is not running: it can never finish, so treating it as
        busy would lock the view until restart.
        """
        return self.queue_manager.is_task_active(self._active_merge_task_id)

    def _update_ui_state(self) -> None:
        is_task_running = self._is_merge_running()
        has_files = len(self._files) >= 1

        self.btn_add_files.setEnabled(not is_task_running)
        self.btn_add_folder.setEnabled(not is_task_running)
        self.combo_sort.setEnabled(not is_task_running)

        can_modify = has_files and not is_task_running
        self.btn_clear.setEnabled(can_modify)
        self.btn_remove.setEnabled(can_modify)
        self.btn_move_top.setEnabled(can_modify)
        self.btn_move_up.setEnabled(can_modify)
        self.btn_move_down.setEnabled(can_modify)
        self.btn_move_bottom.setEnabled(can_modify)

        is_compat = self._check_compatibility()
        can_merge = len(self._files) >= 2 and is_compat and not is_task_running

        self.btn_add_to_queue.setEnabled(can_merge)
        self.btn_merge_now.setEnabled(can_merge)

        # Set default output dir if empty
        if not self.txt_output_dir.text() and self._files:
            self.txt_output_dir.setText(str(self._files[0].parent))

    def _confirm_conversion_plan(self, plan: ConversionPlan) -> bool:
        """Shows the conversion plan; True when the user goes on with it.

        A plain copy needs no confirmation.  A lossless plan is not shown again once the user
        ticked "do not show" (kept in the settings in workspace.json; the Settings tab turns it on again).
        """
        if plan.is_stream_copy:
            return True
        lossless = not plan.has_lossy_operations and not plan.changes_sample_values
        if lossless and self._settings.suppress_lossless_plan_dialog:
            return True

        dialog = ConversionPlanDialog(self, plan=plan)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            if dialog.is_do_not_show_checked():
                self._settings.suppress_lossless_plan_dialog = True
                self.lossless_plan_hidden.emit()
            return True
        finally:
            dialog.deleteLater()

    def _plan_is_confirmed(self) -> bool:
        """Builds the conversion plan of the list and asks about it; True also when not every file was read."""
        valid_metas = [self._metadata_cache[p] for p in self._files if self._metadata_cache.get(p) is not None]
        if len(valid_metas) != len(self._files):
            return True
        target_fmt = self.combo_target_format.currentData() or "auto"
        plan = build_conversion_plan(valid_metas, target_fmt, Path("dummy." + self._determine_target_ext()))
        return self._confirm_conversion_plan(plan)

    def _planned_file_name(self) -> str:
        """The name the result gets (before a "_2" for a taken name)."""
        target_ext = self._determine_target_ext()
        template_key = self.combo_template.currentData()
        if template_key == "custom":
            custom_val = self.txt_custom_name.text().strip() or "fragment"
            return ensure_media_extension(custom_val, target_ext)
        return propose_merged_filename(template_key, self._files, target_ext)

    def _planned_output_folder(self) -> Path:
        """The folder of the result: the field, or the folder of the first file when it is empty."""
        folder_text = self.txt_output_dir.text().strip()
        return quick_resolve(folder_text) if folder_text else quick_resolve(self._files[0].parent)

    def _create_merge_task_item(self) -> TaskItem:
        raw_filename = self._planned_file_name()

        final_output = resolve_collision_path(self._planned_output_folder() / raw_filename)

        valid_metas = [self._metadata_cache[p] for p in self._files if self._metadata_cache.get(p) is not None]
        report = compare_merge_compatibility(valid_metas) if len(valid_metas) == len(self._files) else None
        target_fmt = self.combo_target_format.currentData()
        is_mixed = len({p.suffix.lower() for p in self._files}) > 1
        needs_filter = is_mixed or (report is not None and not report.is_compatible)

        plan = None
        plan_desc = None
        if len(valid_metas) == len(self._files):
            plan = build_conversion_plan(valid_metas, target_fmt or "auto", final_output)
            plan_desc = plan.get_detailed_description(language=get_application_language())
            if not plan.is_stream_copy:
                needs_filter = True

        merge_cfg = MergeTaskConfig(
            input_paths=tuple(self._files),
            output_path=final_output,
            reencode_flac=True,
            target_format=target_fmt or "auto",
            use_filter_complex=needs_filter,
            conversion_plan_text=plan_desc,
        )

        return TaskItem(
            task_id="",  # Auto-generated by QueueManager
            task_type=TaskType.MERGE,
            source_description=f"[{len(self._files)}]",
            target_description=final_output.name,
            output_path=final_output,
            merge_config=merge_cfg,
            conversion_plan_text=plan_desc,
        )

    def _output_folder_is_usable(self) -> bool:
        """Says what is wrong with the folder field or the name; an empty field means the folder of the first file."""
        self._announced_status = ""  # a new attempt: its error is told again, even the same one
        problem = output_folder_problem(self.txt_output_dir.text(), self.tr) or output_name_problem(self._planned_file_name(), self.tr)
        if problem is None:
            problem = path_length_problem(self._files, [self._planned_output_folder() / self._planned_file_name()], self.tr)
        if problem is None:
            return True
        self._show_merge_error(problem)
        return False

    def _on_add_to_queue_clicked(self) -> None:
        if not self.btn_add_to_queue.isEnabled() or not self._output_folder_is_usable():
            return
        if not self._plan_is_confirmed():
            return
        task = self._create_merge_task_item()
        self.queue_manager.add_task(task, run_now=False)
        QMessageBox.information(
            self,
            self.tr("Information"),
            self.tr("Added task to queue: {0}").format(task.target_description),
        )

    def _on_cancel_clicked(self) -> None:
        # Cancel *this view's* merge (running or still waiting), never whatever task the
        # queue happens to run right now.
        if self._active_merge_task_id:
            self.queue_manager.cancel_task(self._active_merge_task_id)
        self._active_merge_task_id = None
        self.progress_bar.setVisible(False)
        self.lbl_status.setVisible(False)
        self._forget_error_details()
        self.btn_cancel.setVisible(False)
        self._update_ui_state()

    def _on_merge_now_clicked(self) -> None:
        if not self.btn_merge_now.isEnabled() or not self._output_folder_is_usable():
            return
        if not self._plan_is_confirmed():
            return
        task = self._create_merge_task_item()

        # Order matters: enqueue first, remember the id, and only then start the queue.
        # QueueManager reports a start-up failure synchronously from inside
        # start_queue(); the id must already be known so the error handler can match
        # the task and unlock the controls instead of swallowing the message.
        task_id = self.queue_manager.add_task(task, run_now=False)
        self._active_merge_task_id = task_id
        self._last_output_path = task.merge_config.output_path if task.merge_config else None

        self.widget_success.setVisible(False)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p% — " + self.tr("Merging in progress..."))
        self.progress_bar.setVisible(True)
        set_tone(self.lbl_status, "muted", "font-weight: normal;")
        self.lbl_status.setText(self.tr("Merging in progress..."))
        self.lbl_status.setVisible(True)
        self._forget_error_details()
        self.btn_cancel.setVisible(True)
        self.btn_cancel.setEnabled(True)
        self._update_ui_state()

        # Runs only this merge; other tasks the user merely queued stay waiting.
        self.queue_manager.run_tasks_now([task_id])

    def _on_queue_progress(self, task_id: str, progress: float) -> None:
        if task_id == self._active_merge_task_id:
            pct = int(progress * 100)
            self.progress_bar.setValue(pct)

    def _differences_beyond_first_track(self, metas: list[MediaMetadata], report) -> list[str]:
        """What else the files differ in: the number of tracks, a further track, the picture.

        Any of these makes the merge convert (the files cannot be copied together), and the
        first audio track alone does not show it: an M4A with two tracks next to a plain M4A.
        """
        def listed(values) -> str:
            return ", ".join(dict.fromkeys(str(v) for v in values if v not in (None, "")))

        def fps(value) -> str:
            return f"{value:.3f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)

        audio_fields = {
            "codec_name": (self.tr("codec"), "", lambda a: a.codec_name),
            "sample_rate": (self.tr("sample rate"), " Hz", lambda a: a.sample_rate),
            "channels": (self.tr("channels"), "", lambda a: a.channels),
            "channel_layout": (self.tr("channel layout"), "", lambda a: a.channel_layout),
            "bit_depth": (self.tr("bit depth"), "", lambda a: a.bit_depth),
        }
        video_fields = {
            "codec_name": (self.tr("video codec"), "", lambda v: v.codec_name),
            "resolution": (self.tr("resolution"), "", lambda v: f"{v.width}x{v.height}"),
            "fps": (self.tr("frame rate"), " " + self.tr("fps"), lambda v: fps(v.fps)),
            "pix_fmt": (self.tr("pixel format"), "", lambda v: v.pix_fmt),
        }
        parts: list[str] = []
        for name in dict.fromkeys(d.field_name for d in report.differences):
            if name == "audio_stream_count":
                parts.append(f"{self.tr('audio tracks')}: {listed(len(m.audio_streams) for m in metas)}")
            elif name == "video_stream_count":
                parts.append(f"{self.tr('video tracks')}: {listed(len(m.video_streams) for m in metas)}")
            elif name.startswith("audio["):
                index, field = int(name[6:name.index("]")]), name.split(".", 1)[1]
                if field in audio_fields:
                    label, unit, get = audio_fields[field]
                    values = listed(get(m.audio_streams[index]) for m in metas if len(m.audio_streams) > index)
                    parts.append(f"{self.tr('audio track {0}').format(index + 1)}, {label}: {values}{unit}")
            else:
                index = int(name[6:name.index("]")]) if name.startswith("video[") else 0
                field = name.split(".", 1)[1] if "." in name else name.removeprefix("video_")
                if field == "codec":
                    field = "codec_name"
                if field in video_fields:
                    label, unit, get = video_fields[field]
                    values = listed(get(m.video_streams[index]) for m in metas if len(m.video_streams) > index)
                    track = f"{self.tr('video track {0}').format(index + 1)}, " if index else ""
                    parts.append(f"{track}{label}: {values}{unit}")
        return parts

    def _format_verification_level(self, raw_ver: str | None) -> str:
        """Translates and formats backend verification_level string into current UI language."""
        return format_verification_badge(raw_ver, self.tr)

    def _remember_error_details(self, details: str, summary: str) -> None:
        """Keeps the details of this failure; the button appears when there is more to read."""
        self._error_details = f"{self._error_details}\n\n---\n\n{details}" if self._error_details else details
        self.btn_error_details.setVisible(self._error_details.strip() != summary)

    def _forget_error_details(self) -> None:
        self._error_details = ""
        self.btn_error_details.setVisible(False)

    def _on_error_details_clicked(self) -> None:
        show_error_details(self._error_details, parent=self)

    def _show_merge_error(self, error_message: str, stderr_log: str | None = None) -> None:
        """Displays a failed merge: one sentence in the status label, the rest behind a button."""
        summary = error_summary(error_message)
        prefix = "" if any(summary.lower().startswith(p) for p in ("błąd", "error", "validation")) else f"[{self.tr('Error')}] "
        self.lbl_status.setText(f"{prefix}{summary}")
        set_tone(self.lbl_status, "error", "font-weight: bold;")
        self.lbl_status.setVisible(True)
        # A failed task reports its error and then its end with the same sentence: told once.
        if self.lbl_status.text() != self._announced_status:
            announce(self.lbl_status, self.lbl_status.text(), urgent=True)
            self._announced_status = self.lbl_status.text()
        self._error_details = ""
        self._remember_error_details(error_details(error_message, stderr_log), summary)

    def _on_queue_task_finished(self, task: TaskItem) -> None:
        if task.task_id != self._active_merge_task_id:
            return

        self.progress_bar.setVisible(False)
        self.btn_cancel.setVisible(False)

        if task.status == TaskStatus.FAILED:
            # The id is kept for diagnostics, but the queue is idle: unlock the UI and
            # keep the failure text visible (never announce "Merging in progress...").
            self._show_merge_error(task.error_message or self.tr("Merge failed"), task.stderr_log)
            self._update_ui_state()
            return

        self._active_merge_task_id = None
        self._update_ui_state()
        self._forget_error_details()

        if task.status == TaskStatus.COMPLETED:
            self.lbl_status.setVisible(False)
            self._last_output_path = task.output_path
            self._last_completed_task = task
            ver_formatted = self._format_verification_level(task.verification_level)
            ver_suffix = f" {ver_formatted}" if ver_formatted else ""
            self.lbl_success_message.setText(
                f"{self.tr('Merge completed successfully!')} ({task.output_path.name if task.output_path else ''}){ver_suffix}"
            )
            self.widget_success.setVisible(True)
            announce(self.lbl_success_message, self.lbl_success_message.text())
        else:
            self.lbl_status.setVisible(False)

    def _on_queue_task_error(self, task_id: str, error_message: str) -> None:
        if task_id != self._active_merge_task_id:
            return
        task = self.queue_manager.get_task(task_id)
        self._show_merge_error(error_message, task.stderr_log if task else None)
        logger.error("Merge task %s failed: %s", task_id, error_message)




    def changeEvent(self, event: QEvent) -> None:
        """Handles live language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Refreshes all texts dynamically."""
        self.group_files.setTitle(self.tr("Files to Merge"))
        self.table_files.setAccessibleName(self.tr("List of files to merge"))
        self.btn_dismiss_success.setAccessibleName(self.tr("Dismiss notification"))
        self.btn_add_files.setToolTip(self.tr("Keyboard shortcut: {0}").format("Ctrl+O"))
        self.btn_merge_now.setToolTip(self.tr("Keyboard shortcut: {0}").format("Ctrl+Enter"))
        self.btn_add_files.setText(self.tr("Add Files..."))
        self.btn_add_folder.setText(self.tr("Add Folder..."))
        self.btn_move_top.setText(self.tr("Move to Top"))
        self.btn_move_up.setText(self.tr("Move Up"))
        self.btn_move_down.setText(self.tr("Move Down"))
        self.btn_move_bottom.setText(self.tr("Move to Bottom"))
        self.btn_remove.setText(self.tr("Remove"))
        self.btn_clear.setText(self.tr("&Clear All"))

        self.btn_dismiss_success.setToolTip(self.tr("Dismiss notification"))
        self.lbl_sort_by.setText(self.tr("Sort By:"))
        self.combo_sort.blockSignals(True)
        self.combo_sort.setItemText(0, self.tr("Manual / Drop Order"))
        self.combo_sort.setItemText(1, self.tr("Date in Filename (Chronological)"))
        self.combo_sort.setItemText(2, self.tr("File Modification Time (mtime)"))
        self.combo_sort.setItemText(3, self.tr("Alphabetical"))
        self.combo_sort.blockSignals(False)

        headers = [
            self.tr("#"),
            self.tr("File Name"),
            self.tr("Duration"),
            self.tr("Codec"),
            self.tr("Sample Rate"),
            self.tr("Channels"),
            self.tr("Bit Depth"),
            self.tr("Size"),
        ]
        self.table_files.setHorizontalHeaderLabels(headers)
        fit_columns(self.table_files)

        self.lbl_compat_title.setText(self.tr("Stream Compatibility:"))
        self.group_output.setTitle(self.tr("Output Settings"))
        self.lbl_template.setText(self.tr("Output Naming Template:"))
        self.combo_template.blockSignals(True)
        self.combo_template.setItemText(0, self.tr("Date Range ({first_date_dmy}-{last_date_dmy})"))
        self.combo_template.setItemText(1, self.tr("First File ({first_stem}_merged)"))
        self.combo_template.setItemText(2, self.tr("Folder Name ({folder_name}_{today})"))
        self.combo_template.setItemText(3, self.tr("Custom Name"))
        self.combo_template.blockSignals(False)
        self.lbl_preview_title.setText(self.tr("Live Preview:"))
        self.txt_custom_name.setAccessibleName(self.tr("Custom Merged Filename"))
        self.txt_custom_name.setPlaceholderText(self.tr("Enter custom name without extension"))
        self.lbl_target_format_title.setText(self.tr("Target Format:"))
        self.combo_target_format.blockSignals(True)
        self.combo_target_format.setItemText(0, self.tr("Auto / Original format"))
        self.combo_target_format.setItemText(1, self.tr("FLAC (Lossless)"))
        self.combo_target_format.setItemText(2, self.tr("WAV (PCM)"))
        self.combo_target_format.setItemText(3, self.tr("MP3 (192–320 kbps)"))
        self.combo_target_format.setItemText(4, self.tr("M4A (AAC, 192 kbps or more)"))
        self.combo_target_format.setItemText(5, self.tr("OPUS (128 kbps)"))
        self.combo_target_format.blockSignals(False)
        self.lbl_output_dir.setText(self.tr("Output Folder:"))
        self.txt_output_dir.setAccessibleName(self.tr("Output Folder"))
        self.btn_browse_output_dir.setText(self.tr("Browse..."))
        self.btn_open_output_dir.setText(self.tr("Open Folder"))
        self.btn_open_output_dir_success.setText(self.tr("Open Output Folder"))
        self.btn_open_output_file.setText(self.tr("Open Output File"))
        self.btn_send_to_cut.setText(self.tr("Send to Cut View"))
        self.btn_error_details.setText(self.tr("Show Details"))

        if self._last_completed_task and self.widget_success.isVisible():
            ver_formatted = self._format_verification_level(self._last_completed_task.verification_level)
            ver_suffix = f" {ver_formatted}" if ver_formatted else ""
            fname = self._last_completed_task.output_path.name if self._last_completed_task.output_path else ""
            self.lbl_success_message.setText(
                f"{self.tr('Merge completed successfully!')} ({fname}){ver_suffix}"
            )
        else:
            self.lbl_success_message.setText(self.tr("Merge completed successfully!"))

        self.btn_add_to_queue.setText(self.tr("Add to Queue"))
        self.btn_cancel.setText(self.tr("Cancel"))
        self.btn_merge_now.setText(self.tr("Merge Now"))

        self._adjust_toolbar_widths()
        self._refresh_table()
        self._check_compatibility()
        self._update_preview()
