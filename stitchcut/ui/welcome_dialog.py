"""Welcome start dialog for StitchCut."""

from __future__ import annotations

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from stitchcut.ui.theme import set_tone


class WelcomeDialog(QDialog):
    """Start dialog presented when startup_mode is 'ask_welcome'."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Welcome to StitchCut")
        self.setMinimumWidth(460)
        self.setModal(True)

        self.selected_action = "continue"
        self.remember_choice = False

        self._init_ui()
        self.retranslate_ui()

    def _init_ui(self) -> None:
        self.layout_main = QVBoxLayout(self)
        self.layout_main.setSpacing(16)
        self.layout_main.setContentsMargins(24, 24, 24, 20)

        # Header
        self.lbl_title = QLabel("Welcome to StitchCut")
        set_tone(self.lbl_title, "accent", "font-size: 15pt; font-weight: bold;")
        self.layout_main.addWidget(self.lbl_title)

        self.lbl_subtitle = QLabel("How would you like to start your session?")
        set_tone(self.lbl_subtitle, "muted", "font-size: 10pt;")
        self.layout_main.addWidget(self.lbl_subtitle)

        # Options
        self.button_group = QButtonGroup(self)
        self.radio_continue = QRadioButton("Continue with previous session")
        self.radio_merge = QRadioButton("Start by Merging files")
        self.radio_cut = QRadioButton("Start by Slicing a source")

        self.radio_continue.setChecked(True)
        self.button_group.addButton(self.radio_continue, 0)
        self.button_group.addButton(self.radio_merge, 1)
        self.button_group.addButton(self.radio_cut, 2)

        self.layout_main.addWidget(self.radio_continue)
        self.layout_main.addWidget(self.radio_merge)
        self.layout_main.addWidget(self.radio_cut)

        # Remember choice checkbox
        self.chk_remember = QCheckBox("Do not show this dialog again")
        self.layout_main.addWidget(self.chk_remember)

        # Bottom buttons
        self.layout_buttons = QHBoxLayout()
        self.layout_buttons.addStretch()

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        self.layout_buttons.addWidget(self.btn_cancel)

        self.btn_continue = QPushButton("Continue")
        self.btn_continue.setProperty("primary", True)
        self.btn_continue.setDefault(True)
        self.btn_continue.clicked.connect(self._on_continue_clicked)
        self.layout_buttons.addWidget(self.btn_continue)

        self.layout_main.addLayout(self.layout_buttons)

    def _on_continue_clicked(self) -> None:
        if self.radio_merge.isChecked():
            self.selected_action = "merge"
        elif self.radio_cut.isChecked():
            self.selected_action = "cut"
        else:
            self.selected_action = "continue"

        self.remember_choice = self.chk_remember.isChecked()
        self.accept()

    def changeEvent(self, event: QEvent) -> None:
        """Handles live language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Refreshes all texts dynamically."""
        self.setWindowTitle(self.tr("Welcome to StitchCut"))
        self.lbl_title.setText(self.tr("Welcome to StitchCut"))
        self.lbl_subtitle.setText(self.tr("How would you like to start your session?"))
        self.radio_continue.setText(self.tr("Continue with previous session"))
        self.radio_merge.setText(self.tr("Start by Merging files"))
        self.radio_cut.setText(self.tr("Start by Slicing a source"))
        self.chk_remember.setText(self.tr("Do not show this dialog again"))
        self.btn_cancel.setText(self.tr("Cancel"))
        self.btn_continue.setText(self.tr("Continue"))
