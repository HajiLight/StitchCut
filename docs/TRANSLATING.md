# Translating StitchCut

StitchCut has two languages: English (the texts in the code) and Polish. This guide explains how the Polish texts are kept and what adding another language would take.

---

## Where the texts are

1. **Window texts** (`stitchcut/ui/*.py`): every text the user sees is written in English as `self.tr("...")`.
2. **`stitchcut/i18n/catalog.py`**: `POLISH_TRANSLATIONS`, a dictionary from the English text to the Polish one. This is the only place where a Polish window text is written by hand. The same file has the Polish plural forms (`format_file_count`: *1 plik*, *2 pliki*, *5 plików*; also ranges and samples).
3. **`stitchcut/i18n/stitchcut_pl.ts`**: the Qt translation file, made from `catalog.py` by a script, not edited by hand.
4. **`stitchcut/i18n/stitchcut_pl.qm`**: the compiled `.ts` file that Qt loads at run time. When the `.qm` file has no translation for a text, the translator falls back to `POLISH_TRANSLATIONS`.
5. **Messages of the services** (`stitchcut/core/`, `stitchcut/services/`, `stitchcut/main.py`): the sentences for errors and plans are written in both languages next to each other in the code and chosen by `get_application_language()` (for example `_user_text(polish, english)` in `ffmpeg_builder.py`, the dictionaries in `core/error_text.py`). They do not go through `catalog.py`.

The language changes without a restart: `set_application_language()` installs a new translator, and every window rebuilds its texts in `retranslate_ui()`.

---

## Adding or changing a Polish text

1. Write the English text in the window code as `self.tr("...")`.
2. Add the pair to `POLISH_TRANSLATIONS` in `stitchcut/i18n/catalog.py`. Keep the placeholders (`{0}`, `{1}`) and the `&` of keyboard hints.
3. Run:

   ```bash
   python tools/sync_translations.py
   ```

   The script finds every `self.tr("...")` of the windows (and the texts of `format_verification_badge`), adds the ones missing from `stitchcut_pl.ts` with their Polish text from `catalog.py`, and compiles `stitchcut_pl.qm` with `pyside6-lrelease` (from PySide6). A text already in the `.ts` file is left as it is. A text without a Polish entry in `catalog.py` is reported and not added.
4. To change an existing Polish text, change it in `catalog.py` and in the `<translation>` of the same text in `stitchcut_pl.ts`, then run the script so that the `.qm` file is compiled again.
5. Commit `catalog.py`, `stitchcut_pl.ts` and `stitchcut_pl.qm` together.

A sentence of a service (point 5 above) is changed in the code itself, in both languages.

---

## Checking

```bash
python -m pytest tests/languages tests/program/test_program_code_rules.py
```

These tests fail when a window text is missing from `catalog.py`, from the `.ts` file or from the compiled `.qm` file, when the `.qm` file says something else than `catalog.py`, when a translation is empty or loses a placeholder, and when an open window does not follow a change of the language.

---

## Adding another language

There is no ready way for a third language: the code knows only `"en"` and `"pl"`. Besides a new dictionary, `.ts` and `.qm` file, it would need changes in:

- `stitchcut/i18n/catalog.py`: `StitchCutTranslator` loads only `stitchcut_pl.qm` and Qt's `qtbase_pl`; the plural functions know only Polish and English;
- `tools/sync_translations.py`: works on `stitchcut_pl.ts` and `POLISH_TRANSLATIONS` only;
- `stitchcut/ui/settings_view.py`: the language list (`combo_language`) has English and Polski;
- about 40 places in `stitchcut/core/`, `stitchcut/services/` and `stitchcut/main.py` that choose a sentence with `language == "pl"`, `"pl" if ...` or `_user_text(...)`;
- the tests in `tests/languages`.
