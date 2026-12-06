"""The standard run leaves the slow tests out."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_slow_tests_are_left_out_by_default() -> None:
    """6: the 'slow' tests are left out by default in pyproject.toml."""
    pyproject_path = REPO_ROOT / "pyproject.toml"
    assert pyproject_path.exists(), "pyproject.toml must exist"
    content = pyproject_path.read_text(encoding="utf-8")

    assert "addopts" in content, "pyproject.toml missing addopts"
    assert ("-m 'not slow'" in content) or ('-m "not slow"' in content), (
        "pyproject.toml addopts must contain -m 'not slow' or -m \"not slow\""
    )
