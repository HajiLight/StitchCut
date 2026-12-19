"""One step of the Merge or Cut tab in a Python that Windows gives no long paths (run by its test).

    python long_path_check.py SCENARIO LANGUAGE JSON_ARGUMENTS

Prints one line of JSON: what the program said and did.  The Python running this is a copy of
python.exe whose manifest does not declare long paths, so Windows treats this process as on a
computer with LongPathsEnabled = 0, whatever the registry says (tests/names/test_paths_too_long_without_long_paths.py).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication, QDialog

app = QApplication([sys.argv[0], "-platform", "offscreen"])

from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType  # noqa: E402
from stitchcut.core.paths import long_paths_work, path_length_limit  # noqa: E402
from stitchcut.i18n.catalog import set_application_language  # noqa: E402
from stitchcut.services.queue_manager import QueueManager  # noqa: E402
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog  # noqa: E402
from stitchcut.ui.cut_view import CutView  # noqa: E402
from stitchcut.ui.merge_view import MergeView  # noqa: E402

ConversionPlanDialog.exec = lambda self: QDialog.DialogCode.Accepted


def pump_until(predicate, timeout_s: float = 60.0) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def main() -> dict:
    scenario, language, args = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
    set_application_language(language)
    config = Path(args["config"])
    queue = QueueManager(config_dir=config)
    result: dict = {"long_paths_work": long_paths_work(), "limit": path_length_limit()}
    if scenario == "limit":
        return result

    if scenario == "merge":
        view = MergeView(queue_manager=queue)
        view.add_files([Path(p) for p in args["inputs"]])
        assert pump_until(lambda: not view.is_probing), "probing"
        view.txt_output_dir.setText(args["folder"])
        view.combo_template.setCurrentIndex(view.combo_template.findData("custom"))
        view.txt_custom_name.setText(args["name"])
        view.btn_merge_now.click()
        pump_until(lambda: not queue.is_running and not queue.has_live_process and all(t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) for t in queue.get_tasks()), 120)
        status = view.lbl_status.text() if view.lbl_status.isVisibleTo(view) else ""
    elif scenario == "cut":
        view = CutView(queue_manager=queue)
        view.set_source(Path(args["source"]))
        assert pump_until(lambda: not view.is_probing_source), "probing"
        view.txt_output_dir.setText(args["folder"])
        view.chk_to_end.setChecked(True)
        view.btn_cut_now.click()
        pump_until(lambda: not queue.is_running and not queue.has_live_process and all(t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) for t in queue.get_tasks()), 120)
        status = view.lbl_status.text() if view.lbl_status.isVisibleTo(view) else ""
    elif scenario == "queued":
        # A task saved in an earlier session (or on a computer with long paths): it never passed the tab.
        task = TaskItem(
            task_type=TaskType.MERGE,
            merge_config=MergeTaskConfig(input_paths=tuple(Path(p) for p in args["inputs"]), output_path=Path(args["output"])),
            output_path=Path(args["output"]),
        )
        view = None
        task = queue.get_task(queue.add_task(task, run_now=True))  # the queue works on a copy of its own
        pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not queue.has_live_process, 120)
        status = task.error_message or ""
    else:
        raise SystemExit(f"unknown scenario {scenario}")
    result["status"] = status
    # What the tab shows besides its status line: labels and the tooltips of the file list.
    from PySide6.QtWidgets import QLabel

    texts = [label.text() for label in view.findChildren(QLabel) if label.isVisibleTo(view) and label.text()] if view else []
    table = getattr(view, "table_files", None)
    if table is not None:
        texts += [table.item(row, 1).toolTip() for row in range(table.rowCount()) if table.item(row, 1)]
    result["shown"] = texts
    result["tasks"] = [(t.status.name, str(t.output_path or ""), t.error_message or "") for t in queue.get_tasks()]
    return result


print(json.dumps(main()))
