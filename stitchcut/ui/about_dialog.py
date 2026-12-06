"""About dialog for StitchCut."""

from __future__ import annotations

import logging
import platform

import PySide6
from PySide6.QtCore import QEvent, Qt, qVersion
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from stitchcut import __version__
from stitchcut.licenses import LICENSES_DIR, QT_SOURCES_ASSET, license_folder
from stitchcut.services.os_utils import show_in_file_manager
from stitchcut.ui.error_display import OPEN_ERRORS, warn_could_not_open
from stitchcut.ui.theme import set_tone

logger = logging.getLogger(__name__)

# The copyright notice of Qt, as the Qt libraries state it in their version information.
QT_COPYRIGHT = "Copyright (C) The Qt Company Ltd. and other contributors"


def stitchcut_copyright() -> str:
    """The copyright line of StitchCut's LICENSE, so the window and the license never differ."""
    try:
        text = (LICENSES_DIR / "LICENSE.txt").read_text(encoding="utf-8")
    except OSError as exc:
        logger.error("[AboutDialog] Cannot read LICENSE.txt: %s", exc)
        return ""
    return next((line.strip() for line in text.splitlines() if line.strip().startswith("Copyright")), "")


class AboutDialog(QDialog):
    """Informational dialog presenting application metadata, version, and licensing."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("About StitchCut")
        self.setMinimumWidth(480)
        self.setModal(True)

        self._init_ui()
        self.retranslate_ui()

    def _init_ui(self) -> None:
        self.layout_main = QVBoxLayout(self)
        self.layout_main.setSpacing(14)
        self.layout_main.setContentsMargins(24, 24, 24, 20)

        # Title
        self.lbl_title = QLabel("StitchCut")
        set_tone(self.lbl_title, "accent", "font-size: 16pt; font-weight: bold;")
        self.layout_main.addWidget(self.lbl_title)

        # Version
        self.lbl_version = QLabel(f"Version {__version__}")
        set_tone(self.lbl_version, "muted", "font-size: 10pt; font-weight: 500;")
        self.layout_main.addWidget(self.lbl_version)

        # Description
        self.lbl_description = QLabel()
        self.lbl_description.setWordWrap(True)
        self.layout_main.addWidget(self.lbl_description)

        # License & Tech
        self.lbl_copyright = QLabel(stitchcut_copyright())
        self.lbl_license = QLabel()
        self.lbl_tech = QLabel()
        self.lbl_tech.setWordWrap(True)
        self.lbl_ffmpeg = QLabel()
        self.lbl_ffmpeg.setWordWrap(True)
        self.lbl_sources = QLabel()
        self.lbl_sources.setWordWrap(True)
        self.lbl_sources.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_licenses_folder = QLabel()
        self.lbl_licenses_folder.setWordWrap(True)
        self.lbl_licenses_folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_copyright.setWordWrap(True)
        self.lbl_license.setWordWrap(True)
        for label in (self.lbl_copyright, self.lbl_license, self.lbl_tech, self.lbl_sources, self.lbl_ffmpeg, self.lbl_licenses_folder):
            self.layout_main.addWidget(label)

        # Button row
        self.layout_buttons = QHBoxLayout()
        self.btn_open_licenses = QPushButton("Open License Folder")
        self.btn_open_licenses.clicked.connect(self._open_license_folder)
        self.layout_buttons.addWidget(self.btn_open_licenses)
        self.layout_buttons.addStretch()
        self.btn_close = QPushButton("Close")
        self.btn_close.setDefault(True)
        self.btn_close.clicked.connect(self.accept)
        self.layout_buttons.addWidget(self.btn_close)
        self.layout_main.addLayout(self.layout_buttons)

    def changeEvent(self, event: QEvent) -> None:
        """Handles live language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _open_license_folder(self) -> None:
        folder = license_folder()
        try:
            show_in_file_manager(folder)
        except OPEN_ERRORS as exc:
            logger.error("[AboutDialog] Failed opening the license folder %s: %s", folder, exc)
            warn_could_not_open(self, folder, exc, is_folder=True)

    def retranslate_ui(self) -> None:
        """Refreshes all texts dynamically."""
        self.setWindowTitle(self.tr("About StitchCut"))
        self.lbl_version.setText(f"{self.tr('Version')} {__version__} (Qt {qVersion()})")
        self.lbl_description.setText(
            self.tr(
                "StitchCut is a tool for merging and batch slicing of audio recordings. "
                "If you add a video file, only its audio track is used. Video merging and cutting is not supported yet."
            )
        )
        self.lbl_license.setText(self.tr("Licensed under the MIT License."))
        self.lbl_tech.setText(
            self.tr(
                "Uses Qt {0} and PySide6 {1} ({2}) under the GNU Lesser General Public License version 3, "
                "and Python {3} under the Python Software Foundation License. "
                "Their licenses, the other components and where their source code is: THIRD_PARTY_NOTICES.md."
            ).format(qVersion(), PySide6.__version__, QT_COPYRIGHT, platform.python_version())
        )
        # GPLv3 6(d), through LGPLv3: where the source code of the Qt libraries in the package is.
        self.lbl_sources.setText(
            self.tr(
                "Source code of Qt and PySide6: the file {0} in the Assets of the GitHub release of this program, "
                "and on download.qt.io (addresses in THIRD_PARTY_NOTICES.md)."
            ).format(QT_SOURCES_ASSET)
        )
        self.lbl_ffmpeg.setText(
            self.tr("FFmpeg is not part of StitchCut: the program runs the FFmpeg installed on this computer.")
        )
        self.lbl_licenses_folder.setText(
            self.tr("Full license texts (GNU LGPL, GNU GPL and the others): {0}").format(license_folder())
        )
        self.btn_open_licenses.setText(self.tr("Open License Folder"))
        self.btn_close.setText(self.tr("Close"))
