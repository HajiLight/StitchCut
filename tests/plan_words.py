"""What the conversion plan window says, so tests check the text the user really reads.

The window shows ``ConversionPlan.get_detailed_description``.  The short one-line summary that
tests used before was shown nowhere in the program.
"""

from __future__ import annotations

LOSSY = {"en": "irreversible audio quality loss", "pl": "nieodwracalną utratę jakości dźwięku"}
NOT_BIT_EXACT = {"en": "This is not a bit-exact copy", "pl": "To nie jest kopia bit w bit"}
LOSSLESS = {"en": "Conversion is lossless", "pl": "Konwersja jest bezstratna"}
STREAM_COPY = {"en": "direct stream copy", "pl": "bezpośredniego kopiowania"}

_LINE_STARTS = {
    "format": {"en": "Target format:", "pl": "Format docelowy:"},
    "parameters": {"en": "Target parameters:", "pl": "Parametry docelowe:"},
    "quality": {"en": "Quality:", "pl": "Jakość:"},
}


def shown(plan, language: str) -> str:
    """The whole text of the plan window."""
    return plan.get_detailed_description(language=language)


def _line(plan, language: str, kind: str) -> str:
    start = _LINE_STARTS[kind][language]
    return next((line for line in shown(plan, language).splitlines() if line.startswith(start)), "")


def target_format(plan, language: str) -> str:
    """'Target format: MP3 (codec: ...)', empty when the plan has none (a copy)."""
    return _line(plan, language, "format")


def target_parameters(plan, language: str) -> str:
    """'Target parameters: 48000 Hz, 2 ch (stereo)...'."""
    return _line(plan, language, "parameters")


def quality(plan, language: str) -> str:
    """'Quality: 320 kbps CBR, ...', empty when the target has no bitrate or Vorbis quality."""
    return _line(plan, language, "quality")
