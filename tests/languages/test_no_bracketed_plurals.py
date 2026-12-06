"""No text of the program says "plik(i)", "file(s)" or "w wierszu (wierszach)": each form is chosen by the count.

Before: "Wykryto plik(i) wideo" / "Video file(s) detected" over films in the Merge tab, a
duplicate said "Duplikat pliku w wierszu (wierszach) 2" / "in row(s) 2", the unused text
"plik(ów)" was in the catalog, and the tolerance badge said "64 próbek" and "1 samples".
The form follows the number, in Polish and English.
"""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess

import pytest

from stitchcut.i18n.catalog import POLISH_TRANSLATIONS, format_verification_badge, set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.media_files import write_wav
from tests.qt_wait import wait_for_merge_files

FFMPEG = shutil.which("ffmpeg")
TS_FILE = Path(__file__).resolve().parents[2] / "stitchcut" / "i18n" / "stitchcut_pl.ts"

# "plik(i)", "file(s)", "zadanie(a)", "row(s)", "(wierszach)": a word with its other ending in brackets.
BRACKETED_FORM = re.compile(r"[^\W\d_]\((?:s|es|i|y|e|a|ów|ach|ami|ek|ki)\)|\((?:\w+ach|\w+ami)\)", re.IGNORECASE)


def test_no_catalog_text_has_a_bracketed_form():
    wrong = [text for pair in POLISH_TRANSLATIONS.items() for text in pair if BRACKETED_FORM.search(text)]
    assert not wrong, wrong


def test_no_translation_file_text_has_a_bracketed_form():
    wrong = [m.group(0) for m in re.finditer(r"<(?:source|translation)>([^<]*)</", TS_FILE.read_text(encoding="utf-8"))
             if BRACKETED_FORM.search(m.group(1))]
    assert not wrong, wrong


def _film(path: Path) -> Path:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=5:duration=0.5",
                    "-f", "lavfi", "-i", "sine=duration=0.5", "-c:v", "mjpeg", "-c:a", "aac", "-shortest", str(path)],
                   check=True, timeout=60)
    return path


@pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")
@pytest.mark.parametrize(("language", "text"), [("pl", "Pliki wideo: 2."), ("en", "Video files: 2.")])
def test_the_film_notice_counts_the_films(tmp_path, language, text):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files([_film(tmp_path / "a.mp4"), _film(tmp_path / "b.avi"), write_wav(tmp_path / "c.wav")])
    wait_for_merge_files(view)
    label = view.lbl_compatibility.text()
    assert text in label and not BRACKETED_FORM.search(label), label


@pytest.mark.parametrize(("language", "one", "more"), [
    ("pl", "Duplikat pliku z wiersza 2", "Duplikat pliku z wierszy 2, 3"),
    ("en", "Duplicate of the file in row 2", "Duplicate of the file in rows 2, 3"),
])
def test_a_duplicate_names_its_row_or_rows(tmp_path, language, one, more):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    wav = write_wav(tmp_path / "a.wav")
    view.set_files([wav, wav])
    wait_for_merge_files(view)
    assert one in view.table_files.item(0, 1).toolTip()
    view.set_files([wav, wav, wav])
    wait_for_merge_files(view)
    assert more in view.table_files.item(0, 1).toolTip()


@pytest.mark.parametrize(("count", "pl", "en"), [
    (1, "1 próbka", "1 sample"), (2, "2 próbki", "2 samples"), (4, "4 próbki", "4 samples"),
    (5, "5 próbek", "5 samples"), (12, "12 próbek", "12 samples"), (22, "22 próbki", "22 samples"),
    (64, "64 próbki", "64 samples"), (2304, "2304 próbki", "2304 samples"), (2305, "2305 próbek", "2305 samples"),
])
def test_the_tolerance_badge_counts_its_samples(count, pl, en):
    raw = f"weryfikacja: tolerancyjna ({count} próbek) / 1.3 ms"
    set_application_language("pl")
    assert format_verification_badge(raw) == f"[weryfikacja: tolerancyjna ({pl} / 1.3 ms)]"
    set_application_language("en")
    assert format_verification_badge(raw) == f"[verification: tolerance ({en} / 1.3 ms)]"
