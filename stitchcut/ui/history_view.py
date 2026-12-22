"""History and audit log view tab."""

from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from stitchcut.core.models import TaskStatus, TaskType
from stitchcut.core.paths import quick_exists
from stitchcut.core.time_utils import format_seconds_with_fraction
from stitchcut.i18n.catalog import format_file_count, format_verification_badge, with_visible_ampersand
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.services.os_utils import open_file_with_default_app, show_in_file_manager
from stitchcut.ui.drop_down import DropDownList
from stitchcut.ui.error_display import OPEN_ERRORS, warn_could_not_open
from stitchcut.ui.table_columns import fit_columns
from stitchcut.ui.theme import tone_color

logger = logging.getLogger(__name__)


class HistoryView(QWidget):
    """View displaying historical execution records, validation outcomes, and FFmpeg logs."""

    load_into_cut_requested = Signal(object)  # the HistoryEntry of a cut, whose recording is there

    def __init__(
        self,
        history_service: HistoryService,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.history_service = history_service
        self._displayed_entries: list[HistoryEntry] = []

        self._init_ui()
        self._connect_signals()
        self.retranslate_ui()
        self.refresh_history()

    def _init_ui(self) -> None:
        self.layout_main = QVBoxLayout(self)
        self.layout_main.setContentsMargins(16, 16, 16, 16)
        self.layout_main.setSpacing(12)

        # Filter bar
        self.layout_filter = QHBoxLayout()
        self.txt_search = QLineEdit()
        self.txt_search.setAccessibleName(self.tr("Search History Filter"))
        self.txt_search.setPlaceholderText(self.tr("Search history..."))
        self.txt_search.setClearButtonEnabled(True)

        self.combo_status_filter = DropDownList()
        self.combo_status_filter.addItem("All Statuses", None)
        self.combo_status_filter.addItem("Completed", TaskStatus.COMPLETED)
        self.combo_status_filter.addItem("Failed", TaskStatus.FAILED)
        self.combo_status_filter.addItem("Cancelled", TaskStatus.CANCELLED)
        self.combo_status_filter.addItem("Interrupted", TaskStatus.INTERRUPTED)

        self.combo_type_filter = DropDownList()
        self.combo_type_filter.addItem("All Types", None)
        self.combo_type_filter.addItem("Merge", TaskType.MERGE)
        self.combo_type_filter.addItem("Cut", TaskType.CUT)

        self.btn_clear_history = QPushButton("Clear History")

        self.layout_filter.addWidget(self.txt_search, stretch=2)
        self.layout_filter.addWidget(self.combo_status_filter)
        self.layout_filter.addWidget(self.combo_type_filter)
        self.layout_filter.addWidget(self.btn_clear_history)
        self.layout_main.addLayout(self.layout_filter)

        # Table
        self.table_history = QTableWidget(0, 9)
        # Tab leaves the table (arrows move inside it); by default Tab went round its cells for good.
        self.table_history.setTabKeyNavigation(False)
        self.table_history.setWordWrap(False)  # a long label is cut at a letter, not before a whole word
        self.table_history.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table_history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table_history.verticalHeader().setVisible(False)
        header = self.table_history.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table_history.setColumnWidth(0, 50)   # #
        self.table_history.setColumnWidth(1, 140)  # Date / Time
        self.table_history.setColumnWidth(2, 75)   # Type
        self.table_history.setColumnWidth(3, 200)  # Source
        self.table_history.setColumnWidth(4, 150)  # Label / Title
        self.table_history.setColumnWidth(5, 75)   # Format
        self.table_history.setColumnWidth(6, 95)   # Status
        self.table_history.setColumnWidth(7, 80)   # Duration
        self.table_history.setColumnWidth(8, 320)  # Output file
        self.table_history.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.layout_main.addWidget(self.table_history)

        # Bottom actions
        self.layout_actions = QHBoxLayout()
        self.layout_actions.addStretch()

        self.btn_load_into_cut = QPushButton("Load into Cut")
        self.btn_open_file = QPushButton("Open File")
        self.btn_open_folder = QPushButton("Open Output Folder")
        self.btn_show_details = QPushButton("Show FFmpeg Command & Log")

        self.layout_actions.addWidget(self.btn_load_into_cut)
        self.layout_actions.addWidget(self.btn_open_file)
        self.layout_actions.addWidget(self.btn_open_folder)
        self.layout_actions.addWidget(self.btn_show_details)
        self.layout_main.addLayout(self.layout_actions)

    def _connect_signals(self) -> None:
        self.txt_search.textChanged.connect(self.refresh_history)
        self.combo_status_filter.currentIndexChanged.connect(self.refresh_history)
        self.combo_type_filter.currentIndexChanged.connect(self.refresh_history)
        self.btn_clear_history.clicked.connect(self._on_clear_history_clicked)

        self.btn_load_into_cut.clicked.connect(self._on_load_into_cut_clicked)
        self.btn_open_file.clicked.connect(self._on_open_file_clicked)
        self.btn_open_folder.clicked.connect(self._on_open_folder_clicked)
        self.btn_show_details.clicked.connect(self._on_show_details_clicked)
        self.table_history.itemSelectionChanged.connect(self._update_buttons_state)

    def _update_buttons_state(self) -> None:
        has_entries = len(self._displayed_entries) > 0
        selected = self._get_selected_entry()
        has_selection = selected is not None
        is_cut = selected is not None and selected.time_range is not None and bool(selected.input_paths)
        self.btn_load_into_cut.setEnabled(is_cut)
        self.btn_clear_history.setEnabled(has_entries)
        self.btn_open_file.setEnabled(has_selection)
        self.btn_open_folder.setEnabled(has_selection)
        self.btn_show_details.setEnabled(has_selection)

    def _get_selected_entry(self) -> HistoryEntry | None:
        row = self.table_history.currentRow()
        if 0 <= row < len(self._displayed_entries):
            return self._displayed_entries[row]
        return None

    def _range_text(self, entry: HistoryEntry) -> str:
        """"00:05:00 – 00:05:30 title", as in the Queue."""
        if not entry.time_range:
            return entry.label or "-"
        end = entry.time_range.end_seconds
        start_s = format_seconds_with_fraction(entry.time_range.start_seconds)
        end_s = format_seconds_with_fraction(end) if end is not None else self.tr("end of file")
        return f"{start_s} – {end_s} {entry.label or ''}".strip()

    def refresh_history(self) -> None:
        """Filters and reloads history table."""
        status = self.combo_status_filter.currentData()
        task_type = self.combo_type_filter.currentData()
        query = self.txt_search.text().strip()

        self._displayed_entries = self.history_service.filter_entries(
            status=status,
            task_type=task_type,
            search_query=query,
            shown_text=self._range_text,
        )

        selected_row = self.table_history.currentRow()
        self.table_history.setUpdatesEnabled(False)
        try:
            render_entries = self._displayed_entries[:500]
            self.table_history.setRowCount(0)
            self.table_history.setRowCount(len(render_entries))

            for row, entry in enumerate(render_entries):
                # 0: Index
                idx_item = QTableWidgetItem(f"{row + 1:02d}")
                idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table_history.setItem(row, 0, idx_item)

                # 1: Date & Time
                self.table_history.setItem(row, 1, QTableWidgetItem(entry.timestamp[:19].replace("T", " ")))

                # 2: Type
                type_str = self.tr("Merge") if entry.task_type == TaskType.MERGE else self.tr("Cut")
                self.table_history.setItem(row, 2, QTableWidgetItem(type_str))

                # 3: Source / Inputs
                if len(entry.input_paths) == 1:
                    src_str = entry.input_paths[0].name
                elif len(entry.input_paths) > 1:
                    count_str = format_file_count(len(entry.input_paths), self.tr)
                    src_str = f"{count_str} ({entry.input_paths[0].name}, ...)"
                else:
                    src_str = "-"
                src_item = QTableWidgetItem(src_str)
                src_item.setToolTip(src_str)
                self.table_history.setItem(row, 3, src_item)

                # 4: Range / Label
                label_str = self._range_text(entry)
                label_item = QTableWidgetItem(label_str)
                label_item.setToolTip(label_str)
                self.table_history.setItem(row, 4, label_item)

                # 5: Format
                self.table_history.setItem(row, 5, QTableWidgetItem(entry.output_format.upper()))

                # 6: Status
                status_item = QTableWidgetItem(self._format_status(entry.status))
                if entry.status == TaskStatus.COMPLETED:
                    status_item.setForeground(tone_color("success"))
                elif entry.status == TaskStatus.FAILED:
                    status_item.setForeground(tone_color("error"))
                elif entry.status == TaskStatus.CANCELLED:
                    status_item.setForeground(tone_color("warning"))
                self.table_history.setItem(row, 6, status_item)

                # 7: Exec Time
                exec_str = f"{entry.execution_time_sec:.2f}s" if entry.execution_time_sec > 0 else "<0.1s"
                self.table_history.setItem(row, 7, QTableWidgetItem(exec_str))

                # 8: Output file
                out_str = entry.output_path.name if entry.output_path else "-"
                out_item = QTableWidgetItem(out_str)
                if entry.output_path:
                    out_item.setToolTip(f"{entry.output_path.name}\n{entry.output_path}")
                self.table_history.setItem(row, 8, out_item)
        finally:
            self.table_history.setUpdatesEnabled(True)

        if 0 <= selected_row < len(self._displayed_entries):
            self.table_history.selectRow(selected_row)
        elif self._displayed_entries:
            self.table_history.selectRow(0)
        self._update_buttons_state()

    def _on_clear_history_clicked(self) -> None:
        if not self._displayed_entries:
            return
        res = QMessageBox.question(
            self,
            self.tr("Warning"),
            self.tr("Are you sure you want to clear all history?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if res == QMessageBox.StandardButton.Yes:
            self.history_service.clear_history()
            self.refresh_history()

    def _on_open_file_clicked(self) -> None:
        entry = self._get_selected_entry()
        if not entry:
            return
        if not entry.output_path or not quick_exists(entry.output_path, if_unknown=False):
            QMessageBox.warning(
                self,
                self.tr("File Not Found"),
                self.tr("Output file does not exist: {0}").format(entry.output_path),
            )
            return
        try:
            open_file_with_default_app(entry.output_path)
        except OPEN_ERRORS as e:
            logger.error("[HistoryView] Failed opening file %s: %s", entry.output_path, e)
            warn_could_not_open(self, entry.output_path, e)

    def _on_load_into_cut_clicked(self) -> None:
        entry = self._get_selected_entry()
        if not entry or entry.time_range is None or not entry.input_paths:
            return
        source = entry.input_paths[0]
        if not quick_exists(source, if_unknown=False):
            QMessageBox.warning(
                self,
                self.tr("File Not Found"),
                self.tr("The recording of this cut does not exist or is not available now: {0}").format(source),
            )
            return
        self.load_into_cut_requested.emit(entry)

    def _on_open_folder_clicked(self) -> None:
        entry = self._get_selected_entry()
        if not entry:
            return
        if not entry.output_path or not quick_exists(entry.output_path.parent, if_unknown=False):
            folder_path = entry.output_path.parent if entry.output_path else "None"
            QMessageBox.warning(
                self,
                self.tr("Folder Not Found"),
                self.tr("Output folder does not exist: {0}").format(folder_path),
            )
            return
        target = entry.output_path if quick_exists(entry.output_path, if_unknown=False) else entry.output_path.parent
        try:
            show_in_file_manager(target)
        except OPEN_ERRORS as e:
            logger.error("[HistoryView] Failed opening folder of %s: %s", target, e)
            warn_could_not_open(self, target, e, is_folder=True)

    def _on_item_double_clicked(self, item: QTableWidgetItem) -> None:
        self._on_open_folder_clicked()

    def _on_show_details_clicked(self) -> None:
        entry = self._get_selected_entry()
        if not entry:
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(self.tr("Task Details & Execution Log"))
        dlg.resize(800, 520)
        dlg_layout = QVBoxLayout(dlg)
        dlg_layout.setContentsMargins(18, 18, 18, 16)
        dlg_layout.setSpacing(10)

        # Command
        lbl_cmd = QLabel(self.tr("Command:"))
        lbl_cmd.setStyleSheet("font-weight: bold;")
        dlg_layout.addWidget(lbl_cmd)

        txt_cmd = QTextEdit()
        lbl_cmd.setBuddy(txt_cmd)  # the label is the name a screen reader reads
        txt_cmd.setReadOnly(True)
        txt_cmd.setPlainText(" ".join(entry.command) if entry.command else "-")
        txt_cmd.setMaximumHeight(80)
        dlg_layout.addWidget(txt_cmd)

        # Validation info
        lbl_val = QLabel(self.tr("Validation Results:"))
        lbl_val.setStyleSheet("font-weight: bold;")
        dlg_layout.addWidget(lbl_val)

        val_text = "-"
        if entry.validation_details:
            vd = entry.validation_details
            val_text = self.tr("Valid: {0} | Duration: {1} s | Samples: {2} | Size: {3} bytes").format(
                self.tr("yes") if vd.get("is_valid") else self.tr("no"),
                vd.get("duration"),
                vd.get("sample_count"),
                vd.get("size_bytes"),
            )
        if entry.verification_level:
            val_text += f" | {format_verification_badge(entry.verification_level, self.tr)}"
        dlg_layout.addWidget(QLabel(val_text))

        # Conversion Plan
        if entry.conversion_plan_text:
            lbl_plan = QLabel(self.tr("Conversion Plan:"))
            lbl_plan.setStyleSheet("font-weight: bold;")
            dlg_layout.addWidget(lbl_plan)

            txt_plan = QTextEdit()
            lbl_plan.setBuddy(txt_plan)  # the label is the name a screen reader reads
            txt_plan.setReadOnly(True)
            txt_plan.setPlainText(entry.conversion_plan_text)
            txt_plan.setMaximumHeight(100)
            dlg_layout.addWidget(txt_plan)

        # Stderr log
        lbl_log = QLabel(self.tr("Stderr Output Log:"))
        lbl_log.setStyleSheet("font-weight: bold;")
        dlg_layout.addWidget(lbl_log)

        txt_log = QTextEdit()
        lbl_log.setBuddy(txt_log)  # the label is the name a screen reader reads
        txt_log.setReadOnly(True)
        txt_log.setPlainText(entry.stderr_log if entry.stderr_log else "-")
        dlg_layout.addWidget(txt_log)

        # Buttons
        btn_row = QHBoxLayout()
        btn_copy = QPushButton(self.tr("Copy Command"))
        btn_copy.clicked.connect(lambda: txt_cmd.selectAll() or txt_cmd.copy())
        btn_close = QPushButton(self.tr("Close"))
        btn_close.clicked.connect(dlg.accept)

        btn_row.addWidget(btn_copy)
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        dlg_layout.addLayout(btn_row)

        dlg.exec()
        dlg.deleteLater()  # its parent would keep every opened copy until the program ends

    def _format_status(self, status: TaskStatus) -> str:
        if status == TaskStatus.COMPLETED:
            return self.tr("Completed")
        elif status == TaskStatus.FAILED:
            return self.tr("Failed")
        elif status == TaskStatus.CANCELLED:
            return self.tr("Cancelled")
        elif status == TaskStatus.INTERRUPTED:
            return self.tr("Interrupted")
        return status.value

    def changeEvent(self, event: QEvent) -> None:
        """Handles live language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Refreshes all texts dynamically."""
        self.txt_search.setAccessibleName(self.tr("Search History Filter"))
        self.combo_status_filter.setAccessibleName(self.tr("Filter by status"))
        self.combo_type_filter.setAccessibleName(self.tr("Filter by type"))
        self.table_history.setAccessibleName(self.tr("History of operations"))
        self.txt_search.setPlaceholderText(self.tr("Search history..."))
        self.combo_status_filter.blockSignals(True)
        self.combo_status_filter.setItemText(0, self.tr("All Statuses"))
        self.combo_status_filter.setItemText(1, self.tr("Completed"))
        self.combo_status_filter.setItemText(2, self.tr("Failed"))
        self.combo_status_filter.setItemText(3, self.tr("Cancelled"))
        self.combo_status_filter.setItemText(4, self.tr("Interrupted"))
        self.combo_status_filter.blockSignals(False)

        self.combo_type_filter.blockSignals(True)
        self.combo_type_filter.setItemText(0, self.tr("All Types"))
        self.combo_type_filter.setItemText(1, self.tr("Merge"))
        self.combo_type_filter.setItemText(2, self.tr("Cut"))
        self.combo_type_filter.blockSignals(False)

        self.btn_clear_history.setText(self.tr("Clear History"))
        self.btn_load_into_cut.setText(self.tr("Load into Cut"))
        self.btn_load_into_cut.setToolTip(
            self.tr("Puts the recording, the range and the label of this cut into the Cut tab, to correct them and cut again.")
        )
        self.btn_open_file.setText(self.tr("Open File"))
        self.btn_open_folder.setText(self.tr("Open Output Folder"))
        tr_det = self.tr("Show FFmpeg Command & Log")
        self.btn_show_details.setText(with_visible_ampersand(tr_det))

        headers = [
            self.tr("#"),
            self.tr("Date & Time"),
            self.tr("Type"),
            self.tr("Source"),
            self.tr("Range / Description"),
            self.tr("Format"),
            self.tr("Status"),
            self.tr("Exec Time"),
            self.tr("Output File"),
        ]
        self.table_history.setHorizontalHeaderLabels(headers)
        fit_columns(self.table_history, {
            1: ("2000-00-00 00:00:00",),
            2: (self.tr("Merge"), self.tr("Cut")),
            4: ("00:00:00 – 00:00:00 " + self.tr("Label"), "00:00:00.000 – 00:00:00.000"),
            6: [self._format_status(status) for status in TaskStatus],
        })
        self.refresh_history()
