"""The default cut template is shown as the pattern itself, with no note about an empty label.

The list said "(+ _{label} if there is one)"; the author found the note needless: an empty label
adds nothing, like in every other template of the list.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from stitchcut.core.filename_utils import CUT_TEMPLATE_TOKENS
from stitchcut.core.models import TimeRange
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog

DEFAULT = "{source}_{start}-{end}_{label}"
_ONLY_TOKENS = re.compile(r"(?:\{(?:" + "|".join(CUT_TEMPLATE_TOKENS) + r")\}[_-]?)+")


@pytest.fixture(params=["en", "pl"])
def language(request):
    set_application_language(request.param)
    yield request.param
    set_application_language("en")


def _texts(combo) -> list[str]:
    return [combo.itemText(i) for i in range(combo.count()) if combo.itemData(i) != "custom"]


def test_both_lists_show_only_patterns(tmp_path: Path, language: str) -> None:
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    dialog = PasteRangesDialog(source_path=tmp_path / "a.wav", total_duration=600.0)
    dialog.retranslate_ui()
    for combo in (view.combo_cut_template, dialog.combo_template):
        texts = _texts(combo)
        assert texts[0] == DEFAULT
        assert len(set(texts)) == len(texts), "two entries of the list look the same"
        assert all(_ONLY_TOKENS.fullmatch(text) for text in texts), texts


@pytest.mark.parametrize(("label", "end"), [("Intro", "_Intro.wav"), (None, "00h01m00s.wav"), ("  ", "00h01m00s.wav")])
def test_the_name_is_as_shown_and_an_empty_label_adds_nothing(tmp_path: Path, label: str | None, end: str) -> None:
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view._source_path = tmp_path / "talk.wav"
    task = view._create_cut_task_items(TimeRange(0.0, 60.0, label=label))[0]
    assert task.cut_config.output_path.name == "talk_00h00m00s-00h01m00s" + end.removeprefix("00h01m00s")
