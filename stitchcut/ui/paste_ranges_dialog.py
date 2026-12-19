"""Dialog for batch pasting and previewing slicing ranges."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QModelIndex, QPersistentModelIndex, Qt, QTimer
from PySide6.QtGui import QResizeEvent, QTextCursor
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from stitchcut.core.filename_utils import (
    CUT_TEMPLATE_TOKENS,
    effective_cut_template,
    label_for_name,
    render_cut_filename_template,
    unknown_cut_template_tokens,
)
from stitchcut.core.models import TimeRange
from stitchcut.core.time_utils import (
    ParsedRangeLine,
    RangeWarning,
    RangeWarningCode,
    overlapping_range_numbers,
    format_seconds_with_fraction,
    parse_range_lines,
)
from stitchcut.i18n.catalog import format_range_count, with_visible_ampersand
from stitchcut.ui.drop_down import DropDownList
from stitchcut.ui.table_columns import fit_columns
from stitchcut.ui.theme import set_tone, tone_color

logger = logging.getLogger(__name__)

# Up to this many lines the preview follows every key; above it, it waits for a pause in typing.
_LIVE_PREVIEW_MAX_LINES = 200
_PREVIEW_PAUSE_MS = 300
_NAME_COLUMN_WIDTH = 300


class _ElideAtTheEnd(QStyledItemDelegate):
    """A sentence that does not fit loses its end; without the middle it could not be read."""

    def initStyleOption(self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> None:
        super().initStyleOption(option, index)
        option.textElideMode = Qt.TextElideMode.ElideRight


class PasteRangesDialog(QDialog):
    """Batch range pasting dialog with live syntax parsing and table preview."""

    def __init__(
        self,
        source_path: Path | None = None,
        total_duration: float | None = None,
        template: str = "{source}_{start}-{end}",
        target_ext: str = "wav",
        initial_text: str = "",
        parent: QWidget | None = None,
        plan_output_names: Callable[[list[TimeRange], str], list[list[str]]] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Paste Range List")
        self.resize(950, 600)
        self.setModal(True)

        self.source_path = source_path or Path("source.wav")
        self.total_duration = total_duration
        self.template = template
        self.target_ext = target_ext
        # Gives the real file names of the ranges (all chosen formats, names already taken).
        self._plan_output_names = plan_output_names

        self.parsed_ranges: list[TimeRange] = []
        self.run_now = False

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(_PREVIEW_PAUSE_MS)
        self._preview_timer.timeout.connect(self._on_text_changed)

        self._init_ui()
        self._select_initial_template(template)
        if initial_text:
            # With the cursor in an empty last line: a list pasted now must not join an old line.
            self.txt_ranges_input.setPlainText(initial_text.rstrip("\n") + "\n")
            self.txt_ranges_input.moveCursor(QTextCursor.MoveOperation.End)
        self.retranslate_ui()
        self._on_text_changed()

    def _init_ui(self) -> None:
        self.layout_main = QVBoxLayout(self)
        self.layout_main.setContentsMargins(18, 18, 18, 16)
        self.layout_main.setSpacing(12)

        # Help description
        self.lbl_help = QLabel()
        self.lbl_help.setWordWrap(True)
        set_tone(self.lbl_help, "muted", "font-size: 9pt;")
        self.layout_main.addWidget(self.lbl_help)

        # Splitter between text input and preview table
        self.splitter = QSplitter(Qt.Orientation.Vertical, self)

        # Top: Text editor
        self.widget_input = QWidget(self)
        self.layout_input = QVBoxLayout(self.widget_input)
        self.layout_input.setContentsMargins(0, 0, 0, 0)
        self.layout_input.setSpacing(6)

        self.lbl_input_title = QLabel()
        self.lbl_input_title.setStyleSheet("font-weight: 600;")
        self.layout_input.addWidget(self.lbl_input_title)

        self.txt_ranges_input = QTextEdit()
        # Tab goes to the next control; a tab in pasted text still comes in with the paste.
        self.txt_ranges_input.setTabChangesFocus(True)
        self.txt_ranges_input.setAccessibleName(self.tr("Ranges Input Text"))
        self.txt_ranges_input.setPlaceholderText(
            self.tr("00:01:00 - 00:02:30 Intro\nstart - 04:53:25 First part\n01:05:35 - end Outro")
        )
        self.txt_ranges_input.textChanged.connect(self._on_input_edited)
        self.layout_input.addWidget(self.txt_ranges_input)
        self.splitter.addWidget(self.widget_input)

        # Bottom: Preview table
        self.widget_preview = QWidget(self)
        self.layout_preview = QVBoxLayout(self.widget_preview)
        self.layout_preview.setContentsMargins(0, 0, 0, 0)
        self.layout_preview.setSpacing(6)

        self.layout_preview_header = QHBoxLayout()
        self.lbl_preview_title = QLabel()
        self.lbl_preview_title.setStyleSheet("font-weight: 600;")
        self.layout_preview_header.addWidget(self.lbl_preview_title)
        self.layout_preview_header.addStretch()

        self.lbl_template = QLabel("Naming Template:")
        self.combo_template = DropDownList()
        self.lbl_template.setBuddy(self.combo_template)  # the label is the name a screen reader reads
        self.combo_template.addItem("{source}_{start}-{end}_{label}", "auto")
        self.combo_template.addItem("{index}_{label}_{start}-{end}", "{index}_{label}_{start}-{end}")
        self.combo_template.addItem("{label}_{start}-{end}", "{label}_{start}-{end}")
        self.combo_template.addItem("{source}_{index}", "{source}_{index}")
        self.combo_template.addItem("Custom Pattern", "custom")

        self.txt_custom_template = QLineEdit()
        self.txt_custom_template.setAccessibleName(self.tr("Custom Naming Template Pattern"))
        self.txt_custom_template.setPlaceholderText(self.tr("e.g. {source}_{start}-{end}_{label}"))
        self.txt_custom_template.setVisible(False)

        self.combo_template.currentIndexChanged.connect(self._on_template_changed)
        self.txt_custom_template.textChanged.connect(self._on_text_changed)

        self.layout_preview_header.addWidget(self.lbl_template)
        self.layout_preview_header.addWidget(self.combo_template)
        self.layout_preview_header.addWidget(self.txt_custom_template)

        self.layout_preview.addLayout(self.layout_preview_header)

        self.table_preview = QTableWidget(0, 7)
        # Tab leaves the table (arrows move inside it); by default Tab went round its cells for good.
        self.table_preview.setTabKeyNavigation(False)
        self.lbl_preview_title.setBuddy(self.table_preview)  # the label is the name a screen reader reads
        self.table_preview.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table_preview.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # A long name loses its middle, not its end: the times and the label are there.  With word
        # wrap on, a name with spaces showed only its first words.  The tooltip has all of it.
        self.table_preview.setWordWrap(False)
        self.table_preview.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table_preview.setItemDelegateForColumn(6, _ElideAtTheEnd(self.table_preview))  # the status
        self.table_preview.verticalHeader().setVisible(False)
        header = self.table_preview.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table_preview.setColumnWidth(0, 50)   # #
        self.table_preview.setColumnWidth(1, 95)   # Start Time
        self.table_preview.setColumnWidth(2, 95)   # End Time
        self.table_preview.setColumnWidth(3, 85)   # Duration
        self.table_preview.setColumnWidth(4, 120)  # Label
        self.table_preview.setColumnWidth(5, _NAME_COLUMN_WIDTH)  # Output Filename
        self.table_preview.setColumnWidth(6, 120)  # Status
        self.layout_preview.addWidget(self.table_preview)
        self.splitter.addWidget(self.widget_preview)

        self.splitter.setSizes([200, 320])
        self.layout_main.addWidget(self.splitter)

        # Status summary label
        self.lbl_status_summary = QLabel()
        set_tone(self.lbl_status_summary, "accent", "font-size: 9pt;")
        self.layout_main.addWidget(self.lbl_status_summary)

        # Button row
        self.layout_buttons = QHBoxLayout()
        self.layout_buttons.addStretch()

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        self.layout_buttons.addWidget(self.btn_cancel)

        self.btn_add_to_queue = QPushButton("Add to Queue")
        self.btn_add_to_queue.setProperty("secondary", True)
        self.btn_add_to_queue.clicked.connect(self._on_add_to_queue_clicked)
        self.layout_buttons.addWidget(self.btn_add_to_queue)

        self.btn_cut_now = QPushButton("Add & Cut Now")
        self.btn_cut_now.setProperty("primary", True)
        self.btn_cut_now.clicked.connect(self._on_cut_now_clicked)
        self.layout_buttons.addWidget(self.btn_cut_now)

        self.layout_main.addLayout(self.layout_buttons)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """A wider window gives its room to the file names, not to the stretched last column."""
        super().resizeEvent(event)
        if event.oldSize().width() > 0:
            width = self.table_preview.columnWidth(5) + event.size().width() - event.oldSize().width()
            self.table_preview.setColumnWidth(5, max(width, _NAME_COLUMN_WIDTH))

    def _on_template_changed(self) -> None:
        is_custom = self.combo_template.currentData() == "custom"
        self.txt_custom_template.setVisible(is_custom)
        self._on_text_changed()

    def _on_input_edited(self) -> None:
        """A short list follows every key; a long one waits for a pause, so typing stays smooth."""
        if self.txt_ranges_input.document().blockCount() <= _LIVE_PREVIEW_MAX_LINES:
            self._preview_timer.stop()
            self._on_text_changed()
        else:
            self._preview_timer.start()

    def _bring_preview_up_to_date(self) -> None:
        if self._preview_timer.isActive():
            self._preview_timer.stop()
            self._on_text_changed()

    def _on_text_changed(self) -> None:
        """Parses the text: every line of the text gets its own row and status."""
        lines = parse_range_lines(self.txt_ranges_input.toPlainText(), total_duration=self.total_duration)
        ranges = [line.time_range for line in lines if line.time_range is not None]
        self.parsed_ranges = ranges

        self.table_preview.setUpdatesEnabled(False)
        self.table_preview.setRowCount(0)
        self.table_preview.setRowCount(len(lines))

        overlapping = overlapping_range_numbers(ranges)
        output_names = self._output_names(ranges)
        beyond_end_rows: list[int] = []
        bad_line_count = 0
        range_number = 0

        for row, line in enumerate(lines):
            tr = line.time_range
            if tr is None:
                bad_line_count += 1
                self._fill_unusable_line_row(row, line)
                continue
            range_number += 1

            # 0: Index
            item_idx = QTableWidgetItem(f"{range_number:02d}")
            item_idx.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table_preview.setItem(row, 0, item_idx)

            # 1: From
            # With the fraction when there is one, like the file name next to it (0.9-1.0 s
            # was shown as 00:00:00-00:00:01 lasting 00:00:00).
            start_str = format_seconds_with_fraction(tr.start_seconds)
            self.table_preview.setItem(row, 1, QTableWidgetItem(start_str))

            # 2: To
            end = self.total_duration if tr.is_to_end or tr.end_seconds is None else tr.end_seconds
            end_str = format_seconds_with_fraction(end) if end is not None else "end"
            self.table_preview.setItem(row, 2, QTableWidgetItem(end_str))

            # 3: Duration
            dur = tr.get_duration(self.total_duration)
            dur_str = format_seconds_with_fraction(dur) if dur is not None else "-"
            self.table_preview.setItem(row, 3, QTableWidgetItem(dur_str))

            # 4: Label
            self.table_preview.setItem(row, 4, QTableWidgetItem(tr.label or ""))

            # 5: Filename preview
            fname = ", ".join(output_names[range_number - 1])
            fname_item = QTableWidgetItem(fname)
            fname_item.setToolTip(fname)
            self.table_preview.setItem(row, 5, fname_item)

            # 6: Warnings
            row_warnings = [self._format_warning(line.warning)] if line.warning else []
            if range_number in overlapping:
                row_warnings.append(self.tr("Overlap with another range"))
            if self._is_beyond_end(tr):
                beyond_msg = self.tr("End time is beyond file duration")
                if beyond_msg not in row_warnings:
                    row_warnings = [beyond_msg, *row_warnings]
                beyond_end_rows.append(range_number)
            warn_str = "; ".join(row_warnings) if row_warnings else self.tr("Range is valid")
            warn_item = QTableWidgetItem(warn_str)
            warn_item.setToolTip(warn_str)
            if row_warnings:
                warn_item.setForeground(tone_color("warning"))
            else:
                warn_item.setForeground(tone_color("success"))
            self.table_preview.setItem(row, 6, warn_item)
        self.table_preview.setUpdatesEnabled(True)

        summary = [self.tr("{0} to cut").format(format_range_count(len(ranges), self.tr))]
        if bad_line_count:
            summary.append(self.tr("lines with errors will be skipped and left here to correct ({0})").format(bad_line_count))
        if overlapping:
            summary.append(self.tr("overlapping ranges ({0})").format(len(overlapping)))
        self.lbl_status_summary.setText(", ".join(summary))
        set_tone(self.lbl_status_summary, "warning" if bad_line_count else "accent", "font-size: 9pt;")

        # A range past the end of the file, or a pattern with a token nobody fills, would only
        # produce failed tasks or wrong names: block it here, before anything is queued.
        unknown = unknown_cut_template_tokens(self.get_selected_template()) if self.combo_template.currentData() == "custom" else []
        can_cut = len(ranges) > 0 and not beyond_end_rows and not unknown
        self.btn_add_to_queue.setEnabled(can_cut)
        self.btn_cut_now.setEnabled(can_cut)
        if unknown:
            known = ", ".join(f"{{{t}}}" for t in CUT_TEMPLATE_TOKENS if t != "idx")
            self.lbl_status_summary.setText(
                self.tr("Unknown token in the naming pattern: {0}. Available: {1}.").format(", ".join(unknown), known)
            )
            set_tone(self.lbl_status_summary, "error", "font-size: 9pt; font-weight: bold;")
        if beyond_end_rows:
            rows = ", ".join(f"{r:02d}" for r in beyond_end_rows)
            self.lbl_status_summary.setText(
                f"{self.lbl_status_summary.text()} - {self.tr('Range extends beyond file duration')}: {rows}"
            )

    def lines_with_errors(self) -> str:
        """The lines that gave no range, as they were typed."""
        lines = parse_range_lines(self.txt_ranges_input.toPlainText(), total_duration=self.total_duration)
        return "\n".join(line.text for line in lines if line.time_range is None)

    def _output_names(self, ranges: list[TimeRange]) -> list[list[str]]:
        """File names each range will give, for the template selected right now."""
        template = self.get_selected_template()
        if self._plan_output_names is not None:
            return self._plan_output_names(ranges, template)
        return [
            [
                render_cut_filename_template(
                    template=effective_cut_template(template, bool(label_for_name(tr.label))),
                    source_path=self.source_path,
                    index=i + 1,
                    time_range=tr,
                    target_ext=self.target_ext,
                    sound_end=self.total_duration,
                )
            ]
            for i, tr in enumerate(ranges)
        ]

    def _select_initial_template(self, template: str | None) -> None:
        """Starts with the template of the Cut tab; the default of both adds the label, if there is one."""
        if template in (None, "", "auto", "{source}_{start}-{end}"):
            return
        index = self.combo_template.findData(template)
        if index >= 0:
            self.combo_template.setCurrentIndex(index)
            return
        self.combo_template.setCurrentIndex(self.combo_template.findData("custom"))
        self.txt_custom_template.setText(template)

    def _fill_unusable_line_row(self, row: int, line: ParsedRangeLine) -> None:
        """Shows a line that gives no range: its text and why, in place of the range."""
        for column in (0, 1, 2, 3):
            item = QTableWidgetItem("—")
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table_preview.setItem(row, column, item)
        self.table_preview.setItem(row, 4, QTableWidgetItem(""))
        text_item = QTableWidgetItem(line.text)
        text_item.setToolTip(line.text)
        self.table_preview.setItem(row, 5, text_item)
        reason = self._format_warning(line.warning) if line.warning else self.tr("Invalid format")
        status_item = QTableWidgetItem(reason)
        # The cell is narrow, so the example of a right line is in its tooltip.
        status_item.setToolTip(f"{reason}\n{self.tr('Write it like this: 00:10:00 - 00:20:00 description')}")
        status_item.setForeground(tone_color("error"))
        self.table_preview.setItem(row, 6, status_item)

    # Tolerance for the end of the file (container vs. stream rounding), as in CutView.
    _END_TOLERANCE_SEC = 0.05

    def _is_beyond_end(self, tr: TimeRange) -> bool:
        if not self.total_duration or self.total_duration <= 0:
            return False  # duration unknown: nothing to compare against
        if tr.start_seconds >= self.total_duration:
            return True
        return tr.end_seconds is not None and tr.end_seconds > self.total_duration + self._END_TOLERANCE_SEC

    def _format_warning(self, warning: RangeWarning) -> str:
        """Translates a RangeWarning code into a localized string."""
        if warning.code == RangeWarningCode.EXCEEDS_DURATION:
            return self.tr("End time is beyond file duration")
        elif warning.code == RangeWarningCode.OVERLAPPING_RANGE:
            return self.tr("Overlap with another range")
        elif warning.code == RangeWarningCode.DUPLICATE_RANGE:
            return self.tr("Duplicate range")
        elif warning.code == RangeWarningCode.INVERTED_RANGE:
            return self.tr("End time must be after start time")
        elif warning.code == RangeWarningCode.INVALID_START_TIME:
            return self.tr("Invalid start time")
        elif warning.code == RangeWarningCode.INVALID_END_TIME:
            return self.tr("Invalid end time")
        elif warning.code == RangeWarningCode.NEGATIVE_TIME:
            return self.tr("Negative time")
        elif warning.code == RangeWarningCode.UNPARSABLE_LINE:
            return self.tr("Invalid format")
        elif warning.code == RangeWarningCode.AMBIGUOUS_LINE:
            return self.tr("Ambiguous line: more than one possible range")
        return self.tr(warning.code.value)

    def get_selected_template(self) -> str:
        """Returns the effective naming template chosen in the dialog."""
        chosen = self.combo_template.currentData() if hasattr(self, "combo_template") else "auto"
        if chosen == "custom":
            return self.txt_custom_template.text().strip() or "auto"
        return chosen or "auto"

    def _on_add_to_queue_clicked(self) -> None:
        self._bring_preview_up_to_date()
        if self.btn_add_to_queue.isEnabled():
            self.run_now = False
            self.accept()

    def _on_cut_now_clicked(self) -> None:
        self._bring_preview_up_to_date()
        if self.btn_cut_now.isEnabled():
            self.run_now = True
            self.accept()

    def changeEvent(self, event: QEvent) -> None:
        """Handles live language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Refreshes all texts dynamically."""
        self.setWindowTitle(self.tr("Paste Range List"))
        self.lbl_help.setText(
            self.tr("One range per line: the start time, a dash, the end time. Write only the times, without words such as from and to. 00:10:00 is ten minutes, 00:10 is ten seconds.\nInstead of a time you can write start (the beginning of the recording) or end (its end). The text after the times is the label: your own description, added to the file name. Examples:\n00:01:00 - 00:02:30 Intro\nstart - 04:53:25 First part\n01:05:35 - end Summary")
        )
        self.lbl_input_title.setText(self.tr("Paste Range List"))
        self.lbl_preview_title.setText(self.tr("Parsed Ranges Preview:"))
        self.lbl_template.setText(self.tr("Naming Template:"))
        self.combo_template.blockSignals(True)
        self.combo_template.setItemText(self.combo_template.findData("custom"), self.tr("Custom Pattern"))
        self.combo_template.blockSignals(False)

        headers = [
            self.tr("#"),
            self.tr("From"),
            self.tr("To"),
            self.tr("Duration"),
            self.tr("Label"),
            self.tr("Generated Filename"),
            self.tr("Warnings / Status"),
        ]
        self.table_preview.setHorizontalHeaderLabels(headers)
        self.table_preview.horizontalHeaderItem(4).setToolTip(
            self.tr("Your own description of the cut. It becomes a part of the file name.")
        )
        fit_columns(self.table_preview)

        self.btn_cancel.setText(self.tr("Cancel"))
        self.btn_add_to_queue.setText(self.tr("Add to Queue"))
        tr_cut = self.tr("Add & Cut Now")
        self.btn_cut_now.setText(with_visible_ampersand(tr_cut))
        self.txt_ranges_input.setAccessibleName(self.tr("Ranges Input Text"))
        self.txt_ranges_input.setPlaceholderText(
            self.tr("00:01:00 - 00:02:30 Intro\nstart - 04:53:25 First part\n01:05:35 - end Outro")
        )
        self.txt_custom_template.setAccessibleName(self.tr("Custom Naming Template Pattern"))
        self.txt_custom_template.setPlaceholderText(self.tr("e.g. {source}_{start}-{end}_{label}"))
        self._on_text_changed()
