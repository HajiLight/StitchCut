"""Reading values back from the program's own state files (queue, history, settings).

The files can be edited by hand, damaged, or written by another version of the program.  A
value of the wrong type must not stop the program from starting: where a harmless default
exists the value is replaced by it, otherwise ValueError makes the file count as damaged
(a copy is kept and the program starts without it).
"""

from __future__ import annotations

import filecmp
import logging
import math
from pathlib import Path
import shutil
from typing import Any

logger = logging.getLogger(__name__)


def keep_copy_of_damaged_file(path: Path) -> Path | None:
    """Copies a damaged state file next to it as <name>.corrupted (then .corrupted.2, .3 ...).

    The damaged file stays as it is until the program writes it again, so the same damage is
    found at every start until then: a copy with the same content is reused instead of making
    another (five starts made five copies of a 20 MB history).  Returns the copy, or None when
    no copy could be made.
    """
    i = 1
    while True:
        candidate = path.with_name(f"{path.name}.corrupted" if i == 1 else f"{path.name}.corrupted.{i}")
        if not candidate.exists():
            break
        try:
            if filecmp.cmp(candidate, path, shallow=False):
                logger.info("The damaged file %s is already kept as %s", path, candidate)
                return candidate
        except OSError as e:
            logger.debug("Could not compare %s with %s: %s", candidate, path, e)
        i += 1
    try:
        shutil.copy2(path, candidate)
    except OSError as e:
        logger.warning("Failed to preserve damaged file %s: %s", path, e)
        return None
    logger.info("Preserved damaged file %s as %s", path, candidate)
    return candidate


def text_or_none(value: Any) -> str | None:
    """A text field: anything that is not text (a number, a list, true) becomes "no text"."""
    return value if isinstance(value, str) else None


def number_or(value: Any, default: float | None) -> float | None:
    """A number that is only shown (time taken, progress): ``default`` when it is not a finite number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    number = float(value)
    return number if math.isfinite(number) else default


def finite_seconds(value: Any) -> float:
    """A time a task works with: not a finite number of seconds is damage (ValueError)."""
    if isinstance(value, bool):
        raise ValueError(f"Time must be a number of seconds, got {value!r}")
    seconds = float(value)
    if not math.isfinite(seconds):
        raise ValueError(f"Time must be a finite number of seconds, got {value!r}")
    return seconds
