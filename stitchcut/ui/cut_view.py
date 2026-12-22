"""Cut and slice view tab."""

from __future__ import annotations

from functools import partial
import logging
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from stitchcut.core.audio_metadata import (
    DamagedSamplesError,
    FFprobeNotFoundError,
    count_damaged_samples,
    ffprobe_is_available,
    probe_media_file_worker,
)
from stitchcut.core.paths import quick_exists, quick_resolve
from stitchcut.core.process_utils import AsyncJob
from stitchcut.core.filename_utils import (
    KNOWN_MEDIA_EXTENSIONS,
    audio_extension_for_codec,
    effective_cut_template,
    label_for_name,
    media_file_dialog_filter,
    render_cut_filename_template,
    resolve_collision_path,
)
from stitchcut.core.models import (
    AACConfig,
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MP3Config,
    MediaMetadata,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
    extension_fits_content,
)
from stitchcut.core.time_utils import (
    END_TOKENS,
    START_TOKENS,
    format_end_of_sound,
    format_seconds_to_time,
    format_seconds_with_fraction,
    parse_time_to_seconds,
)
from stitchcut.i18n.catalog import format_file_count, get_application_language, with_visible_ampersand
from stitchcut.services.os_utils import open_file_with_default_app, show_in_file_manager
from stitchcut.services.conversion_plan import (
    channel_limit_for,
    cut_rate_problem,
    layout_with_added_channels,
    too_many_channels_sentence,
    unsupported_rate_sentence,
    low_rate_wma_file,
    low_rate_wma_sentence,
    unknown_wma_note,
    ogg_lfe_is_louder,
    ogg_lfe_sentence,
    layout_for_encoder,
)
from stitchcut.services.ffmpeg_builder import film_original_encoding, film_original_keeps_no_silence, film_silence
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.drop_down import DropDownList
from stitchcut.ui.error_display import (
    announce,
    OPEN_ERRORS,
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
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from stitchcut.ui.theme import set_tone

logger = logging.getLogger(__name__)

# Saved like this in workspace.json since the first version.
_DEFAULT_TEMPLATE = "{source}_{start}-{end}"


def _probe_cut_source(path: Path, ffmpeg_bin: str):
    """Worker thread: the source's metadata; DamagedSamplesError when it holds NaN or infinity."""
    meta = probe_media_file_worker(path)
    damaged = count_damaged_samples(meta, ffmpeg_bin) if isinstance(meta, MediaMetadata) else 0
    if damaged:
        raise DamagedSamplesError(meta.path, damaged)
    return meta




VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi"}


class CutView(QWidget):
    """Interactive slicing view supporting single range cuts and batch range list execution."""

    source_changed = Signal(Path)
    source_probe_finished = Signal()  # metadata (or probe error) applied after set_source()

    def __init__(
        self,
        queue_manager: QueueManager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.queue_manager = queue_manager
        self.setAcceptDrops(True)

        self._source_path: Path | None = None
        self._waiting_recording: Path | None = None  # see wait_for_recording
        self._source_metadata: MediaMetadata | None = None
        # The sentence for a source that was read but holds NaN or infinite samples.
        self._source_damage_text = ""
        self._active_task_ids: list[str] = []
        self._active_cut_task_id: str | None = None
        # Pasted lists that were not cut yet, by recording; kept until the program ends.
        self._unused_range_lists: dict[Path, str] = {}
        # What the program itself put in the end field: a new file replaces only that, never an
        # end the user typed or the last session left there.
        self._end_text_set_by_program = "00:01:00"
        self._last_output_path: Path | None = None
        self._source_probe_token = 0
        self._source_probe_pending = False
        self._source_probe_jobs: list[AsyncJob] = []
        self._error_details = ""

        self._init_ui()
        self._connect_signals()
        self.retranslate_ui()
        self._update_preview()
        self._update_ui_state()

    def _init_ui(self) -> None:
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)

        self.scroll_content = QWidget()
        self.layout_main = QVBoxLayout(self.scroll_content)
        self.layout_main.setContentsMargins(16, 16, 16, 16)
        self.layout_main.setSpacing(14)

        self.scroll_area.setWidget(self.scroll_content)

        # The buttons, the progress and the messages stay under the scrolled area, always on screen.
        self.bottom_bar = QWidget(self)
        self.layout_bottom = QVBoxLayout(self.bottom_bar)
        self.layout_bottom.setContentsMargins(16, 6, 16, 12)
        self.layout_bottom.setSpacing(8)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self.scroll_area, stretch=1)
        root_layout.addWidget(self.bottom_bar)

        # 1. Active Source Card
        self.group_source = QGroupBox("Active Source Media")
        self.layout_source = QVBoxLayout(self.group_source)
        self.layout_source.setSpacing(8)

        self.layout_source_header = QHBoxLayout()
        self.lbl_source_name = WrapAnywhereLabel("No media file selected. Drop a file here or browse.")
        set_tone(self.lbl_source_name, "accent", "font-size: 11pt; font-weight: bold;")
        self.lbl_source_name.setWordWrap(True)

        self.btn_choose_source = QPushButton("Choose Source File...")
        self.btn_open_source_dir = QPushButton("Open Source Folder")
        self.btn_open_source_dir.setEnabled(False)

        self.layout_source_header.addWidget(self.lbl_source_name, stretch=1)
        self.layout_source_header.addWidget(self.btn_choose_source)
        self.layout_source_header.addWidget(self.btn_open_source_dir)
        self.layout_source.addLayout(self.layout_source_header)

        self.lbl_source_meta = QLabel()
        self.lbl_source_meta.setTextFormat(Qt.TextFormat.PlainText)
        set_tone(self.lbl_source_meta, "muted", "font-size: 9pt;")
        self.lbl_source_meta.setWordWrap(True)
        self.layout_source.addWidget(self.lbl_source_meta)

        self.layout_main.addWidget(self.group_source)

        # 2. Single Slice / Range Section
        self.group_range = QGroupBox("Single Slice / Range")
        self.layout_range = QVBoxLayout(self.group_range)
        self.layout_range.setSpacing(10)

        self.layout_range_inputs = FlowLayout()
        self.lbl_start_time = QLabel("Start Time (hh:mm:ss.ms):")
        self.txt_start_time = QLineEdit("00:00:00")
        self.txt_start_time.setAccessibleName(self.tr("Start Time"))
        self.txt_start_time.setMinimumWidth(110)

        self.lbl_end_time = QLabel("End Time (hh:mm:ss.ms):")
        self.txt_end_time = QLineEdit("00:01:00")
        self.txt_end_time.setAccessibleName(self.tr("End Time"))
        self.txt_end_time.setMinimumWidth(110)

        self.chk_to_end = QCheckBox("To End of File")

        self.lbl_label = QLabel("Label / Title (optional):")
        self.txt_label = QLineEdit()
        self.txt_label.setAccessibleName(self.tr("Label / Title"))

        self.btn_paste_ranges = QPushButton("Paste Range List...")
        self.btn_paste_ranges.setProperty("secondary", True)

        self.layout_range_inputs.addWidget(labeled_field(self.lbl_start_time, self.txt_start_time))
        self.layout_range_inputs.addWidget(labeled_field(self.lbl_end_time, self.txt_end_time))
        self.layout_range_inputs.addWidget(self.chk_to_end)
        self.layout_range_inputs.addWidget(labeled_field(self.lbl_label, self.txt_label))
        self.layout_range_inputs.addWidget(self.btn_paste_ranges)
        self.layout_range.addLayout(self.layout_range_inputs)

        # Range validation label
        self.lbl_range_validation = QLabel("Range is valid")
        self.lbl_range_validation.setTextFormat(Qt.TextFormat.PlainText)
        set_tone(self.lbl_range_validation, "success", "font-weight: 500;")
        self.lbl_range_validation.setWordWrap(True)
        self.layout_range.addWidget(self.lbl_range_validation)

        self.layout_main.addWidget(self.group_range)

        # 3. Output Formats & Profiles
        self.group_formats = QGroupBox("Output Formats & Profiles")
        self.layout_formats = QVBoxLayout(self.group_formats)
        self.layout_formats.setSpacing(10)

        # Audio formats checkboxes grid (2 rows x 3 columns)
        self.lbl_audio_formats = QLabel("Audio Outputs (Extract or Convert):")
        self.layout_formats.addWidget(self.lbl_audio_formats)

        self.layout_fmt_grid = QGridLayout()
        self.layout_fmt_grid.setHorizontalSpacing(24)
        self.layout_fmt_grid.setVerticalSpacing(8)

        self.chk_fmt_original = QCheckBox("Original")
        self.chk_fmt_wav = QCheckBox("WAV")
        self.chk_fmt_flac = QCheckBox("FLAC")
        self.chk_fmt_mp3 = QCheckBox("MP3")
        self.chk_fmt_m4a = QCheckBox("M4A")
        self.chk_fmt_opus = QCheckBox("OPUS")
        self.chk_fmt_ogg = QCheckBox("OGG")

        self.chk_fmt_original.setChecked(True)

        self.layout_fmt_grid.addWidget(self.chk_fmt_original, 0, 0)
        self.layout_fmt_grid.addWidget(self.chk_fmt_wav, 0, 1)
        self.layout_fmt_grid.addWidget(self.chk_fmt_flac, 0, 2)
        self.layout_fmt_grid.addWidget(self.chk_fmt_mp3, 1, 0)
        self.layout_fmt_grid.addWidget(self.chk_fmt_m4a, 1, 1)
        self.layout_fmt_grid.addWidget(self.chk_fmt_opus, 1, 2)
        self.layout_fmt_grid.addWidget(self.chk_fmt_ogg, 2, 0)
        self.layout_formats.addLayout(self.layout_fmt_grid)

        # Profile parameters (MP3 & AAC)
        self.layout_profiles = FlowLayout()
        self.lbl_mp3_bitrate = QLabel("MP3 Bitrate:")
        self.combo_mp3_bitrate = DropDownList()
        for b in [128, 192, 256, 320]:
            self.combo_mp3_bitrate.addItem(f"{b} kbps", b)
        self.combo_mp3_bitrate.setCurrentIndex(1)  # 192

        self.chk_mp3_vbr = QCheckBox("VBR (Variable Bitrate)")

        self.lbl_mp3_channels = QLabel("MP3 Channels:")
        self.combo_mp3_channels = DropDownList()
        self.combo_mp3_channels.addItem("Original Channels", "original")
        self.combo_mp3_channels.addItem("Stereo", "stereo")
        self.combo_mp3_channels.addItem("Mono", "mono")

        self.lbl_aac_bitrate = QLabel("AAC Bitrate:")
        self.combo_aac_bitrate = DropDownList()
        for b in [96, 128, 192, 256]:
            self.combo_aac_bitrate.addItem(f"{b} kbps", b)
        self.combo_aac_bitrate.setCurrentIndex(2)  # 192

        self.layout_profiles.addWidget(labeled_field(self.lbl_mp3_bitrate, self.combo_mp3_bitrate))
        self.layout_profiles.addWidget(self.chk_mp3_vbr)
        self.layout_profiles.addWidget(labeled_field(self.lbl_mp3_channels, self.combo_mp3_channels))
        self.layout_profiles.addWidget(labeled_field(self.lbl_aac_bitrate, self.combo_aac_bitrate))
        self.layout_formats.addLayout(self.layout_profiles)

        self.layout_main.addWidget(self.group_formats)

        # 4. Template & Destination
        self.group_naming = QGroupBox("Naming & Destination")
        self.layout_naming = QVBoxLayout(self.group_naming)
        self.layout_naming.setSpacing(10)

        # Template row
        self.layout_template = FlowLayout()
        self.lbl_cut_template = QLabel("Cut Naming Template:")
        self.combo_cut_template = DropDownList()
        self.combo_cut_template.addItem("{source}_{start}-{end}_{label}", _DEFAULT_TEMPLATE)
        self.combo_cut_template.addItem("{index}_{label}_{start}-{end}", "{index}_{label}_{start}-{end}")
        self.combo_cut_template.addItem("{label}_{start}-{end}", "{label}_{start}-{end}")
        self.combo_cut_template.addItem("{source}_{idx}_{start}-{end}_{label}", "{source}_{idx}_{start}-{end}_{label}")

        self.lbl_preview_title = QLabel("Live Preview:")
        self.lbl_preview_title.setStyleSheet("font-weight: 600;")
        # One line: long names are shortened in the middle, all of them are in the tooltip.
        self.lbl_filename_preview = MiddleElidedLabel("source_00h00m00s-00h01m00s.wav")
        set_tone(self.lbl_filename_preview, "accent", "font-weight: bold;")

        self.layout_template.addWidget(labeled_field(self.lbl_cut_template, self.combo_cut_template))
        self.layout_template.addWidget(self.lbl_preview_title)
        self.layout_template.addWidget(self.lbl_filename_preview)
        self.layout_naming.addLayout(self.layout_template)

        # Destination row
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
        self.layout_naming.addLayout(self.layout_dest)

        self.layout_main.addWidget(self.group_naming)

        # 5. Bottom Actions
        self.layout_actions = QHBoxLayout()
        self.layout_actions.addStretch()

        self.btn_add_to_queue = QPushButton("Add to Queue")
        self.btn_add_to_queue.setProperty("secondary", True)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setVisible(False)

        self.btn_cut_now = QPushButton("Cut Now")
        self.btn_cut_now.setProperty("primary", True)

        self.layout_actions.addWidget(self.btn_add_to_queue)
        self.layout_actions.addWidget(self.btn_cancel)
        self.layout_actions.addWidget(self.btn_cut_now)
        self.layout_bottom.addLayout(self.layout_actions)


        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.layout_bottom.addWidget(self.progress_bar)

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
        self.layout_bottom.addLayout(self.layout_status)

        # Success banner
        self.widget_success = QFrame()
        self.success_frame = self.widget_success
        self.widget_success.setFrameShape(QFrame.Shape.StyledPanel)
        self.widget_success.setStyleSheet("background-color: #064e3b; border: 1px solid #059669; border-radius: 8px; padding: 8px 10px;")
        self.widget_success.setVisible(False)

        self.layout_success = QHBoxLayout(self.widget_success)
        self.layout_success.setContentsMargins(10, 4, 10, 4)
        self.layout_success.setSpacing(8)
        self.layout_success.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.lbl_success_message = QLabel("Cut completed successfully!")
        self.lbl_success_message.setStyleSheet("color: #a7f3d0; font-weight: bold; font-size: 10pt;")
        self.lbl_success_message.setWordWrap(True)
        self.lbl_success_message.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.layout_success.addWidget(self.lbl_success_message, stretch=1)

        self.btn_open_output_dir_success = QPushButton("Open Output Folder")
        self.btn_open_output_file = QPushButton("Open Output File")
        self.btn_open_cut_folder = self.btn_open_output_dir_success
        self.btn_open_cut_file = self.btn_open_output_file
        self.btn_open_output_dir_success.setFixedHeight(34)
        self.btn_open_output_file.setFixedHeight(34)

        self.btn_dismiss_success = QPushButton("✕")
        self.btn_dismiss_success.setToolTip(self.tr("Dismiss notification"))
        self.btn_dismiss_success.setFixedSize(34, 34)
        self.btn_dismiss_success.setStyleSheet(
            "QPushButton { background-color: #047857; border: 1px solid #059669; border-radius: 5px; color: #a7f3d0; font-weight: bold; font-size: 14px; min-height: 32px; max-height: 32px; min-width: 32px; max-width: 32px; padding: 0px; margin: 0px; } "
            "QPushButton:hover { background-color: #059669; color: #ffffff; }"
        )

        self.layout_success.addWidget(self.btn_open_output_dir_success, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.layout_success.addWidget(self.btn_open_output_file, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.layout_success.addWidget(self.btn_dismiss_success, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.layout_bottom.addWidget(self.widget_success)

    def _set_up_keyboard(self) -> None:
        """Tab goes from top to bottom; labels name their fields for screen readers (and Alt keys)."""
        order = [
            self.btn_choose_source, self.btn_open_source_dir, self.txt_start_time, self.txt_end_time, self.chk_to_end,
            self.txt_label, self.btn_paste_ranges, self.chk_fmt_original, self.chk_fmt_wav,
            self.chk_fmt_flac, self.chk_fmt_mp3, self.chk_fmt_m4a, self.chk_fmt_opus, self.chk_fmt_ogg, self.combo_mp3_bitrate,
            self.chk_mp3_vbr, self.combo_mp3_channels, self.combo_aac_bitrate, self.combo_cut_template,
            self.txt_output_dir, self.btn_browse_output_dir, self.btn_open_output_dir, self.btn_add_to_queue,
            self.btn_cancel, self.btn_cut_now, self.btn_error_details, self.btn_open_output_dir_success,
            self.btn_open_output_file, self.btn_dismiss_success,
        ]
        for first, second in zip(order, order[1:]):
            self.setTabOrder(first, second)
        self.lbl_mp3_bitrate.setBuddy(self.combo_mp3_bitrate)
        self.lbl_mp3_channels.setBuddy(self.combo_mp3_channels)
        self.lbl_aac_bitrate.setBuddy(self.combo_aac_bitrate)
        self.lbl_cut_template.setBuddy(self.combo_cut_template)
        QShortcut(QKeySequence("Ctrl+O"), self, self._on_choose_source_clicked, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence("Ctrl+Return"), self, self.btn_cut_now.click, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence("Ctrl+Enter"), self, self.btn_cut_now.click, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

    def _dismiss_success_banner(self) -> None:
        """Dismisses the green success notification banner."""
        if hasattr(self, "widget_success"):
            self.widget_success.setVisible(False)
        if hasattr(self, "success_frame"):
            self.success_frame.setVisible(False)

    def _reset_completed_state(self) -> None:
        """Hides success banner and resets state for a new cut operation."""
        self._dismiss_success_banner()
        self._active_cut_task_id = None

    def _connect_signals(self) -> None:
        self._set_up_keyboard()
        self.btn_choose_source.clicked.connect(self._on_choose_source_clicked)
        self.btn_open_source_dir.clicked.connect(self._on_open_source_dir_clicked)
        self.btn_paste_ranges.clicked.connect(self._on_paste_ranges_clicked)
        self.btn_dismiss_success.clicked.connect(self._reset_completed_state)

        self.txt_start_time.textChanged.connect(self._on_range_changed)
        self.txt_end_time.textChanged.connect(self._on_range_changed)
        self.txt_start_time.textChanged.connect(self._update_preview)
        self.txt_end_time.textChanged.connect(self._update_preview)
        self.txt_output_dir.textChanged.connect(self._update_preview)
        self.chk_to_end.toggled.connect(self._on_to_end_toggled)
        self.chk_to_end.toggled.connect(self._update_preview)
        self.txt_label.textChanged.connect(self._reset_completed_state)
        self.txt_label.textChanged.connect(self._update_preview)
        self.combo_cut_template.currentIndexChanged.connect(self._reset_completed_state)
        self.combo_cut_template.currentIndexChanged.connect(self._update_preview)

        self.btn_browse_output_dir.clicked.connect(self._on_browse_output_dir_clicked)
        self.btn_open_output_dir.clicked.connect(self._on_open_output_dir_clicked)
        self.btn_open_output_dir_success.clicked.connect(self._on_show_result_clicked)
        self.btn_open_output_file.clicked.connect(self._on_open_output_file_clicked)

        self.btn_add_to_queue.clicked.connect(self._on_add_to_queue_clicked)
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        self.btn_cut_now.clicked.connect(self._on_cut_now_clicked)

        # Format checkboxes
        for chk in [self.chk_fmt_original, self.chk_fmt_wav, self.chk_fmt_flac, self.chk_fmt_mp3, self.chk_fmt_m4a, self.chk_fmt_opus, self.chk_fmt_ogg]:
            chk.toggled.connect(self._reset_completed_state)
            chk.toggled.connect(self._update_preview)
        self.chk_fmt_original.toggled.connect(self._sync_redundant_format_choice)
        for chk in (self.chk_fmt_wav, self.chk_fmt_flac, self.chk_fmt_mp3, self.chk_fmt_m4a, self.chk_fmt_opus, self.chk_fmt_ogg):
            chk.toggled.connect(self._on_range_changed)

        # Queue manager signals
        self.queue_manager.task_progress.connect(self._on_queue_progress)
        self.queue_manager.task_finished.connect(self._on_queue_task_finished)
        self.queue_manager.task_error.connect(self._on_queue_task_error)

    # Drag and Drop
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if urls:
                path = Path(urls[0].toLocalFile())
                if path.suffix.lower() in KNOWN_MEDIA_EXTENSIONS:
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event) -> None:
        urls = event.mimeData().urls()
        if urls:
            path = Path(urls[0].toLocalFile())
            if path.suffix.lower() in KNOWN_MEDIA_EXTENSIONS and path.is_file():
                self.set_source(path)
                event.acceptProposedAction()
                if len(urls) > 1:
                    # Cutting works on one file: the others are not dropped silently.
                    self.lbl_status.setText(self.tr("Cutting works on one file at a time; this one was taken: {0}").format(path.name))
                    set_tone(self.lbl_status, "warning")
                    self.lbl_status.setVisible(True)
            else:
                event.ignore()


    def _determine_audio_ext_for_video_source(self) -> str:
        """Determines the appropriate audio container extension when cutting a video source."""
        if self._source_metadata and self._source_metadata.primary_audio:
            if self._source_metadata.format_name == "aac":
                return "aac"  # raw ADTS (no extension, or called .mp3): its packets carry headers an M4A has not
            return audio_extension_for_codec(self._source_metadata.primary_audio.codec_name)
        if self._source_path:
            ext = self._source_path.suffix.lower()
            if ext in (".mp4", ".mov"):
                return "m4a"
            elif ext in (".mkv", ".webm"):
                return "opus"
        return "m4a"

    def set_source(self, path: Path) -> None:
        """Sets the source file and analyses it on a worker thread.

        Returns at once; ``source_probe_finished`` is emitted when the metadata (or the
        probe error) has been applied to the view.  Until then the view shows
        "Analyzing file..." and cutting stays disabled.
        """
        self._reset_completed_state()
        previous = self._source_path
        self._source_path = quick_resolve(path)
        previous, self._waiting_recording = previous or self._waiting_recording, None
        if previous is not None and previous != self._source_path:
            self._clear_what_belonged_to(previous)
        self._source_metadata = None
        self._source_probe_token += 1
        self._source_probe_pending = True
        token = self._source_probe_token

        self.lbl_source_name.setText(self._source_path.name)
        self.btn_open_source_dir.setEnabled(quick_exists(self._source_path, if_unknown=True))
        self.lbl_source_meta.setText(self.tr("Analyzing file..."))
        if not self.txt_output_dir.text() and quick_exists(self._source_path, if_unknown=True):
            self.txt_output_dir.setText(str(self._source_path.parent))
        self.source_changed.emit(self._source_path)
        self._sync_redundant_format_choice()
        self._on_range_changed()
        self._update_preview()

        # The ffprobe path from Settings is applied inside the probe itself.
        ffmpeg_bin = self.queue_manager.ffmpeg_executable() if self.queue_manager else "ffmpeg"
        self._source_damage_text = ""
        job = AsyncJob(_probe_cut_source, self._source_path, ffmpeg_bin, parent=self)
        job.finished.connect(partial(self._on_source_probed, token, job))
        job.failed.connect(partial(self._on_source_probe_failed, token, job))
        self._source_probe_jobs.append(job)
        job.start()

    def _clear_what_belonged_to(self, previous: Path) -> None:
        """Another recording starts with its own range, no label and its own folder.

        The output folder moves along only while it is the folder of the previous recording, as
        the program puts it there; a folder chosen by the user stays.
        """
        self.txt_label.clear()
        self.txt_start_time.setText("00:00:00")
        self.txt_end_time.setText(self._end_text_set_by_program)  # the length of the new file replaces it
        folder = self.txt_output_dir.text().strip()
        if folder and quick_resolve(folder) == previous.parent and quick_exists(self._source_path, if_unknown=True):
            self.txt_output_dir.setText(str(self._source_path.parent))

    def wait_for_recording(self, path: Path) -> None:
        """The range shown belongs to a recording whose disk or server does not answer now.

        Loading that recording keeps the range, loading another one clears it.
        """
        self._waiting_recording = path
        self._show_no_source()

    def _show_no_source(self) -> None:
        if self._waiting_recording:
            text = self.tr("{0} is not available now: its disk or server does not answer.").format(self._waiting_recording.name)
        else:
            text = self.tr("No media file selected. Drop a file here or browse.")
        self.lbl_source_name.setText(text)

    def waiting_recording(self) -> Path | None:
        return self._waiting_recording

    def load_cut(self, source: Path, time_range: TimeRange) -> bool:
        """Shows the recording, range and label of an earlier cut; False while a batch of this tab runs."""
        if self._batch_active():
            return False
        self.set_source(source)
        end = time_range.end_seconds
        self.restore_range(
            format_seconds_with_fraction(time_range.start_seconds),
            format_seconds_with_fraction(end) if end is not None else "",
            time_range.label or "",
        )
        self.chk_to_end.setChecked(end is None)
        return True

    def restore_range(self, start: str, end: str, label: str) -> None:
        """Puts back a saved range as the user left it, also one that cannot be cut."""
        self.txt_start_time.setText(start)
        self.txt_end_time.setText(end)
        self.txt_label.setText(label)
        if self._source_path is not None:
            # It is the end of the user: 00:01:00, the first text of this field, was taken for
            # one set by the program and replaced by the length of the recording.
            self._end_text_set_by_program = ""

    @property
    def is_probing_source(self) -> bool:
        """True until the probe result of the current source has been applied to the view.

        Tracked on the GUI side: the worker's own "done" flag is set before its result
        is delivered through the event loop, so it would report "done" too early.
        """
        return self._source_probe_pending

    def _on_source_probed(self, token: int, job: AsyncJob, meta: object) -> None:
        self._forget_probe_job(job)
        if token != self._source_probe_token:
            return  # a newer set_source() replaced this file meanwhile
        self._source_probe_pending = False
        self._source_metadata = meta if isinstance(meta, MediaMetadata) else None
        self._apply_source_metadata(None if self._source_metadata else self.tr("Error: Invalid or unreadable media source"))

    def _on_source_probe_failed(self, token: int, job: AsyncJob, error: object) -> None:
        self._forget_probe_job(job)
        if token != self._source_probe_token:
            return
        logger.warning("Failed probing source %s: %s", self._source_path, error)
        self._source_probe_pending = False
        self._source_metadata = None
        if isinstance(error, FFprobeNotFoundError):
            reason = error_summary(str(error))
        elif isinstance(error, DamagedSamplesError):
            reason = self.tr(
                "The file has damaged samples (NaN, infinity or over 1000 times full scale): {0}. The result would have clicks or loud noise: "
                "repair the file in an audio editor."
            ).format(error.count)
            self._source_damage_text = f"{self.tr('Error')}: {reason}"
        else:
            reason = path_length_problem([self._source_path], [], self.tr) or self.tr(
                "Cannot read this file: it is damaged, locked by another program, or not an audio or video file."
            )
        self._apply_source_metadata(f"{self.tr('Error')}: {reason}")

    def recheck_unreadable_source(self) -> None:
        """Analyses the source again if it could not be read, e.g. once FFmpeg has been set up or its disk is back."""
        if self._waiting_recording and quick_exists(self._waiting_recording, if_unknown=False):
            self.set_source(self._waiting_recording)
            return
        if self._source_path is not None and self._source_metadata is None and not self._source_probe_pending:
            self.set_source(self._source_path)

    def _forget_probe_job(self, job: AsyncJob) -> None:
        if job in self._source_probe_jobs:
            self._source_probe_jobs.remove(job)

    def _apply_source_metadata(self, probe_err: str | None) -> None:
        """Shows the probed metadata (or the error) and re-validates the range."""
        if self._source_path is None:
            return
        if self._source_metadata:
            meta = self._source_metadata
            dur_str = format_end_of_sound(meta.cut_end)
            size_mb = meta.size_bytes / (1024 * 1024)
            audio_info = f"{self.tr('Audio:')} {meta.primary_audio.codec_name} ({meta.primary_audio.sample_rate} Hz, {meta.primary_audio.channels} {self.tr('ch')})" if meta.primary_audio else self.tr("No Audio")
            video_exts = {".mp4", ".mkv", ".mov", ".webm", ".avi"}
            is_video_src = (self._source_path.suffix.lower() in video_exts) or bool(meta.primary_video)
            video_notice = f" [{self.tr('Video source (only audio track will be extracted)')}]" if is_video_src else ""
            video_info = f"{self.tr('Video:')} {meta.primary_video.codec_name}{video_notice}" if meta.primary_video else (
                f"{self.tr('Video:')}{video_notice}" if is_video_src else ""
            )
            self.lbl_source_meta.setText(f"{self.tr('Duration:')} {dur_str} | {self.tr('Size:')} {size_mb:.2f} MB | {audio_info} | {video_info}".strip(" |"))
            if meta.cut_end > 0:  # also under a ticked "To End of File": the field counts again after unticking
                try:
                    cur_end = parse_time_to_seconds(self.txt_end_time.text().strip())
                except ValueError:
                    cur_end = 0.0
                end_text = self.txt_end_time.text().strip()
                if cur_end > meta.cut_end or end_text in (self._end_text_set_by_program, ""):
                    self.txt_end_time.setText(dur_str)
                    self._end_text_set_by_program = dur_str
        else:
            self.lbl_source_meta.setText(probe_err or self.tr("Error: Invalid or unreadable media source"))

        self._sync_redundant_format_choice()
        self._on_range_changed()
        self._update_preview()
        self.source_probe_finished.emit()

    def get_source(self) -> Path | None:
        return self._source_path

    def _media_file_filter(self) -> str:
        return media_file_dialog_filter(self.tr("Audio and Video Files"), self.tr("All Files"))

    def _on_choose_source_clicked(self) -> None:
        self._reset_completed_state()
        filter_str = self._media_file_filter()
        selected, _ = QFileDialog.getOpenFileName(self, self.tr("Choose Source File..."), "", filter_str)
        if selected:
            self.set_source(Path(selected))

    def _on_open_source_dir_clicked(self) -> None:
        logger.info("[CutView] 'Open Source Folder' clicked for target: %s", self._source_path)
        if self._source_path and quick_exists(self._source_path, if_unknown=True):
            try:
                show_in_file_manager(self._source_path)
                logger.info("[CutView] Successfully opened source folder in file manager: %s", self._source_path)
            except Exception as e:
                logger.error("[CutView] Failed opening source folder %s: %s", self._source_path, e)
                QMessageBox.warning(self, self.tr("Warning"), f"{self.tr('Could not open folder:')}\n{self._source_path}")
        else:
            logger.warning("[CutView] Source path does not exist: %s", self._source_path)
            QMessageBox.warning(self, self.tr("Warning"), self.tr("Source file or folder does not exist."))

    def _on_to_end_toggled(self, checked: bool) -> None:
        self.txt_end_time.setEnabled(not checked)
        self._on_range_changed()

    def _on_range_changed(self) -> None:
        self._reset_completed_state()
        start_str = self.txt_start_time.text().strip()
        end_str = self.txt_end_time.text().strip()
        is_to_end = self.chk_to_end.isChecked()

        try:
            start_sec = 0.0 if start_str.lower() in START_TOKENS else parse_time_to_seconds(start_str)
        except ValueError:
            self.lbl_range_validation.setText(self.tr("Invalid start time"))
            set_tone(self.lbl_range_validation, "error")
            self._update_ui_state(range_valid=False)
            return

        if start_sec < 0:
            self.lbl_range_validation.setText(self.tr("Invalid start time"))
            set_tone(self.lbl_range_validation, "error")
            self._update_ui_state(range_valid=False)
            return

        end_sec: float | None = None
        if not is_to_end:
            if end_str.lower() in END_TOKENS:
                is_to_end = True
                end_sec = None
            else:
                try:
                    end_sec = parse_time_to_seconds(end_str)
                except ValueError:
                    self.lbl_range_validation.setText(self.tr("Invalid end time"))
                    set_tone(self.lbl_range_validation, "error")
                    self._update_ui_state(range_valid=False)
                    return

                if end_sec <= start_sec:
                    self.lbl_range_validation.setText(self.tr("End time must be after start time"))
                    set_tone(self.lbl_range_validation, "error")
                    self._update_ui_state(range_valid=False)
                    return

        if self._source_metadata and not self._source_metadata.primary_audio:
            self.lbl_range_validation.setText(self.tr("This file has no audio, so there is nothing to cut"))
            set_tone(self.lbl_range_validation, "error")
            self._update_ui_state(range_valid=False)
            return

        # A film is cut on its own clock, up to its end: silence where it has no sound (below).
        if self._source_metadata and self._source_metadata.cut_end:
            total_dur = self._source_metadata.cut_end
            if start_sec >= total_dur or (end_sec is not None and end_sec > total_dur + 0.05):
                self.lbl_range_validation.setText(self.tr("Range extends beyond file duration"))
                set_tone(self.lbl_range_validation, "error")
                self._update_ui_state(range_valid=False)
                return
            else:
                refusal = self._chosen_format_refusal()
                if refusal:
                    self.lbl_range_validation.setText(refusal)
                    set_tone(self.lbl_range_validation, "error")
                    self._update_ui_state(range_valid=False)
                    return
                wma_note = unknown_wma_note([self._source_metadata], get_application_language()) if self._source_metadata else ""
                audio = self._source_metadata.primary_audio if self._source_metadata else None
                if audio is not None and self.chk_fmt_ogg.isChecked() and ogg_lfe_is_louder(
                    layout_for_encoder("ogg", audio.channel_layout, audio.channels), [audio]
                ):
                    wma_note = f"{wma_note} {ogg_lfe_sentence(get_application_language())}".strip()
                time_range = TimeRange(start_seconds=start_sec, end_seconds=end_sec, is_to_end=is_to_end)
                silence_note = self._film_silence_note(time_range, self._get_selected_formats())
                self.lbl_range_validation.setText(
                    f"{self.tr('Range is valid')}{self._added_channels_note()}{' ' + wma_note if wma_note else ''}"
                    f"{' ' + silence_note if silence_note else ''}"
                )
                set_tone(self.lbl_range_validation, "success")
                self._update_preview()
                self._update_ui_state(range_valid=True)
                return
        elif self._source_path is not None and self.is_probing_source:
            self.lbl_range_validation.setText(self.tr("Analyzing file..."))
            set_tone(self.lbl_range_validation, "muted")
            self._update_ui_state(range_valid=False)
            return
        elif self._source_path is not None and not ffprobe_is_available():
            # Without FFmpeg no file can be read: the tool is missing, not the file damaged.
            self.lbl_range_validation.setText(self.tr("FFmpeg was not found, so this file cannot be analysed. See the Settings tab."))
            set_tone(self.lbl_range_validation, "error")
            self._update_ui_state(range_valid=False)
            return
        elif self._source_path is not None and self._source_damage_text:
            # Read, but with damaged samples: the same sentence as above it, not "unreadable".
            self.lbl_range_validation.setText(self._source_damage_text)
            set_tone(self.lbl_range_validation, "error")
            self._update_ui_state(range_valid=False)
            return
        elif self._source_path is not None:
            # File exists but metadata probing failed (corrupted / unreadable file)
            self.lbl_range_validation.setText(self.tr("Error: Invalid or unreadable media source"))
            set_tone(self.lbl_range_validation, "error")
            self._update_ui_state(range_valid=False)
            return
        else:
            self.lbl_range_validation.setText(self.tr("No media file selected"))
            set_tone(self.lbl_range_validation, "muted")
            self._update_ui_state(range_valid=False)
            return

    def _chosen_format_refusal(self) -> str:
        """The sentence when a chosen format cannot take the channels or the sample rate; "" when all can."""
        audio = self._source_metadata.primary_audio if self._source_metadata else None
        if audio is None:
            return ""
        low_wma = low_rate_wma_file([self._source_metadata])
        if low_wma is not None:
            return low_rate_wma_sentence(*low_wma)
        for fmt in self._get_selected_formats():
            if fmt == AudioOutputFormat.ORIGINAL:
                continue
            limit = channel_limit_for(fmt.value, audio.channels)
            if limit is not None:
                return too_many_channels_sentence(fmt.value, audio.channels, limit)
            rate_problem = cut_rate_problem(fmt.value, audio.sample_rate)
            if rate_problem is not None:
                return unsupported_rate_sentence(fmt.value, *rate_problem)
        return ""

    def _added_channels_note(self) -> str:
        """OPUS and OGG store some layouts with more channels: the user who chooses one hears about it here."""
        audio = self._source_metadata.primary_audio if self._source_metadata else None
        if audio is None:
            return ""
        notes = []
        for checkbox, fmt, text in (
            (self.chk_fmt_opus, "opus", self.tr("OPUS stores {0} as {1}, the extra channels are silent.")),
            (self.chk_fmt_ogg, "ogg", self.tr("OGG stores {0} as {1}, the extra channels are silent.")),
        ):
            result = layout_with_added_channels(fmt, audio.channel_layout, audio.channels) if checkbox.isChecked() else None
            if result is not None:
                notes.append(text.format(audio.channel_layout or audio.channels, result))
        return "".join(f" {note}" for note in notes)

    def _film_silence_note(self, time_range: TimeRange, formats: list[AudioOutputFormat]) -> str:
        """Where the cuts in ``formats`` of a film have silence (the film has no sound there), and
        what "Original" does then: silence cannot be added to a copy, so the sound is encoded
        again; an ALAC deeper than FFmpeg writes stays a copy without the silence."""
        meta = self._source_metadata
        if meta is None or not meta.has_video:
            return ""
        silence = film_silence(meta, time_range.start_seconds, time_range.end_seconds)
        original = AudioOutputFormat.ORIGINAL in formats
        start, end, ext = time_range.start_seconds, time_range.end_seconds, f".{self._original_output_ext()}"
        encoding = film_original_encoding(meta, ext, start, end) if original else None
        if encoding is not None and encoding.reason == "wma":
            # Encoded for its start, silence or not.
            wma_note = self.tr(
                '"Original" stores the WMA of this film as FLAC, without loss: a copy of its packets '
                'would begin about two frames (90 ms) early.'
            )
            silence_notes = self._film_silence_note(time_range, [fmt for fmt in formats if fmt != AudioOutputFormat.ORIGINAL]
                                                    or [AudioOutputFormat.WAV]) if silence is not None else ""
            return f"{silence_notes} {wma_note}".strip()
        if silence is None:
            return ""
        bits = film_original_keeps_no_silence(meta, ext, start, end) if original else None
        notes = []
        if bits is None or any(fmt != AudioOutputFormat.ORIGINAL for fmt in formats):
            if silence.lead:
                notes.append(self.tr("The sound of this film starts at {0}: the cut keeps the time of the film, with silence before it.")
                             .format(format_seconds_with_fraction(silence.sound_start)))
            if silence.tail:
                notes.append(self.tr("The sound of this film ends at {0}: the cut keeps the time of the film, with silence after it.")
                             .format(format_seconds_with_fraction(silence.sound_end)))
        if bits is not None:
            notes.append(self.tr(
                '"Original" copies this sound without the silence where the film has none: FFmpeg cannot store '
                '{0}-bit ALAC again without loss. WAV or FLAC give the cut with the silence.'
            ).format(bits))
        if encoding is not None:
            what = f"{encoding.format_name}, {encoding.quality}" if encoding.quality else encoding.format_name
            notes.append((
                self.tr('"Original" cannot add silence to a copy of the sound, so it is encoded again, with loss: {0}.')
                if encoding.lossy
                else self.tr('"Original" cannot add silence to a copy of the sound, so it is encoded again, without loss: {0}.')
            ).format(what))
        return " ".join(notes)

    def _get_selected_formats(self) -> list[AudioOutputFormat]:
        fmts: list[AudioOutputFormat] = []
        if self.chk_fmt_original.isChecked():
            fmts.append(AudioOutputFormat.ORIGINAL)
        if self.chk_fmt_wav.isChecked():
            fmts.append(AudioOutputFormat.WAV)
        if self.chk_fmt_flac.isChecked():
            fmts.append(AudioOutputFormat.FLAC)
        if self.chk_fmt_mp3.isChecked():
            fmts.append(AudioOutputFormat.MP3)
        if self.chk_fmt_m4a.isChecked():
            fmts.append(AudioOutputFormat.M4A)
        if self.chk_fmt_opus.isChecked():
            fmts.append(AudioOutputFormat.OPUS)
        if self.chk_fmt_ogg.isChecked():
            fmts.append(AudioOutputFormat.OGG)
        return fmts if fmts else [AudioOutputFormat.ORIGINAL]

    def _sync_redundant_format_choice(self) -> None:
        """WAV or FLAC next to an "Original" of the same type would make the same file twice.

        Copying an MP3 and encoding it to MP3 give different files, so only the lossless
        pair is excluded.
        """
        original_ext = self._original_output_ext() if self.chk_fmt_original.isChecked() else None
        for checkbox, ext in ((self.chk_fmt_wav, "wav"), (self.chk_fmt_flac, "flac")):
            redundant = original_ext == ext
            if redundant and checkbox.isChecked():
                checkbox.setChecked(False)
            checkbox.setEnabled(not redundant)
            checkbox.setToolTip(self.tr('"Original" already gives this format for this file') if redundant else "")

    def _original_output_ext(self) -> str | None:
        """Extension of the file the "Original" format gives for the current source."""
        if self._source_path is None:
            return None
        is_video_src = (self._source_path.suffix.lower() in VIDEO_EXTENSIONS) or (
            self._source_metadata is not None and bool(self._source_metadata.primary_video)
        )
        if is_video_src or self._extension_needs_a_replacement():
            return self._determine_audio_ext_for_video_source()
        return self._source_path.suffix.lstrip(".").lower()

    def _extension_needs_a_replacement(self) -> bool:
        """True for a file with no extension, one FFmpeg cannot write, or one that names another format
        than the file holds (AAC called .mp3: the copy made the MP3 muxer stop): the codec decides then."""
        suffix = self._source_path.suffix.lower() if self._source_path else ""
        audio = self._source_metadata.primary_audio if self._source_metadata else None
        if audio is not None and not extension_fits_content(suffix, audio.codec_name):
            return True
        return suffix not in KNOWN_MEDIA_EXTENSIONS

    def _restore_selected_formats(self, formats: list[AudioOutputFormat]) -> None:
        self.chk_fmt_original.setChecked(AudioOutputFormat.ORIGINAL in formats)
        self.chk_fmt_wav.setChecked(AudioOutputFormat.WAV in formats)
        self.chk_fmt_flac.setChecked(AudioOutputFormat.FLAC in formats)
        self.chk_fmt_mp3.setChecked(AudioOutputFormat.MP3 in formats)
        self.chk_fmt_m4a.setChecked(AudioOutputFormat.M4A in formats)
        self.chk_fmt_opus.setChecked(AudioOutputFormat.OPUS in formats)
        self.chk_fmt_ogg.setChecked(AudioOutputFormat.OGG in formats)
        self._sync_redundant_format_choice()

    def _get_current_time_range(self) -> TimeRange | None:
        try:
            start_text = self.txt_start_time.text().strip()
            start_sec = 0.0 if start_text.lower() in START_TOKENS else parse_time_to_seconds(start_text)
            is_to_end = self.chk_to_end.isChecked()
            end_text = self.txt_end_time.text().strip()
            if not is_to_end and end_text.lower() in END_TOKENS:
                is_to_end = True
            end_sec = None if is_to_end else parse_time_to_seconds(end_text)
            label = self.txt_label.text().strip() or None

            if start_sec < 0:
                return None
            if not is_to_end and end_sec is not None and end_sec <= start_sec:
                return None
            if self._source_metadata and self._source_metadata.cut_end:
                total_dur = self._source_metadata.cut_end
                if start_sec >= total_dur or (end_sec is not None and end_sec > total_dur + 0.05):
                    return None

            return TimeRange(start_seconds=start_sec, end_seconds=end_sec, is_to_end=is_to_end, label=label)
        except ValueError:
            return None

    def _update_preview(self) -> None:
        if not self._source_path:
            self.lbl_filename_preview.setText("source_00h00m00s-00h01m00s.wav")
            return

        time_range = self._get_current_time_range()
        if time_range is None:
            self.lbl_filename_preview.setText("-")
            return
        # The names come from the tasks a click would create, so they cannot differ from them.
        names = ", ".join(task.output_path.name for task in self._create_cut_task_items(time_range))
        self.lbl_filename_preview.setText(names)

    def _planned_output_names(self, ranges: list[TimeRange], template: str) -> list[list[str]]:
        """File names of each range, exactly as _enqueue_range_list would create them."""
        reserved: set[Path] = set()
        folder = self._output_folder()
        return [
            [
                task.output_path.name
                for task in self._create_cut_task_items(tr, i + 1, template, reserved, folder)
            ]
            for i, tr in enumerate(ranges)
        ]

    def _batch_active(self) -> bool:
        """Returns True while any task of the current batch is queued or executing.

        Derived from QueueManager state instead of from the mere presence of ids: tasks
        that already failed synchronously stay in ``_active_task_ids`` for reporting but
        no longer block the UI.
        """
        # An id the queue no longer knows (removed by "Clear finished" / "Clear all") is
        # not active: it can never finish, so counting it would lock the view.
        return any(self.queue_manager.is_task_active(task_id) for task_id in self._active_task_ids)

    def _update_ui_state(self, range_valid: bool = True) -> None:
        has_source = self._source_path is not None and self._source_metadata is not None and quick_exists(self._source_path, if_unknown=True)
        is_task_running = self._batch_active() or (self._active_cut_task_id is not None)
        can_cut = has_source and range_valid and not is_task_running
        self.btn_choose_source.setEnabled(not is_task_running)
        self.btn_open_source_dir.setEnabled(has_source and not is_task_running)
        has_audio = has_source and bool(self._source_metadata.primary_audio)
        self.btn_paste_ranges.setEnabled(has_audio and not is_task_running)
        self.btn_cut_now.setEnabled(can_cut)
        self.btn_add_to_queue.setEnabled(can_cut)

    def _on_browse_output_dir_clicked(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, self.tr("Output Folder:"), self.txt_output_dir.text())
        if chosen:
            self.txt_output_dir.setText(chosen)

    def _on_open_output_dir_clicked(self) -> None:
        out_dir = Path(self.txt_output_dir.text()) if self.txt_output_dir.text() else (
            self._source_path.parent if self._source_path else Path.home()
        )
        if quick_exists(out_dir, if_unknown=False):
            try:
                show_in_file_manager(out_dir)
            except OPEN_ERRORS as e:
                logger.error("[CutView] Failed opening folder %s: %s", out_dir, e)
                warn_could_not_open(self, out_dir, e, is_folder=True)

    def _on_show_result_clicked(self) -> None:
        """Opens the folder of the result with the result selected; without it, the output folder."""
        result = self._last_output_path
        if result is None or not quick_exists(result, if_unknown=False):
            self._on_open_output_dir_clicked()
            return
        try:
            show_in_file_manager(result)
        except OPEN_ERRORS as e:
            logger.error("[CutView] Failed opening folder of %s: %s", result, e)
            warn_could_not_open(self, result, e, is_folder=True)

    def _on_open_output_file_clicked(self) -> None:
        if self._last_output_path and quick_exists(self._last_output_path, if_unknown=False):
            try:
                open_file_with_default_app(self._last_output_path)
            except OPEN_ERRORS as e:
                logger.error("[CutView] Failed opening file %s: %s", self._last_output_path, e)
                warn_could_not_open(self, self._last_output_path, e)

    def _on_paste_ranges_clicked(self) -> None:
        if not self._source_path:
            return

        total_dur = self._source_metadata.cut_end if self._source_metadata else None
        # The extension "Original" gives: of the codec for a film or a file named as another format.
        target_ext = self._original_output_ext() or "wav"
        template = self.combo_cut_template.currentData()
        source = self._source_path

        dialog = PasteRangesDialog(
            source_path=source,
            total_duration=total_dur,
            template=template,
            target_ext=target_ext,
            parent=self,
            initial_text=self._unused_range_lists.get(source, ""),
            plan_output_names=self._planned_output_names,
        )
        accepted = dialog.exec() == PasteRangesDialog.DialogCode.Accepted
        # Kept before the list is used: closing the window, a wrong folder or a name that is too
        # long must not cost the user the whole list.
        self._unused_range_lists[source] = dialog.txt_ranges_input.toPlainText()
        if accepted and dialog.parsed_ranges and self._enqueue_range_list(
            dialog.parsed_ranges, run_now=dialog.run_now, template=dialog.get_selected_template()
        ):
            # Only what was used is gone: a line with an error waits here for its correction.
            self._unused_range_lists[source] = dialog.lines_with_errors()
        dialog.deleteLater()  # this tab would keep every opened copy until the program ends

    def _output_folder(self) -> Path:
        assert self._source_path is not None
        return quick_resolve(self.txt_output_dir.text().strip() or self._source_path.parent)

    def _create_cut_task_items(
        self,
        time_range: TimeRange,
        index: int = 1,
        template: str | None = None,
        reserved_paths: set[Path] | None = None,
        out_dir: Path | None = None,
    ) -> list[TaskItem]:
        """Creates one task per selected format, each with an output path of its own.

        ``reserved_paths`` is shared by the calls of one batch: the files do not exist yet,
        so only this set can tell that a path is already promised to another task.
        ``out_dir``: the _output_folder() of a batch, so the disk is asked for it once, not per range.
        """
        assert self._source_path is not None
        taken_paths = reserved_paths if reserved_paths is not None else set()
        out_dir = out_dir or self._output_folder()
        # One mode: the formats below decide whether the audio is copied or converted.
        cut_mode = CutMode.ORIGINAL
        selected_formats = self._get_selected_formats()
        chosen_template = template if template is not None else self.combo_cut_template.currentData()
        if template is None and chosen_template == _DEFAULT_TEMPLATE:
            chosen_template = "auto"  # the default adds the label, if there is one
        task_template = effective_cut_template(chosen_template, bool(label_for_name(time_range.label)))

        mp3_cfg = MP3Config(
            bitrate_kbps=int(self.combo_mp3_bitrate.currentData()),
            vbr=self.chk_mp3_vbr.isChecked(),
            channels=self.combo_mp3_channels.currentData(),
        )
        aac_cfg = AACConfig(
            bitrate_kbps=int(self.combo_aac_bitrate.currentData())
        )

        video_exts = {".mp4", ".mkv", ".mov", ".webm", ".avi"}
        is_video_src = (self._source_path.suffix.lower() in video_exts) or (
            self._source_metadata and bool(self._source_metadata.primary_video)
        )

        tasks: list[TaskItem] = []
        for fmt in selected_formats:
            if fmt == AudioOutputFormat.ORIGINAL and (is_video_src or self._extension_needs_a_replacement()):
                task_cut_mode = CutMode.AUDIO_EXTRACT
                target_ext = self._determine_audio_ext_for_video_source()
            elif fmt != AudioOutputFormat.ORIGINAL:
                task_cut_mode = CutMode.AUDIO_EXTRACT
                target_ext = fmt.value
            else:
                task_cut_mode = cut_mode
                target_ext = self._source_path.suffix.lstrip(".").lower()

            filename = render_cut_filename_template(
                template=task_template,
                source_path=self._source_path,
                index=index,
                time_range=time_range,
                target_ext=target_ext,
                sound_end=self._source_metadata.cut_end if self._source_metadata else None,
            )
            final_output = resolve_collision_path(out_dir / filename, reserved=taken_paths)
            taken_paths.add(final_output)

            cfg = CutTaskConfig(
                source_path=self._source_path,
                time_range=time_range,
                output_path=final_output,
                cut_mode=task_cut_mode,
                output_config=AudioOutputConfig(
                    format=fmt,
                    mp3_config=mp3_cfg,
                    aac_config=aac_cfg,
                ),
            )

            dur_str = f"[{format_seconds_with_fraction(time_range.start_seconds)}-{format_seconds_with_fraction(time_range.end_seconds) if time_range.end_seconds else self.tr('end of file')}]"
            tasks.append(
                TaskItem(
                    task_id="",
                    task_type=TaskType.CUT,
                    source_description=f"{self._source_path.name} {dur_str}",
                    target_description=final_output.name,
                    output_path=final_output,
                    cut_config=cfg,
                    conversion_plan_text=self._film_silence_note(time_range, [fmt]) or None,
                )
            )

        return tasks

    def _show_batch_started(self) -> None:
        """Switches the view into the 'batch running' presentation (before start_queue)."""
        self.widget_success.setVisible(False)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p% — " + self.tr("Cutting in progress..."))
        self.progress_bar.setVisible(True)
        set_tone(self.lbl_status, "muted", "font-weight: normal;")
        self.lbl_status.setText(self.tr("Cutting in progress..."))
        self.lbl_status.setVisible(True)
        self._forget_error_details()
        self.btn_cancel.setVisible(True)
        self.btn_cancel.setEnabled(True)

    def _output_folder_is_usable(self) -> bool:
        """Says what is wrong with the folder field; an empty field means the folder of the source."""
        problem = output_folder_problem(self.txt_output_dir.text(), self.tr)
        if problem is None:
            return True
        self.lbl_status.setText(f"[{self.tr('Error')}] {problem}")
        set_tone(self.lbl_status, "error", "font-weight: bold;")
        self.lbl_status.setVisible(True)
        announce(self.lbl_status, self.lbl_status.text(), urgent=True)
        self._forget_error_details()
        return False

    def _output_names_are_usable(self, tasks: list[TaskItem]) -> bool:
        """Says when a result name or path is too long, before anything is queued or cut."""
        for task in tasks:
            problem = output_name_problem(task.output_path.name, self.tr) if task.output_path else None
            if problem is None and task.cut_config is not None:
                problem = path_length_problem([task.cut_config.source_path], [task.cut_config.output_path], self.tr)
            if problem:
                self.lbl_status.setText(f"[{self.tr('Error')}] {problem}")
                set_tone(self.lbl_status, "error", "font-weight: bold;")
                self.lbl_status.setVisible(True)
                announce(self.lbl_status, self.lbl_status.text(), urgent=True)
                self._forget_error_details()
                return False
        return True

    def _enqueue_range_list(self, ranges: list[TimeRange], run_now: bool = False, template: str | None = None) -> bool:
        """Puts one task per range and format into the queue; False when nothing was added."""
        if not self._output_folder_is_usable():
            return False
        enqueued_ids: list[str] = []
        reserved_paths: set[Path] = set()
        folder = self._output_folder()
        batch = [
            task
            for idx, tr in enumerate(ranges)
            for task in self._create_cut_task_items(tr, idx + 1, template, reserved_paths, folder)
        ]
        if not self._output_names_are_usable(batch):
            return False
        for t in batch:
            enqueued_ids.append(self.queue_manager.add_task(t, run_now=False))

        if run_now and enqueued_ids:
            # Record every id and paint the running state *before* the queue starts:
            # a start-up failure is reported synchronously from inside start_queue().
            self._active_task_ids = list(enqueued_ids)
            self._active_cut_task_id = None
            self._show_batch_started()
            self._update_ui_state()
            # Runs only this batch; other tasks the user merely queued stay waiting.
            self.queue_manager.run_tasks_now(enqueued_ids)
        else:
            QMessageBox.information(
                self,
                self.tr("Information"),
                self.tr("Added {0} tasks to queue").format(len(enqueued_ids)),
            )
        return True

    def _on_add_to_queue_clicked(self) -> None:
        tr = self._get_current_time_range()
        if not tr or not self._source_path or not self._output_folder_is_usable():
            return

        tasks = self._create_cut_task_items(tr)
        if not self._output_names_are_usable(tasks):
            return
        for t in tasks:
            self.queue_manager.add_task(t, run_now=False)

        if len(tasks) == 1:
            message = self.tr("Added task to queue: {0}").format(tasks[0].target_description)
        else:
            names = "\n".join(t.target_description for t in tasks)
            message = f"{self.tr('Added {0} tasks to queue').format(len(tasks))}\n{names}"
        QMessageBox.information(self, self.tr("Information"), message)

    def _on_cancel_clicked(self) -> None:
        # Cancel only this view's batch, never another task the queue runs right now.
        # Waiting tasks first: cancelling the running one advances the queue, and it must
        # not pick up the next task of this same batch.
        own = [t for t in (self.queue_manager.get_task(i) for i in self._active_task_ids) if t is not None]
        for task in sorted(own, key=lambda t: t.status == TaskStatus.RUNNING):
            self.queue_manager.cancel_task(task.task_id)
        self._active_task_ids.clear()
        self._active_cut_task_id = None
        self.progress_bar.setVisible(False)
        self.lbl_status.setVisible(False)
        self._forget_error_details()
        self.btn_cancel.setVisible(False)
        self._update_ui_state()

    def _on_cut_now_clicked(self) -> None:
        tr = self._get_current_time_range()
        if not tr or not self._source_path or not self._output_folder_is_usable():
            return

        tasks = self._create_cut_task_items(tr)
        if not self._output_names_are_usable(tasks):
            return
        self._active_task_ids.clear()
        self._active_cut_task_id = None

        # Enqueue all formats first and remember every id, then start the queue:
        # QueueManager reports start-up failures synchronously, before start_queue()
        # returns, so the ids must already be recorded when the error handler fires.
        for t in tasks:
            self._active_task_ids.append(self.queue_manager.add_task(t, run_now=False))

        self._last_output_path = tasks[0].cut_config.output_path if tasks[0].cut_config else None

        self._show_batch_started()
        self._update_ui_state()

        if self._active_task_ids:
            self.queue_manager.run_tasks_now(list(self._active_task_ids))

    def _on_queue_progress(self, task_id: str, progress: float) -> None:
        if task_id in self._active_task_ids:
            pct = int(progress * 100)
            self.progress_bar.setValue(pct)

    def _on_queue_task_finished(self, task: TaskItem) -> None:
        if task.task_id not in self._active_task_ids:
            return

        if task.status == TaskStatus.COMPLETED:
            self._last_output_path = task.output_path
        self._update_preview()  # the file now exists, so the next one gets another name

        if self._batch_active():
            # Other formats / ranges of this batch are still queued or running.
            return

        self.progress_bar.setVisible(False)
        self.btn_cancel.setVisible(False)
        self._active_cut_task_id = None

        batch = [t for t in (self.queue_manager.get_task(tid) for tid in self._active_task_ids) if t is not None]
        done = [t for t in batch if t.status is TaskStatus.COMPLETED]
        failed = [t for t in batch if t.status in (TaskStatus.FAILED, TaskStatus.INTERRUPTED)]
        all_completed = bool(batch) and len(done) == len(batch)

        self._update_ui_state()

        if all_completed:
            self._active_task_ids.clear()
            self.lbl_status.setVisible(False)
            self._forget_error_details()
            if len(done) == 1:
                out_name = self._last_output_path.name if self._last_output_path else ""
                message = f"{self.tr('Cut completed successfully!')} ({out_name})"
            else:
                message = f"{self.tr('Cut completed successfully!')} {self._created_text(done)}"
            self.lbl_success_message.setText(message)
            self.widget_success.setVisible(True)
            announce(self.lbl_success_message, message)
        elif failed:
            # Every file of the batch is told: what was made, and what was not and why.
            not_made = "; ".join(f"{self._planned_name(t)}: {error_summary(t.error_message or '')}" for t in failed)
            parts = [self._created_text(done)] if done else []
            parts.append(self.tr("Not created ({0}): {1}").format(len(failed), not_made))
            self.lbl_status.setText(f"[{self.tr('Error')}] {'. '.join(parts)}")
            set_tone(self.lbl_status, "error", "font-weight: bold;")
            self.lbl_status.setVisible(True)
            announce(self.lbl_status, self.lbl_status.text(), urgent=True)
        else:
            # Whole batch cancelled: no success banner, no stale error message.
            self._active_task_ids.clear()
            self.lbl_status.setVisible(False)
            self._forget_error_details()

    @staticmethod
    def _planned_name(task: TaskItem) -> str:
        path = task.output_path or (task.cut_config.output_path if task.cut_config else None)
        return path.name if path else "-"

    def _created_text(self, done: list[TaskItem]) -> str:
        """ "Created 3 files: a.wav, a.flac, a.mp3" (the first five names, then how many more)."""
        names = [self._planned_name(t) for t in done]
        shown = ", ".join(names[:5]) + (f" +{len(names) - 5}" if len(names) > 5 else "")
        return self.tr("Created {0}: {1}").format(format_file_count(len(done), self.tr), shown)

    def _on_queue_task_error(self, task_id: str, error_message: str) -> None:
        if task_id not in self._active_task_ids:
            return
        summary = error_summary(error_message)
        self.lbl_status.setText(f"[{self.tr('Error')}] {summary}")
        set_tone(self.lbl_status, "error", "font-weight: bold;")
        self.lbl_status.setVisible(True)
        # Not announced here: the summary of the batch, which follows, says it with every file.
        task = self.queue_manager.get_task(task_id)
        self._remember_error_details(error_details(error_message, task.stderr_log if task else None), summary)
        logger.error("Cut task %s failed: %s", task_id, error_message)

    def _remember_error_details(self, details: str, summary: str) -> None:
        """Keeps the details of this failure; the button appears when there is more to read."""
        self._error_details = f"{self._error_details}\n\n---\n\n{details}" if self._error_details else details
        self.btn_error_details.setVisible(self._error_details.strip() != summary)

    def _forget_error_details(self) -> None:
        self._error_details = ""
        self.btn_error_details.setVisible(False)

    def _on_error_details_clicked(self) -> None:
        show_error_details(self._error_details, parent=self)




    def changeEvent(self, event: QEvent) -> None:
        """Handles live language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Refreshes all texts dynamically."""
        self.group_source.setTitle(self.tr("Active Source Media"))
        self.btn_dismiss_success.setAccessibleName(self.tr("Dismiss notification"))
        self.btn_choose_source.setToolTip(self.tr("Keyboard shortcut: {0}").format("Ctrl+O"))
        self.btn_cut_now.setToolTip(self.tr("Keyboard shortcut: {0}").format("Ctrl+Enter"))
        if not self._source_path:
            self._show_no_source()
        elif self._source_metadata:
            meta = self._source_metadata
            dur_str = format_end_of_sound(meta.cut_end)
            size_mb = meta.size_bytes / (1024 * 1024)
            audio_info = f"{self.tr('Audio:')} {meta.primary_audio.codec_name} ({meta.primary_audio.sample_rate} Hz, {meta.primary_audio.channels} {self.tr('ch')})" if meta.primary_audio else self.tr("No Audio")
            video_exts = {".mp4", ".mkv", ".mov", ".webm", ".avi"}
            is_video_src = (self._source_path.suffix.lower() in video_exts) or bool(meta.primary_video)
            video_notice = f" [{self.tr('Video source (only audio track will be extracted)')}]" if is_video_src else ""
            video_info = f"{self.tr('Video:')} {meta.primary_video.codec_name}{video_notice}" if meta.primary_video else (
                f"{self.tr('Video:')}{video_notice}" if is_video_src else ""
            )
            self.lbl_source_meta.setText(f"{self.tr('Duration:')} {dur_str} | {self.tr('Size:')} {size_mb:.2f} MB | {audio_info} | {video_info}".strip(" |"))
        self.btn_choose_source.setText(self.tr("Choose Source File..."))
        self.btn_open_source_dir.setText(self.tr("Open Source Folder"))

        self.group_range.setTitle(self.tr("Single Slice / Range"))
        self.lbl_start_time.setText(self.tr("Start Time (hh:mm:ss.ms):"))
        self.txt_start_time.setAccessibleName(self.tr("Start Time"))
        self.lbl_end_time.setText(self.tr("End Time (hh:mm:ss.ms):"))
        self.txt_end_time.setAccessibleName(self.tr("End Time"))
        self.chk_to_end.setText(self.tr("To End of File"))
        self.lbl_label.setText(self.tr("Label / Title (optional):"))
        self.txt_label.setAccessibleName(self.tr("Label / Title"))
        label_hint = self.tr("Your own description of the cut. It becomes a part of the file name.")
        self.lbl_label.setToolTip(label_hint)
        self.txt_label.setToolTip(label_hint)
        self.btn_paste_ranges.setText(self.tr("Paste Range List..."))

        self.group_formats.setTitle(with_visible_ampersand(self.tr("Output Formats & Profiles")))

        self.lbl_audio_formats.setText(self.tr("Audio Outputs (Extract or Convert):"))
        self.chk_fmt_original.setText(self.tr("Original (Direct Copy / Lossless)"))
        self.chk_fmt_wav.setText(self.tr("WAV (PCM Source Quality)"))
        self.chk_fmt_flac.setText(self.tr("FLAC (Lossless Compression)"))
        self.chk_fmt_mp3.setText(self.tr("MP3"))
        self.chk_fmt_m4a.setText(self.tr("M4A (AAC)"))
        self.chk_fmt_opus.setText(self.tr("OPUS (Voice / Compact)"))
        self.chk_fmt_ogg.setText(self.tr("OGG (Vorbis, q6 or more)"))

        self.lbl_mp3_bitrate.setText(self.tr("MP3 Bitrate:"))
        self.chk_mp3_vbr.setText(self.tr("VBR (Variable Bitrate)"))
        self.lbl_mp3_channels.setText(self.tr("MP3 Channels:"))
        self.combo_mp3_channels.blockSignals(True)
        self.combo_mp3_channels.setItemText(0, self.tr("Original Channels"))
        self.combo_mp3_channels.setItemText(1, self.tr("Stereo"))
        self.combo_mp3_channels.setItemText(2, self.tr("Mono"))
        self.combo_mp3_channels.blockSignals(False)

        self.lbl_aac_bitrate.setText(self.tr("AAC Bitrate:"))

        self.group_naming.setTitle(with_visible_ampersand(self.tr("Naming & Destination")))
        self.lbl_cut_template.setText(self.tr("Cut Naming Template:"))
        self.lbl_preview_title.setText(self.tr("Live Preview:"))
        self.lbl_output_dir.setText(self.tr("Output Folder:"))
        self.txt_output_dir.setAccessibleName(self.tr("Output Folder"))
        self.btn_browse_output_dir.setText(self.tr("Browse..."))
        self.btn_open_output_dir.setText(self.tr("Open Folder"))
        self.btn_open_output_dir_success.setText(self.tr("Open Output Folder"))
        self.btn_open_output_file.setText(self.tr("Open Output File"))
        self.btn_dismiss_success.setToolTip(self.tr("Dismiss notification"))

        if self._last_output_path and self.widget_success.isVisible():
            self.lbl_success_message.setText(
                f"{self.tr('Cut completed successfully!')} ({self._last_output_path.name})"
            )
        else:
            self.lbl_success_message.setText(self.tr("Cut completed successfully!"))
        self.btn_add_to_queue.setText(self.tr("Add to Queue"))
        self.btn_cancel.setText(self.tr("Cancel"))
        self.btn_cut_now.setText(self.tr("Cut Now"))
        self.btn_error_details.setText(self.tr("Show Details"))

        self._on_range_changed()
        self._update_preview()
