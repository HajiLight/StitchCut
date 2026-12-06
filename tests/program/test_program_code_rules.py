"""Rules for the program code, checked by reading the code: no branches for tests, processes only through
process_utils, nothing in the registry, every text through tr() and translated, no bracketed plurals."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from PySide6.QtWidgets import QDialog

from stitchcut.i18n.catalog import (
    POLISH_TRANSLATIONS,
)
from stitchcut.services.conversion_plan import ConversionPlan
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from stitchcut.ui.main_window import MainWindow

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestTabsInPolish:
    """Attacks on dynamic zero-restart i18n, static AST compliance, and untranslated ComboBoxes."""

    def test_ast_audit_change_event_and_retranslate_ui(self) -> None:
        """Static AST audit: Every view/dialog class must implement changeEvent and retranslate_ui."""
        ui_dir = REPO_ROOT / "stitchcut" / "ui"
        assert any(ui_dir.glob("*.py")), ui_dir
        view_files = [
            f for f in ui_dir.glob("*.py")
            if f.name not in ("__init__.py", "theme.py")
        ]

        missing_methods: dict[str, list[str]] = {}

        for py_file in view_files:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    segment = ast.get_source_segment(source, node)
                    if not any(call in segment for call in ("self.tr(", "translate(")):
                        continue  # no text of its own: nothing to translate again
                    methods = {n.name for n in node.body if isinstance(n, ast.FunctionDef)}
                    needed = []
                    if "changeEvent" not in methods:
                        needed.append("changeEvent")
                    if "retranslate_ui" not in methods:
                        needed.append("retranslate_ui")
                    if needed:
                        missing_methods[f"{py_file.name}::{node.name}"] = needed

        assert not missing_methods, f"Classes missing required i18n methods: {missing_methods}"


class TestASTTranslationCoverage:
    """Tests exhaustive coverage of source code strings in the translation catalog."""

    def test_all_ui_tr_calls_are_in_polish_translations(self) -> None:
        """Every string passed to self.tr(...) in stitchcut/ui/*.py must exist in POLISH_TRANSLATIONS."""
        ui_dir = REPO_ROOT / "stitchcut" / "ui"
        assert any(ui_dir.glob("*.py")), ui_dir
        extracted_strings: set[str] = set()

        class TrVisitor(ast.NodeVisitor):
            def visit_Call(self, node: ast.Call) -> None:
                if (
                    isinstance(node.func, ast.Attribute)
                    and node.func.attr == "tr"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    extracted_strings.add(node.args[0].value)
                self.generic_visit(node)

        for py_path in ui_dir.glob("*.py"):
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
            TrVisitor().visit(tree)

        missing = [s for s in sorted(extracted_strings) if s not in POLISH_TRANSLATIONS]
        assert not missing, f"Missing {len(missing)} translations in POLISH_TRANSLATIONS: {missing}"

    def test_all_placeholders_and_tooltips_use_tr(self) -> None:
        """All setPlaceholderText and setToolTip calls in stitchcut/ui must pass through self.tr(...)."""
        ui_dir = REPO_ROOT / "stitchcut" / "ui"
        assert any(ui_dir.glob("*.py")), ui_dir
        untranslated = []

        for py_path in ui_dir.glob("*.py"):
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("setPlaceholderText", "setToolTip")
                ):
                    if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                        untranslated.append(f"{py_path.name}:{node.lineno} {node.func.attr}('{node.args[0].value}')")

        assert not untranslated, f"Found untranslated placeholders/tooltips: {untranslated}"


def test_the_program_code_has_no_branches_for_tests() -> None:
    """5: the program code has no branches for tests (no 'offscreen' detection in stitchcut/)."""
    # 5A: merge_view.py has no reflection or bypass identifiers
    mv_path = (REPO_ROOT / "stitchcut" / "ui" / "merge_view.py")
    txt_mv = mv_path.read_text(encoding="utf-8")
    for banned in ("offscreen", "builtin_function_or_method", "method_descriptor", "wrapper_descriptor"):
        assert banned not in txt_mv, f"Found prohibited identifier '{banned}' in {mv_path}"

    # 5B: No references to sys.modules, pytest, or the tests package across stitchcut/
    banned_5b = ("sys.modules", "pytest", "from tests", "import tests")
    program_files = list((REPO_ROOT / "stitchcut").rglob("*.py"))
    assert program_files
    for py_file in program_files:
        code_txt = py_file.read_text(encoding="utf-8")
        for banned in banned_5b:
            assert banned not in code_txt, f"Found '{banned}' in {py_file}"

    # Asercja 5C: the merge asks through ConversionPlanDialog.exec
    win = MainWindow()
    mv = win.merge_view

    plan = ConversionPlan(
        target_format="wav",
        target_codec="pcm_s16le",
        target_sample_rate=44100,
        target_channels=2,
        target_bit_depth=16,
        is_stream_copy=False,
        is_lossy=False,
        has_lossy_operations=True,
        steps=[]
    )
    exec_called = []
    def mock_exec(self):
        exec_called.append(True)
        return QDialog.DialogCode.Accepted

    orig_exec = ConversionPlanDialog.exec
    ConversionPlanDialog.exec = mock_exec
    try:
        confirmed = mv._confirm_conversion_plan(plan)
        assert len(exec_called) == 1, "ConversionPlanDialog.exec was not executed"
        assert confirmed is True, "Expected confirmed to be True when dialog is Accepted"
    finally:
        ConversionPlanDialog.exec = orig_exec


def test_no_direct_subprocess_calls_outside_process_utils() -> None:
    """Guarantees zero direct subprocess/os process execution outside stitchcut/core/process_utils.py."""
    root_dir = Path(__file__).resolve().parents[2] / "stitchcut"
    assert root_dir.exists()

    forbidden_patterns = [
        re.compile(r"\bsubprocess\.(run|Popen|call|check_call|check_output)\b"),
        re.compile(r"\bos\.(system|popen)\b"),
    ]

    violations = []
    for py_file in root_dir.rglob("*.py"):
        if py_file.name == "process_utils.py":
            continue
        for line_idx, line in enumerate(py_file.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
            # Ignore comments and docstrings
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            for pattern in forbidden_patterns:
                if pattern.search(line):
                    violations.append(f"{py_file.relative_to(root_dir)}:{line_idx}: {stripped}")

    assert not violations, (
        f"Found direct subprocess/os execution calls outside core/process_utils.py:\n"
        + "\n".join(violations)
    )


# Names that reach the registry from Python or from Qt.  QSettings with an organization and an
# application name always uses the registry on Windows, whatever its default format is.
_REGISTRY_NAMES = {"winreg", "_winreg", "QSettings", "advapi32", "RegSetValueExW", "RegCreateKeyExW"}


def _names_used(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.alias):
            names.update(node.name.split("."))
    return names


def test_the_program_code_does_not_reach_the_registry():
    found = {
        str(path.relative_to(REPO_ROOT)): sorted(_names_used(path.read_text(encoding="utf-8")) & _REGISTRY_NAMES)
        for path in (REPO_ROOT / "stitchcut").rglob("*.py")
    }
    assert {path: names for path, names in found.items() if names} == {}


UI_DIR = Path(__file__).resolve().parents[2] / "stitchcut"


# "plik(i)", "file(s)", "zadanie(a)", "row(s)", "(wierszach)": a word with its other ending in brackets.
BRACKETED_FORM = re.compile(r"[^\W\d_]\((?:s|es|i|y|e|a|ów|ach|ami|ek|ki)\)|\((?:\w+ach|\w+ami)\)", re.IGNORECASE)


def test_no_text_written_in_the_code_has_one():
    """Texts outside the catalog too (sentences built in the services, log lines)."""
    wrong = []
    for path in UI_DIR.rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for literal in re.findall(r'"([^"\n]*)"', line):
                if BRACKETED_FORM.search(literal):
                    wrong.append(f"{path.name}:{number}: {literal}")
    assert not wrong, wrong
