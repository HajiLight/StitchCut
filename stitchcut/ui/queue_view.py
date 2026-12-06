"""Queue management and execution control tab."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from stitchcut.core.models import TaskItem, TaskStatus, TaskType
from stitchcut.core.paths import quick_exists
from stitchcut.core.process_utils import run_off_gui_thread
from stitchcut.core.time_utils import format_seconds_with_fraction
from stitchcut.i18n.catalog import format_file_count, with_visible_ampersand
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from stitchcut.services.os_utils import show_in_file_manager
from stitchcut.ui.error_display import OPEN_ERRORS, warn_could_not_open
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.layouts.flow_layout import FlowLayout
from stitchcut.ui.table_columns import fit_columns
from stitchcut.ui.theme import tone_color

logger = logging.getLogger(__name__)


def _range_time(seconds: float) -> str:
    """HH:MM:SS, with milliseconds when the time has them."""
    return format_seconds_with_fraction(seconds)


class QueueView(QWidget):
    """View presenting active, pending, and completed tasks in the FIFO execution queue."""

    def __init__(
        self,
        queue_manager: QueueManager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.queue_manager = queue_manager

        self._init_ui()
        self._connect_signals()
        self.retranslate_ui()
        self._refresh_table()

    def _init_ui(self) -> None:
        self.layout_main = QVBoxLayout(self)
        self.layout_main.setContentsMargins(16, 16, 16, 16)
        self.layout_main.setSpacing(12)

        # Toolbar: wraps to the next row, so no button is ever cut in a narrow window.
        self.layout_toolbar = FlowLayout()
        self.btn_start_queue = QPushButton("Start Queue")
        self.btn_start_queue.setProperty("primary", True)
        self.btn_pause_queue = QPushButton("Pause Queue")
        self.btn_cancel_task = QPushButton("Cancel Current")
        self.btn_retry_task = QPushButton("Retry Task")
        self.btn_move_up = QPushButton("Move Up")
        self.btn_move_down = QPushButton("Move Down")
        self.btn_remove_task = QPushButton("Remove Task")
        self.btn_clear_finished = QPushButton("Clear Finished")

        self.layout_toolbar.addWidget(self.btn_start_queue)
        self.layout_toolbar.addWidget(self.btn_pause_queue)
        self.layout_toolbar.addWidget(self.btn_cancel_task)
        self.layout_toolbar.addWidget(self.btn_retry_task)
        self.layout_toolbar.addWidget(self.btn_move_up)
        self.layout_toolbar.addWidget(self.btn_move_down)
        self.layout_toolbar.addWidget(self.btn_remove_task)
        self.layout_toolbar.addWidget(self.btn_clear_finished)

        self.btn_open_output_dir = QPushButton("Open Output Folder")
        self.btn_show_command = QPushButton("Show FFmpeg Command & Log")
        self.layout_toolbar.addWidget(self.btn_open_output_dir)
        self.layout_toolbar.addWidget(self.btn_show_command)

        self.layout_main.addLayout(self.layout_toolbar)

        # Table
        self.table_queue = QTableWidget(0, 8)
        # Tab leaves the table (arrows move inside it); by default Tab went round its cells for good.
        self.table_queue.setTabKeyNavigation(False)
        self.table_queue.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table_queue.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table_queue.verticalHeader().setVisible(False)
        header = self.table_queue.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table_queue.setColumnWidth(0, 50)   # #
        self.table_queue.setColumnWidth(1, 80)   # Type
        self.table_queue.setColumnWidth(2, 220)  # Source
        self.table_queue.setColumnWidth(3, 220)  # Range / Description
        self.table_queue.setColumnWidth(4, 90)   # Format
        self.table_queue.setColumnWidth(5, 100)  # Status
        self.table_queue.setColumnWidth(6, 90)   # Progress
        self.table_queue.setColumnWidth(7, 340)  # Output file
        self.table_queue.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.layout_main.addWidget(self.table_queue)

    def _connect_signals(self) -> None:
        self.btn_start_queue.clicked.connect(self.queue_manager.start_queue)
        self.btn_pause_queue.clicked.connect(self.queue_manager.pause_queue)
        self.btn_cancel_task.clicked.connect(self.queue_manager.cancel_current_task)
        self.btn_retry_task.clicked.connect(self._on_retry_task_clicked)
        self.btn_move_up.clicked.connect(self._on_move_up_clicked)
        self.btn_move_down.clicked.connect(self._on_move_down_clicked)
        self.btn_remove_task.clicked.connect(self._on_remove_task_clicked)
        self.btn_clear_finished.clicked.connect(self.queue_manager.clear_finished_tasks)
        self.btn_open_output_dir.clicked.connect(self._on_open_output_dir_clicked)
        self.btn_show_command.clicked.connect(self._on_show_command_clicked)

        self.table_queue.itemSelectionChanged.connect(self._update_controls_state)
        self.queue_manager.queue_state_changed.connect(self._refresh_table)
        self.queue_manager.task_progress.connect(self._on_task_progress)

    def _get_selected_task(self) -> TaskItem | None:
        tasks = self.queue_manager.get_tasks()
        if not tasks:
            return None
        row = self.table_queue.currentRow()
        if 0 <= row < len(tasks):
            return tasks[row]
        selected_rows = self.table_queue.selectionModel().selectedRows() if self.table_queue.selectionModel() else []
        if selected_rows:
            r = selected_rows[0].row()
            if 0 <= r < len(tasks):
                return tasks[r]
        # Fallback: if only 1 task, return it
        if len(tasks) == 1:
            self.table_queue.selectRow(0)
            return tasks[0]
        # Fallback: return running task or last completed/failed task or last task
        for idx, t in enumerate(tasks):
            if t.status == TaskStatus.RUNNING:
                self.table_queue.selectRow(idx)
                return t
        for idx in range(len(tasks) - 1, -1, -1):
            if tasks[idx].status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                self.table_queue.selectRow(idx)
                return tasks[idx]
        self.table_queue.selectRow(len(tasks) - 1)
        return tasks[-1]

    def _on_retry_task_clicked(self) -> None:
        task = self._get_selected_task()
        if task:
            self.queue_manager.retry_task(task.task_id)

    def _on_move_up_clicked(self) -> None:
        task = self._get_selected_task()
        if task:
            row = self.table_queue.currentRow()
            if self.queue_manager.move_task_up(task.task_id):
                self.table_queue.selectRow(max(0, row - 1))

    def _on_move_down_clicked(self) -> None:
        task = self._get_selected_task()
        if task:
            row = self.table_queue.currentRow()
            if self.queue_manager.move_task_down(task.task_id):
                self.table_queue.selectRow(min(len(self.queue_manager.get_tasks()) - 1, row + 1))

    def _on_remove_task_clicked(self) -> None:
        task = self._get_selected_task()
        if task:
            self.queue_manager.remove_task(task.task_id)

    def _on_open_output_dir_clicked(self) -> None:
        task = self._get_selected_task()
        if not task:
            return
        out_p = task.output_path
        if not out_p:
            if task.merge_config:
                out_p = task.merge_config.output_path
            elif task.cut_config:
                out_p = task.cut_config.output_path

        if out_p:
            target = out_p if quick_exists(out_p, if_unknown=False) else out_p.parent
            if not quick_exists(target, if_unknown=False):
                target = Path.home()
            try:
                show_in_file_manager(target)
            except OPEN_ERRORS as e:
                logger.error("[QueueView] Failed opening folder of %s: %s", target, e)
                warn_could_not_open(self, target, e, is_folder=True)

    def _on_item_double_clicked(self, item: QTableWidgetItem) -> None:
        self._on_open_output_dir_clicked()

    def _preview_command(self, task: TaskItem) -> list[str]:
        """Runs on a worker thread: touches no widget."""
        built = None
        if task.task_type == TaskType.MERGE and task.merge_config:
            built = build_merge_command(task.merge_config, temp_dir=self.queue_manager.config_dir)
        elif task.task_type == TaskType.CUT and task.cut_config:
            built = build_cut_command(task.cut_config, temp_dir=self.queue_manager.config_dir)
        if built is None:
            return []
        if built.concat_file_path is not None:
            built.concat_file_path.unlink(missing_ok=True)
        return list(built.args)

    def _on_show_command_clicked(self) -> None:
        task = self._get_selected_task()
        if not task:
            return

        cmd_list = list(task.ffmpeg_command)
        if not cmd_list:
            # Preview only: the command is built to be shown, never run, so the list
            # file it writes (concat_*.txt / filter script / ffmetadata of a cover) is removed right away.  Building it
            # starts ffprobe for every input, so it runs off the window's thread.
            self.btn_show_command.setEnabled(False)
            try:
                cmd_list = run_off_gui_thread(self._preview_command, task)
            except (OSError, ValueError, RuntimeError) as e:
                logger.warning("Could not build a command preview for task %s: %s", task.task_id, e)
                cmd_list = []
            finally:
                self._update_controls_state()

        dlg = QDialog(self)
        dlg.setWindowTitle(self.tr("Task Details & Execution Log"))
        dlg.resize(750, 480)
        dlg_layout = QVBoxLayout(dlg)
        dlg_layout.setContentsMargins(18, 18, 18, 16)
        dlg_layout.setSpacing(10)

        lbl_cmd = QLabel(self.tr("Command:"))
        lbl_cmd.setStyleSheet("font-weight: bold;")
        dlg_layout.addWidget(lbl_cmd)

        txt_cmd = QTextEdit()
        lbl_cmd.setBuddy(txt_cmd)  # the label is the name a screen reader reads
        txt_cmd.setReadOnly(True)
        txt_cmd.setPlainText(" ".join(cmd_list) if cmd_list else "-")
        txt_cmd.setMaximumHeight(80)
        dlg_layout.addWidget(txt_cmd)

        if task.conversion_plan_text:
            lbl_plan = QLabel(self.tr("Conversion Plan:"))
            lbl_plan.setStyleSheet("font-weight: bold;")
            dlg_layout.addWidget(lbl_plan)

            txt_plan = QTextEdit()
            lbl_plan.setBuddy(txt_plan)  # the label is the name a screen reader reads
            txt_plan.setReadOnly(True)
            txt_plan.setPlainText(task.conversion_plan_text)
            txt_plan.setMaximumHeight(90)
            dlg_layout.addWidget(txt_plan)

        lbl_log = QLabel(self.tr("Stderr Output Log:"))
        lbl_log.setStyleSheet("font-weight: bold;")
        dlg_layout.addWidget(lbl_log)

        txt_log = QTextEdit()
        lbl_log.setBuddy(txt_log)  # the label is the name a screen reader reads
        txt_log.setReadOnly(True)
        txt_log.setPlainText(task.stderr_log if task.stderr_log else "-")
        dlg_layout.addWidget(txt_log)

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

    def _refresh_table(self) -> None:
        tasks = self.queue_manager.get_tasks()
        selected_row = self.table_queue.currentRow()

        self.table_queue.setRowCount(0)
        self.table_queue.setRowCount(len(tasks))

        for row, t in enumerate(tasks):
            # 0: Index
            idx_item = QTableWidgetItem(f"{row + 1:02d}")
            idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table_queue.setItem(row, 0, idx_item)

            # 1: Type
            type_str = self.tr("Merge") if t.task_type == TaskType.MERGE else self.tr("Cut")
            self.table_queue.setItem(row, 1, QTableWidgetItem(type_str))

            # 2: Source
            source_text = t.source_description
            if t.task_type == TaskType.MERGE:
                raw_count = t.source_description.strip("[] ")
                if raw_count.isdigit():
                    source_text = f"{self.tr('Merge')} ({format_file_count(int(raw_count), self.tr)})"
            elif t.cut_config is not None:
                source_text = t.cut_config.source_path.name
            src_item = QTableWidgetItem(source_text)
            src_item.setToolTip(source_text)
            self.table_queue.setItem(row, 2, src_item)

            # 3: Range / Description: what is cut, or which files are merged.  The name of
            # the result has its own column (it can change when the name is taken).
            range_text = self._range_or_description(t)
            target_item = QTableWidgetItem(range_text)
            target_item.setToolTip(range_text)
            self.table_queue.setItem(row, 3, target_item)

            # 4: Format
            fmt_str = "-"
            if t.task_type == TaskType.MERGE and t.merge_config:
                fmt_str = t.merge_config.output_path.suffix.lstrip(".").upper()
            elif t.task_type == TaskType.CUT and t.cut_config:
                fmt_str = t.cut_config.output_path.suffix.lstrip(".").upper()
            self.table_queue.setItem(row, 4, QTableWidgetItem(fmt_str))

            # 5: Status
            status_item = QTableWidgetItem(self._format_status(t.status))
            if t.status == TaskStatus.COMPLETED:
                status_item.setForeground(tone_color("success"))
            elif t.status == TaskStatus.FAILED:
                status_item.setForeground(tone_color("error"))
            elif t.status == TaskStatus.RUNNING:
                status_item.setForeground(tone_color("accent"))
            elif t.status == TaskStatus.INTERRUPTED:
                status_item.setForeground(tone_color("warning"))
            self.table_queue.setItem(row, 5, status_item)

            # 6: Progress
            pct = int(t.progress * 100)
            prog_item = QTableWidgetItem(f"{pct}%")
            prog_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table_queue.setItem(row, 6, prog_item)

            # 7: Output file
            out_p = t.output_path or (
                t.merge_config.output_path if t.merge_config else (
                    t.cut_config.output_path if t.cut_config else None
                )
            )
            out_str = out_p.name if out_p else "-"
            out_item = QTableWidgetItem(out_str)
            if out_p:
                out_item.setToolTip(f"{out_p.name}\n{out_p}")
            self.table_queue.setItem(row, 7, out_item)

        if 0 <= selected_row < len(tasks):
            self.table_queue.selectRow(selected_row)
        elif tasks:
            self.table_queue.selectRow(0)

        self._update_controls_state()

    def _on_task_progress(self, task_id: str, progress: float) -> None:
        tasks = self.queue_manager.get_tasks()
        for row, t in enumerate(tasks):
            if t.task_id == task_id:
                pct = int(progress * 100)
                item = self.table_queue.item(row, 6)
                if item:
                    item.setText(f"{pct}%")
                status_item = self.table_queue.item(row, 5)
                if status_item:
                    status_item.setText(self._format_status(t.status))
                break

    def _update_controls_state(self) -> None:
        is_running = self.queue_manager.is_running
        tasks = self.queue_manager.get_tasks()
        has_tasks = len(tasks) > 0

        self.btn_start_queue.setEnabled(has_tasks and not is_running)
        self.btn_pause_queue.setEnabled(is_running)
        # 'Cancel Current' is enabled if the queue is running OR if a child process is still alive
        # (a paused queue may still have its current FFmpeg running, and it can be cancelled).
        can_cancel = is_running or bool(getattr(self.queue_manager, "has_live_process", False))
        self.btn_cancel_task.setEnabled(can_cancel)
        self.btn_clear_finished.setEnabled(
            any(t.status in (TaskStatus.COMPLETED, TaskStatus.CANCELLED) for t in tasks)
        )

        selected_task = self._get_selected_task() if has_tasks else None
        has_selection = selected_task is not None
        is_selected_running = selected_task is not None and selected_task.status == TaskStatus.RUNNING

        self.btn_remove_task.setEnabled(has_selection and not is_selected_running)
        self.btn_retry_task.setEnabled(
            has_selection and selected_task.status in (TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.INTERRUPTED)
        )
        self.btn_move_up.setEnabled(has_selection and not is_selected_running)
        self.btn_move_down.setEnabled(has_selection and not is_selected_running)
        self.btn_open_output_dir.setEnabled(has_selection)
        self.btn_show_command.setEnabled(has_selection)

    def _range_or_description(self, task: TaskItem) -> str:
        if task.cut_config is not None:
            time_range = task.cut_config.time_range
            end = (
                self.tr("end of file")
                if time_range.is_to_end or time_range.end_seconds is None
                else _range_time(time_range.end_seconds)
            )
            text = f"{_range_time(time_range.start_seconds)} – {end}"
            return f"{text} {time_range.label}" if time_range.label else text
        if task.merge_config is not None:
            return " + ".join(p.name for p in task.merge_config.input_paths)
        return task.target_description

    def _format_status(self, status: TaskStatus) -> str:
        if status == TaskStatus.PENDING:
            return self.tr("Pending")
        elif status == TaskStatus.RUNNING:
            return self.tr("Running")
        elif status == TaskStatus.COMPLETED:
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
        self.table_queue.setAccessibleName(self.tr("Task queue"))
        self.btn_start_queue.setText(self.tr("Start Queue"))
        self.btn_pause_queue.setText(self.tr("Pause Queue"))
        self.btn_cancel_task.setText(self.tr("Cancel Current"))
        self.btn_retry_task.setText(self.tr("Retry Task"))
        self.btn_move_up.setText(self.tr("Move Up"))
        self.btn_move_down.setText(self.tr("Move Down"))
        self.btn_remove_task.setText(self.tr("Remove Task"))
        self.btn_clear_finished.setText(self.tr("Clear Finished"))
        self.btn_open_output_dir.setText(self.tr("Open Output Folder"))
        tr_cmd = self.tr("Show FFmpeg Command & Log")
        self.btn_show_command.setText(with_visible_ampersand(tr_cmd))

        headers = [
            self.tr("#"),
            self.tr("Type"),
            self.tr("Source"),
            self.tr("Range / Description"),
            self.tr("Format"),
            self.tr("Status"),
            self.tr("Progress"),
            self.tr("Output File"),
        ]
        self.table_queue.setHorizontalHeaderLabels(headers)
        fit_columns(self.table_queue, {
            1: (self.tr("Merge"), self.tr("Cut")),
            5: [self._format_status(status) for status in TaskStatus],
        })
        self._refresh_table()
