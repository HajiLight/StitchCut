"""The menus of the main window: a shortcut is never painted over the text of its item.

Before, with the style sheet of the program and the Windows 11 style of Qt, "O programie StitchCut"
and "About StitchCut" in the Help menu ended under their shortcut "F1" (seen in the built
StitchCut.exe).  menu_layout_check.py paints the real menus with real Windows fonts in a process
of its own, both themes, Polish and English.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

GAP = 8  # logical pixels between the end of the text and the shortcut


@pytest.fixture(scope="module")
def items():
    res = subprocess.run([sys.executable, str(Path(__file__).with_name("menu_layout_check.py"))],
                         capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert res.returncode == 0, res.stderr[-3000:]
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_every_menu_item_with_a_shortcut_is_measured(items):
    measured = {(i["theme"], i["language"], i["shortcut"]) for i in items}
    assert measured == {(t, l, s) for t in ("dark", "light") for l in ("pl", "en") for s in ("Ctrl+Q", "F1")}
    assert {i["item"] for i in items} >= {"O programie StitchCut", "About StitchCut", "Zakończ", "Exit"}


def test_the_shortcut_starts_after_the_text_and_ends_inside_the_item(items):
    wrong = [i for i in items
             if i["text_end"] is None or i["shortcut_start"] is None
             or i["shortcut_start"] - i["text_end"] < GAP or i["shortcut_end"] > i["item_right"]]
    assert not wrong, json.dumps(wrong, ensure_ascii=False, indent=1)
