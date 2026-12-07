"""Application settings and environment preferences view tab."""

from __future__ import annotations

import logging
from pathlib import Path
import shutil

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from stitchcut.core.audio_metadata import set_configured_ffprobe_path
from stitchcut.core.ffmpeg_version import format_version, is_too_old, minimum_version_text, parse_ffmpeg_version
from stitchcut.core.process_utils import run_process
from stitchcut.i18n.catalog import with_visible_ampersand
from stitchcut.services.workspace import AppSettings
from stitchcut.ui.drop_down import DropDownList
from stitchcut.ui.theme import set_tone

logger = logging.getLogger(__name__)

_TOOL_VERIFY_CACHE: dict[tuple[str, str], tuple[bool, str, int, int]] = {}


class SettingsView(QWidget):
    """View managing language, theme, startup behavior, and FFmpeg binary paths."""

    language_changed = Signal(str)
    theme_changed = Signal(str)
    settings_updated = Signal()

    def __init__(
        self,
        settings: AppSettings,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings

        self._init_ui()
        self._load_from_settings()
        self._connect_signals()
        self.retranslate_ui()

    def _init_ui(self) -> None:
        # The warning about a missing FFmpeg leads here: in a low window this view scrolls.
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

        # 1. General Preferences
        self.group_general = QGroupBox("Application Preferences")
        self.layout_general = QGridLayout(self.group_general)
        self.layout_general.setHorizontalSpacing(24)
        self.layout_general.setVerticalSpacing(12)

        self.lbl_language = QLabel("Language:")
        self.combo_language = DropDownList()
        self.combo_language.setMinimumWidth(240)
        self.combo_language.addItem("English", "en")
        self.combo_language.addItem("Polski", "pl")
        self.combo_lang = self.combo_language

        self.lbl_theme = QLabel("Theme:")
        self.combo_theme = DropDownList()
        self.combo_theme.setMinimumWidth(240)
        self.combo_theme.addItem("Dark", "dark")
        self.combo_theme.addItem("Light", "light")

        self.lbl_startup = QLabel("Startup Behavior:")
        self.combo_startup = DropDownList()
        self.combo_startup.setMinimumWidth(240)
        self.combo_startup.addItem("Restore last session", "restore_session")
        self.combo_startup.addItem("Show welcome start dialog", "ask_welcome")
        self.combo_startup.addItem("Clean start (empty workspace)", "clean_start")

        self.layout_general.addWidget(self.lbl_language, 0, 0)
        self.layout_general.addWidget(self.combo_language, 0, 1)
        self.layout_general.addWidget(self.lbl_theme, 1, 0)
        self.layout_general.addWidget(self.combo_theme, 1, 1)
        self.layout_general.addWidget(self.lbl_startup, 2, 0)
        self.layout_general.addWidget(self.combo_startup, 2, 1)
        # The same choice as "do not show" in the window of the conversion plan, the other way round.
        self.chk_show_lossless_plan = QCheckBox("Show the conversion plan for lossless conversions too")
        self.layout_general.addWidget(self.chk_show_lossless_plan, 3, 0, 1, 3)
        self.layout_general.setColumnStretch(2, 1)

        self.layout_main.addWidget(self.group_general)

        # 2. FFmpeg & Media Tools
        self.group_tools = QGroupBox("FFmpeg & External Tools")
        self.layout_tools = QVBoxLayout(self.group_tools)
        self.layout_tools.setSpacing(10)

        # Custom FFmpeg
        self.layout_ffmpeg = QHBoxLayout()
        self.lbl_ffmpeg_path = QLabel("FFmpeg Executable Path:")
        self.txt_ffmpeg_path = QLineEdit()
        self.txt_ffmpeg_path.setPlaceholderText(self.tr("Default system PATH (ffmpeg)"))
        self.btn_browse_ffmpeg = QPushButton("Browse...")
        self.layout_ffmpeg.addWidget(self.lbl_ffmpeg_path)
        self.layout_ffmpeg.addWidget(self.txt_ffmpeg_path)
        self.layout_ffmpeg.addWidget(self.btn_browse_ffmpeg)
        self.layout_tools.addLayout(self.layout_ffmpeg)

        # Custom FFprobe
        self.layout_ffprobe = QHBoxLayout()
        self.lbl_ffprobe_path = QLabel("FFprobe Executable Path:")
        self.txt_ffprobe_path = QLineEdit()
        self.txt_ffprobe_path.setPlaceholderText(self.tr("Default system PATH (ffprobe)"))
        self.btn_browse_ffprobe = QPushButton("Browse...")
        self.layout_ffprobe.addWidget(self.lbl_ffprobe_path)
        self.layout_ffprobe.addWidget(self.txt_ffprobe_path)
        self.layout_ffprobe.addWidget(self.btn_browse_ffprobe)
        self.layout_tools.addLayout(self.layout_ffprobe)

        # Test button & status row
        self.layout_test = QHBoxLayout()
        self.btn_test_tools = QPushButton("Test & Verify Version")
        self.btn_test_tools.setProperty("secondary", True)
        self.lbl_tools_status = QLabel()
        self.lbl_tools_status.setStyleSheet("font-weight: bold;")
        self.lbl_tools_status.setWordWrap(True)
        self.layout_test.addWidget(self.btn_test_tools)
        self.layout_test.addWidget(self.lbl_tools_status, stretch=1)
        self.layout_tools.addLayout(self.layout_test)

        # Installation Guide
        self.lbl_install_title = QLabel("FFmpeg installation instructions:")
        set_tone(self.lbl_install_title, "accent", "font-weight: 600; margin-top: 8px;")
        self.lbl_install_instructions = QLabel()
        self.lbl_install_instructions.setWordWrap(True)
        set_tone(self.lbl_install_instructions, "muted", "font-size: 9pt;")
        self.layout_tools.addWidget(self.lbl_install_title)
        self.layout_tools.addWidget(self.lbl_install_instructions)

        self.layout_main.addWidget(self.group_tools)
        self.layout_main.addStretch()

    def _load_from_settings(self) -> None:
        idx_lang = self.combo_language.findData(self.settings.language)
        if idx_lang >= 0:
            self.combo_language.setCurrentIndex(idx_lang)

        idx_theme = self.combo_theme.findData(self.settings.theme)
        if idx_theme >= 0:
            self.combo_theme.setCurrentIndex(idx_theme)

        idx_startup = self.combo_startup.findData(self.settings.startup_mode)
        if idx_startup >= 0:
            self.combo_startup.setCurrentIndex(idx_startup)

        self.show_lossless_plan_choice()

        if self.settings.custom_ffmpeg_path:
            self.txt_ffmpeg_path.setText(str(self.settings.custom_ffmpeg_path))
        if self.settings.custom_ffprobe_path:
            self.txt_ffprobe_path.setText(str(self.settings.custom_ffprobe_path))

    def _connect_signals(self) -> None:
        self.combo_language.currentIndexChanged.connect(self._on_language_changed)
        self.combo_theme.currentIndexChanged.connect(self._on_theme_changed)
        self.combo_startup.currentIndexChanged.connect(self._on_startup_changed)
        self.chk_show_lossless_plan.toggled.connect(self._on_show_lossless_plan_toggled)

        self.txt_ffmpeg_path.textChanged.connect(self._on_paths_changed)
        self.txt_ffprobe_path.textChanged.connect(self._on_paths_changed)

        self.btn_browse_ffmpeg.clicked.connect(self._on_browse_ffmpeg_clicked)
        self.btn_browse_ffprobe.clicked.connect(self._on_browse_ffprobe_clicked)
        self.btn_test_tools.clicked.connect(self._on_test_tools_clicked)

    def _on_language_changed(self) -> None:
        lang = self.combo_language.currentData()
        self.settings.language = lang
        self.language_changed.emit(lang)
        self.settings_updated.emit()

    def _on_theme_changed(self) -> None:
        theme = self.combo_theme.currentData()
        self.settings.theme = theme
        self.theme_changed.emit(theme)
        self.settings_updated.emit()

    def _on_startup_changed(self) -> None:
        self.settings.startup_mode = self.combo_startup.currentData()
        self.settings_updated.emit()

    def _on_show_lossless_plan_toggled(self, checked: bool) -> None:
        self.settings.suppress_lossless_plan_dialog = not checked
        self.settings_updated.emit()

    def show_lossless_plan_choice(self) -> None:
        """Shows the saved choice about the conversion plan, also after it was changed in the plan window."""
        self.chk_show_lossless_plan.blockSignals(True)
        self.chk_show_lossless_plan.setChecked(not self.settings.suppress_lossless_plan_dialog)
        self.chk_show_lossless_plan.blockSignals(False)

    def _on_paths_changed(self) -> None:
        ff = self.txt_ffmpeg_path.text().strip()
        self.settings.custom_ffmpeg_path = Path(ff) if ff else None

        pr = self.txt_ffprobe_path.text().strip()
        self.settings.custom_ffprobe_path = Path(pr) if pr else None
        set_configured_ffprobe_path(self.settings.custom_ffprobe_path)

        self.settings_updated.emit()

    def _executable_filter(self) -> str:
        return f"{self.tr('Executables')} (*.exe *);;{self.tr('All Files')} (*.*)"

    def _on_browse_ffmpeg_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.tr("FFmpeg Executable Path:"), "", self._executable_filter())
        if path:
            self.txt_ffmpeg_path.setText(path)

    def _on_browse_ffprobe_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.tr("FFprobe Executable Path:"), "", self._executable_filter())
        if path:
            self.txt_ffprobe_path.setText(path)

    def _on_test_tools_clicked(self) -> None:
        custom_ffmpeg = self.txt_ffmpeg_path.text().strip()
        custom_ffprobe = self.txt_ffprobe_path.text().strip()

        # A path typed by the user is tested exactly as given: if it does not exist the
        # test must fail, never silently fall back to the copy found on PATH.
        ffmpeg_bin = custom_ffmpeg or shutil.which("ffmpeg") or "ffmpeg"
        ffprobe_bin = custom_ffprobe or shutil.which("ffprobe") or "ffprobe"

        cache_key = (str(ffmpeg_bin), str(ffprobe_bin))
        if cache_key in _TOOL_VERIFY_CACHE:
            success, msg, rc_ff, rc_pr = _TOOL_VERIFY_CACHE[cache_key]
            if success:
                self._show_working_tools(msg)
            else:
                self.lbl_tools_status.setText(self._bad_exit_code_text(rc_ff, rc_pr))
                set_tone(self.lbl_tools_status, "error", "font-weight: bold;")
            return

        try:
            res_ff = run_process(
                [ffmpeg_bin, "-version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            res_pr = run_process(
                [ffprobe_bin, "-version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )

            if res_ff.returncode == 0 and res_pr.returncode == 0:
                first_line = res_ff.stdout.splitlines()[0] if res_ff.stdout else "version detected"
                _TOOL_VERIFY_CACHE[cache_key] = (True, first_line, res_ff.returncode, res_pr.returncode)
                self._show_working_tools(first_line)
            else:
                _TOOL_VERIFY_CACHE[cache_key] = (False, "", res_ff.returncode, res_pr.returncode)
                self.lbl_tools_status.setText(self._bad_exit_code_text(res_ff.returncode, res_pr.returncode))
                set_tone(self.lbl_tools_status, "error", "font-weight: bold;")
        except Exception as e:
            logger.warning("Failed testing FFmpeg binaries: %s", e)
            self.lbl_tools_status.setText(
                self.tr("Test failed: FFmpeg or FFprobe could not be started. Check the paths above or install FFmpeg as described below.")
            )
            set_tone(self.lbl_tools_status, "error", "font-weight: bold;")

    def _show_working_tools(self, first_line: str) -> None:
        """Both programs answered: the result depends on the FFmpeg version in ``first_line``."""
        version = parse_ffmpeg_version(first_line)
        if is_too_old(version):
            self.lbl_tools_status.setText(
                self.tr(
                    "Test failed: this FFmpeg is version {0}, and StitchCut needs FFmpeg {1} or newer. "
                    "Install a newer FFmpeg as described below or set the path to a newer copy above."
                ).format(format_version(version), minimum_version_text())
            )
            set_tone(self.lbl_tools_status, "error", "font-weight: bold;")
        elif version is None:
            # Let through (a build from the development tree has no release number), with a warning.
            self.lbl_tools_status.setText(
                f"{self.tr('FFmpeg and FFprobe are properly installed and functional.')} ({first_line}) "
                + self.tr(
                    "The FFmpeg version could not be read. StitchCut needs FFmpeg {0} or newer; with an older one some tasks will fail."
                ).format(minimum_version_text())
            )
            set_tone(self.lbl_tools_status, "warning", "font-weight: bold;")
        else:
            self.lbl_tools_status.setText(f"{self.tr('FFmpeg and FFprobe are properly installed and functional.')} ({first_line})")
            set_tone(self.lbl_tools_status, "success", "font-weight: bold;")

    def _bad_exit_code_text(self, ffmpeg_code: int, ffprobe_code: int) -> str:
        return self.tr("Test failed: FFmpeg or FFprobe does not work correctly (exit codes: ffmpeg {0}, ffprobe {1}).").format(
            ffmpeg_code, ffprobe_code
        )

    def changeEvent(self, event: QEvent) -> None:
        """Handles live language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Refreshes all texts dynamically."""
        self.group_general.setTitle(self.tr("Application Preferences"))
        # Each label names its field for screen readers (and Alt keys).
        for label, field in (
            (self.lbl_language, self.combo_language), (self.lbl_theme, self.combo_theme), (self.lbl_startup, self.combo_startup),
            (self.lbl_ffmpeg_path, self.txt_ffmpeg_path), (self.lbl_ffprobe_path, self.txt_ffprobe_path),
        ):
            label.setBuddy(field)
        self.lbl_language.setText(self.tr("Language:"))
        self.combo_language.blockSignals(True)
        self.combo_language.setItemText(0, self.tr("English"))
        self.combo_language.setItemText(1, self.tr("Polski"))
        self.combo_language.blockSignals(False)

        self.lbl_theme.setText(self.tr("Theme:"))
        self.combo_theme.blockSignals(True)
        self.combo_theme.setItemText(0, self.tr("Dark"))
        self.combo_theme.setItemText(1, self.tr("Light"))
        self.combo_theme.blockSignals(False)

        self.lbl_startup.setText(self.tr("Startup Behavior:"))
        self.combo_startup.blockSignals(True)
        self.combo_startup.setItemText(0, self.tr("Restore last session"))
        self.combo_startup.setItemText(1, self.tr("Show welcome start dialog"))
        self.combo_startup.setItemText(2, self.tr("Clean start (empty workspace)"))
        self.combo_startup.blockSignals(False)
        self.chk_show_lossless_plan.setText(self.tr("Show the conversion plan for lossless conversions too"))

        self.group_tools.setTitle(with_visible_ampersand(self.tr("FFmpeg & External Tools")))
        self.lbl_ffmpeg_path.setText(self.tr("FFmpeg Executable Path:"))
        self.txt_ffmpeg_path.setPlaceholderText(self.tr("Default system PATH (ffmpeg)"))
        self.lbl_ffprobe_path.setText(self.tr("FFprobe Executable Path:"))
        self.txt_ffprobe_path.setPlaceholderText(self.tr("Default system PATH (ffprobe)"))
        self.btn_browse_ffmpeg.setText(self.tr("Browse..."))
        self.btn_browse_ffprobe.setText(self.tr("Browse..."))
        tr_test = self.tr("Test & Verify Version")
        self.btn_test_tools.setText(with_visible_ampersand(tr_test))
        self.lbl_install_title.setText(self.tr("FFmpeg installation instructions:"))
        self.lbl_install_instructions.setText(
            self.tr("Run 'winget install Gyan.FFmpeg --source winget' in PowerShell, or download FFmpeg from ffmpeg.org.")
        )
